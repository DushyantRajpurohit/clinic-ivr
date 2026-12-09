# Getting the Jio phone line for the clinic IVR

What it is, what it costs, how long it takes and the steps, as of 5 December 2026.

## In short

The IVR needs a **Jio SIP trunk**: a business phone line delivered as data over Jio's own fibre
into the building where the IVR server sits. It is not a mobile SIM. One trunk carries all five
clinic numbers plus the common line, and up to as many calls at once as there are **channels**
(we plan for 10).

| Question | Answer |
|---|---|
| Cost per month | **About ₹5,900 to ₹17,700 including GST** if Jio's ₹499 plan is per channel (10 or 30 channels). The ₹99 inbound-only plan would be ₹1,200 to ₹3,500, but probably can't do staff transfer. Exact figure only from Jio's quote. |
| One-time cost | Installation "as applicable" (Jio quotes it). No security deposit. A spare network port on the server if it lacks one. |
| Time to go live | **About 2 to 4 weeks** from the first call to Jio, if Jio fibre already reaches the building. Longer if Jio has to lay fibre. |
| Lock-in | Jio's business FAQ says no lock-in period. Confirm for SIP trunk. |
| The one question that decides the design | **Does Jio allow call transfer (SIP REFER) on the trunk?** Pressing 0 for staff depends on it. |

How sure each figure is: prices marked *Jio* come from Jio's own SIP trunk page; *reseller* from
third-party listings; *estimate* is ours. Sources are listed at the end.

## What we are buying

- **SIP trunk** with **10 channels** (10 calls at once across all clinics). Jio's page says trunks
  scale "from 10 to 5,000 simultaneous call sessions", but its ₹499 plan says "applicable with
  minimum 30 channels" (*Jio*). An older Jio FAQ copy says the minimum for an IP-PBX is 10
  channels (*reseller copy*). Jio decides; ask for 10.
- **6 phone numbers (DIDs)**: one per clinic and one for the common line. Jio's older FAQ gives
  numbers in a 1:3 ratio to channels (10 channels, up to 30 numbers), so 6 should be included.
- **Inbound and outbound calling.** Inbound is the IVR itself. Outbound is needed when a caller
  presses 0 and the call is passed to the clinic's staff mobile.
- **Delivery:** Jio brings fibre to the building and hands over a network port on its own
  private network (not the public internet). The IVR server plugs into that port with a
  separate network card. Jio gives us its SIP server addresses, the numbers and a "pilot"
  number (*forum and setup guides*).

## How much it costs

### Monthly

