"""Lab live view: reads the call log and fake-Jio log lines on stdin, prints one line per event."""
import json
import sys

for line in sys.stdin:
    line = line.strip()
    if "STAFFCALL" in line:
        print("   ringing staff  " + line.split("STAFFCALL", 1)[1].strip(), flush=True)
    elif line.startswith("{"):
        c = json.loads(line)
        who = f" by {c['answered_by_name']}" if c["answered_by"] else ""
        extra = []
        if c["recording_file"]:
            extra.append("recording: " + c["recording_file"].rsplit("/", 1)[1])
        if c["voicemail_file"]:
            extra.append("voicemail: " + "/".join(c["voicemail_file"].rsplit("/", 3)[-3:]))
        print(f"CALL ENDED  {c['clinic_name']:<20} from {c['caller']}  {c['outcome'].upper()}{who}  "
              f"(stage: {c['stage']}, {c['duration_s']}s)  " + "  ".join(extra), flush=True)
