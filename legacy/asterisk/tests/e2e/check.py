"""Assertions for run-e2e.sh: reads the call log, recordings, voicemail and both Asterisk logs."""
import glob
import json
import os
import re
import sys

W = sys.argv[1]
failures = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        failures.append(msg)


calls = {}
for path in glob.glob(f"{W}/ivr/log/clinic-ivr/calls-*.jsonl"):
    for line in open(path, encoding="utf-8"):
        rec = json.loads(line)
        calls[rec["caller"]] = rec
ivr_log = open(f"{W}/ivr/log/messages.log", encoding="utf-8", errors="replace").read()
jio_log = open(f"{W}/jio/log/messages.log", encoding="utf-8", errors="replace").read()
alerts = open(f"{W}/ivr/log/clinic-ivr/alerts.log", encoding="utf-8").read() \
    if os.path.exists(f"{W}/ivr/log/clinic-ivr/alerts.log") else ""


def call(caller):
    rec = calls.get(caller)
    check(rec is not None, f"{caller}: call logged")
    return rec or {}


print("== number parsing (To header / Request-URI)")
for case, want in {"1": "1204567890", "2": "1204567891", "3": "1204567892",
                   "4": "1204567893", "5": "1204567894", "6": "123"}.items():
    m = re.search(rf"DIDTEST {case} (\S*)", ivr_log)
    check(m and m[1] == want, f"case {case} -> {m[1] if m else None} (want {want})")

print("== answered call, Alpha (Hindi, key 1)")
r = call("9810000001")
check(r.get("clinic") == "alpha" and r.get("did") == "1204567890", f"tagged alpha / 1204567890: {r.get('clinic')} {r.get('did')}")
check(r.get("outcome") == "answered" and r.get("answered_by") == "9000000001",
      f"answered by 9000000001: {r.get('outcome')} {r.get('answered_by')}")
check(r.get("answered_by_name") == "Alpha desk", f"staff name: {r.get('answered_by_name')}")
rec = r.get("recording_file", "")
check(bool(rec) and "/recordings/alpha/" in rec and os.path.getsize(rec) > 20000,
      f"recording in clinic folder with audio: {rec} ({os.path.getsize(rec) if rec else 0} bytes)")
check(re.search(r"STAFFCALL to=\+919000000001 cli=\+911204567890 pai=<sip:\+911204567890@", jio_log) is not None,
      "staff mobile sees the clinic's own number (From and P-Asserted-Identity)")

print("== nobody answers -> voicemail, Beta (English only)")
r = call("9810000002")
check(r.get("outcome") == "voicemail" and r.get("clinic") == "beta", f"voicemail: {r.get('outcome')} stage={r.get('stage')}")
vm = r.get("voicemail_file", "")
check(bool(vm) and "/voicemail/clinics/beta/INBOX/" in vm and os.path.getsize(vm) > 20000,
      f"voicemail file with audio: {vm}")
check(re.search(r"email sent|email skipped|email FAILED", alerts) is not None and r.get("uniqueid", "?") in alerts,
      "alert attempted for the voicemail")

print("== closed (holiday) -> voicemail, Gamma")
r = call("9810000003")
check(r.get("outcome") == "voicemail" and r.get("clinic") == "gamma", f"closed -> voicemail: {r.get('outcome')}")

print("== linear ring, first phone never presses 1, Delta")
r = call("9810000004")
check(r.get("outcome") == "answered" and r.get("answered_by") == "9000000005",
      f"second staff got it: {r.get('outcome')} {r.get('answered_by')}")
check("STAFFCALL to=+919000000004 cli=+911204567893" in jio_log, "first phone was rung with Delta's number")

print("== staff hangs up during 'press 1', Epsilon")
r = call("9810000008")
check(r.get("outcome") == "voicemail" and not r.get("answered_by"),
      f"patient not cut off, ends in voicemail: {r.get('outcome')} answered_by={r.get('answered_by')!r}")
n_rings = jio_log.count("STAFFCALL to=+919000000006")
check(2 <= n_rings <= 5, f"staff re-rung after a pause, not hammered: {n_rings} rings in 20s")

print("== hung up at menu -> missed, Alpha")
r = call("9810000005")
check(r.get("outcome") == "missed" and r.get("stage") == "menu", f"missed at menu: {r.get('outcome')} {r.get('stage')}")
check(f"email skipped {r.get('uniqueid')} missed" in alerts, "missed-call alert attempted")

print("== common line -> Alpha")
r = call("9810000006")
check(r.get("clinic") == "alpha" and r.get("stage") == "menu", f"routed to alpha: {r.get('clinic')} {r.get('stage')}")

print("== unknown number -> common line")
r = call("9810000007")
check(r.get("clinic") == "common", f"common line: {r.get('clinic')}")
check('unknown dialled number "1111111111"' in ivr_log, "warning logged")

print("== webhook")
hooks = [json.loads(l) for l in open(f"{W}/webhooks.jsonl", encoding="utf-8")] \
    if os.path.exists(f"{W}/webhooks.jsonl") else []
events = sorted((h["body"]["call"]["caller"], h["body"]["event"]) for h in hooks)
want = sorted([("9810000002", "voicemail"), ("9810000003", "voicemail"), ("9810000005", "missed"),
               ("9810000006", "missed"), ("9810000007", "missed"), ("9810000008", "voicemail")])
check(events == want, f"one event per missed call / voicemail, none for answered calls: {events}")
check(hooks and all(h["signature_ok"] for h in hooks), "every webhook carries a valid HMAC signature")

print("== retention")
check(not os.path.exists(f"{W}/ivr/spool/recordings/alpha/2020"), "100-day-old recording deleted (limit 90)")
check(not os.path.exists(f"{W}/ivr/spool/voicemail/clinics/beta/INBOX/msg0099.wav"), "40-day-old voicemail deleted (limit 30)")
check(not os.path.exists(f"{W}/ivr/log/clinic-ivr/calls-2020-01.jsonl"), "old monthly call log deleted")
check(bool(glob.glob(f"{W}/ivr/spool/recordings/alpha/20*/*/*/*.wav")), "today's recording kept")
check(os.path.exists(f"{W}/ivr/spool/voicemail/clinics/beta/INBOX/msg0000.wav"), "today's voicemail kept")
check(bool(glob.glob(f"{W}/ivr/log/clinic-ivr/calls-*.jsonl")), "this month's call log kept")
check(os.path.exists(f"{W}/ivr/log/clinic-ivr/retention.log"), "deletions recorded in retention.log")

print("== firewall")
check(os.path.exists(f"{W}/nft.ok"), "generated nftables rules pass nft -c")

print("== no errors while handling calls")
# Startup noise from modules the stock Ubuntu package ships is ignored;
# everything logged once the first test call starts counts.
lines = ivr_log.splitlines()
first = next((i for i, l in enumerate(lines) if "DIDTEST" in l), 0)
errors = [l for l in lines[first:] if " ERROR[" in l]
for l in errors[:10]:
    print("     " + l)
check(not errors, f"{len(errors)} ERROR lines in IVR log")

print()
print(f"{len(failures)} failure(s)" if failures else "ALL PASSED")
sys.exit(1 if failures else 0)