| Option | What you get | Before GST | With 18% GST |
|---|---|---|---|
| PLAN 499, 10 channels (if Jio allows 10) | Inbound + outbound, unlimited domestic calls | ₹4,990 | **₹5,888** |
| PLAN 499, 30 channels (Jio's stated minimum) | Same, 30 calls at once | ₹14,970 | **₹17,665** |
| PLAN 99, 10 channels | Inbound only | ₹990 | ₹1,168 |
| PLAN 99, 30 channels | Inbound only | ₹2,970 | ₹3,505 |

- Plan names, "unlimited domestic calls", "only inbound calls" and the 30-channel footnote are
  *Jio*. Jio's page does not say whether ₹499 is per channel or per trunk. Two IndiaMART
  resellers list it as "₹499/channel" and one as "₹499/month" (*reseller*). The table assumes
  per channel, the more likely reading. If it is per trunk, the cost is about ₹590 a month.
- Jio's prices are "exclusive of taxes" (*Jio FAQ*); telecom services carry 18% GST.
- **PLAN 99 is inbound only.** Passing a caller to a staff mobile is an outbound call, so this
  plan would most likely break "press 0 for staff". Ask Jio before choosing it.
- International calls are charged by use on PLAN 499 and not available on PLAN 99 (*Jio*). The
  IVR makes none.

### One time

| Item | Cost | Source |
|---|---|---|
| Installation | Quoted per site ("as applicable") | *Jio* |
| Security deposit | None | *Jio* |
| Network card for the Jio port, if the server has only one | About ₹800 to ₹2,500 | *estimate* |
| Our setup work | Already built; about 1 to 2 days to configure and test | *estimate* |

### Per year (PLAN 499, with GST)

About **₹70,700** for 10 channels or **₹2,12,000** for 30 channels.

## How long it takes

| Step | Time | Source |
|---|---|---|
| Call Jio Business, get the quote and a fibre feasibility check | 2 to 5 working days | *estimate* |
| Upload documents; Jio verifies them | Same working day (next day if after 6 pm) | *Jio FAQ* |
| Book the engineer, lay or connect fibre, install | A few days if fibre is already in the building; 1 to 3 weeks if Jio must lay it | *estimate* |
| KYC at the visit, then activation | Service activates after the engineer completes KYC | *Jio FAQ* |
| Jio sends SIP details (addresses, numbers); we configure, open the firewall, test | 1 to 2 days | *estimate* |
| Test calls from Jio, Airtel, Vi and a landline; one week running stable | 7 days | our plan |
| **Total** | **About 2 to 4 weeks** | *estimate* |

Jio publishes no installation deadline for SIP trunks, so ask for one in writing.

## How to do it

### 1. Decide before calling Jio

- **Where the server will sit.** The trunk is installed at one address, and Jio's fibre must reach
  it. That is where the server goes (a clinic or the office), with power backup.
- **Whose name the line is in.** The clinic business or the company; its documents are used.
- **Channels:** 10. **Numbers:** 6 (five clinics and the common line).
- **Staff mobiles** for each clinic, for transfer.

### 2. Contact Jio Business

- Jio's SIP trunk page has "Request a callback":
  jio.com/business/services/voice-and-collaboration/sip-trunk
- Or email business@jio.com (sales) or businesscare@jio.com (support).
- Ask for a written quote and a fibre feasibility check at the server's address.

### 3. Ask Jio these questions (and get the answers in writing)

1. **Do you support SIP REFER (call transfer) on the trunk?** Without it, "press 0 for staff"
   needs a different design.
2. Is ₹499 per channel or per trunk, and can we start with 10 channels instead of 30?
3. Does PLAN 99 (inbound only) allow transfers to mobiles, or do we need PLAN 499?
4. Installation charge, lock-in period, and the installation date.
5. How many numbers are included, and can we choose them?
6. Can existing clinic numbers be moved to the trunk, or forwarded to the new numbers?
7. Your SIP server and media addresses, port and transport, and the number format (`+91` or `0`).
8. Key presses (DTMF): RFC 2833 or SIP INFO?
9. Which caller ID is shown when we transfer a call to a staff mobile?
10. Test numbers and a test window.

The full technical list, with where each answer goes in our setup, is in `docs/jio-checklist.md`.

### 4. Documents (from Jio's business FAQ)

1. Proof of address of the organisation.
2. Proof of identity of the organisation.
3. Proof that the signatory may sign for it, for example: proprietorship deed, partnership deed,
   GST certificate naming the signatory, Shop & Establishment certificate, bank certificate, or a
   board resolution for a company.
4. Proof of identity of the authorised signatory, and a recent passport-size photo.

Upload as PDF, PNG or JPG, under 2 MB each, through Jio's Self-Care portal. Stamp each with the
organisation seal and self-attest. Give the GST number at purchase or upload to get GST invoices.

### 5. Installation day

- Jio's engineer installs the fibre and their device and does the **KYC**: you hand over the
  printed, signed and stamped Business CAF (customer application form) from the Self-Care portal.
- The line is activated after KYC. Billing is postpaid, with rental billed in advance and the
  cycle starting on the 1st of each month (*Jio FAQ*).

### 6. Our side, after Jio hands over the details

1. Fill Jio's addresses and the 6 numbers into `config/clinics.yaml`.
2. Deploy on the server and apply the firewall (only Jio can reach the phone ports).
3. Test calls from Jio, Airtel, Vi and a landline: each clinic's greeting, the menu, press 0 to
   reach staff, and voicemail.
4. Run for one week before announcing the numbers.

Steps are in `docs/install-guide.md` (Part B).

## Rules to keep in mind

- **One registered address.** The trunk is for the building where Jio installs it; do not move
  the server elsewhere without telling Jio.
- **No grey routes.** Calls must go through Jio, not through SIM boxes or internet call apps
  joined to phone lines; India's telecom rules prohibit that.
- **Inbound IVR is the normal use.** Rules on 140 and 160 number series cover promotional and
  service calls *made* by businesses; the IVR only answers, so they don't apply unless the
  clinics start calling patients in bulk.
- **Recording notice:** the IVR already plays the recording notice before the menu.

## Sources

- Jio SIP trunk page, plans and minimum channels:
  https://www.jio.com/business/services/voice-and-collaboration/sip-trunk/
- JioBusiness FAQ (documents, verification, KYC, billing, lock-in, taxes):
  https://jep-asset.akamaized.net/enterprisestaticresources/prod/v01/en-pdf/JioBusiness_Solutions_FAQ.pdf
- Older Jio SIP trunk FAQ copy (10-channel minimum, 1:3 number ratio):
  https://www.scribd.com/document/656475809/SIP-Trunk-FAQs
- Reseller listings, ₹499 per channel:
  https://www.indiamart.com/proddetail/jio-sip-trunk-service-25049747073.html and
  https://www.indiamart.com/proddetail/jio-sip-trunk-service-25050240891.html;
  ₹499 per month: https://www.indiamart.com/proddetail/jio-sip-trunk-25596843197.html
- Setup notes from Jio trunk users (private network port, pilot number, SIP addresses):
  https://community.freepbx.org/t/jio-sip-trunk-setup/96823 and
  https://www.striker24x7.com/2020/12/how-to-configure-jio-sip-trunk-in.html
- DoT guidelines and commentary on telecom service rules:
  https://www.khaitanco.com/thought-leaderships/DoT-Re-vision-to-the-OSP-framework

Prices change; Jio's written quote is the figure to plan with.
