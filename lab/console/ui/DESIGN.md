# Clinic IVR demo console: design

## Brief
- **Subject:** the clinic phone system (IVR) running in the lab.
- **Audience:** clinic owners and partners watching a live demo, usually on a laptop or a projector.
- **Job:** make the system understood in one call. Who rings, what the caller hears, who picks up,
  and what's left on record afterwards.
- **Owner's direction:** "more premium, like Apple".
- **Stack:** the existing one (plain HTML, CSS and JS served by `demo_server.py`, JsSIP for the
  phones). It's a lab tool, so there's no framework, loader or WebGL. The craft goes into type,
  layout, materials and motion.
- **Scope notes:** this is not a public site, so there's no OG image, sitemap, robots file or JSON-LD. Title,
  description, lang, landmarks and favicon are still there.

## Concepts considered
| Territory | Concept | Anchor | Orig | Fit | Feasible | Portable (low=good) |
|---|---|---|---|---|---|---|
| The product's own material | **Two phones and the line between them.** The page is a table with two real-looking phones; the call travels down a vertical line between them, through every step of the IVR. | The whole product is a call going from a patient's mobile to a receptionist's mobile | 4 | 5 | 5 | 2 |
| Metaphor for how it works | Switchboard: a patch panel where the call lights a route across jacks | Calls are routed by the dialled number | 4 | 3 | 4 | 3 |
| Place | Waiting room signage: token-display typography for each step | Indian clinic waiting rooms | 3 | 3 | 4 | 3 |

**Picked:** two phones and the line between them. It is literally what the system does, it explains
itself in three seconds, and it is where Apple's own vocabulary belongs (the phone call screen, the
lock screen and the live activity).

## Concept card
```
Idea:        A call you can watch: it leaves the patient's phone, runs down the line through the
             IVR, and arrives on the receptionist's phone.
Metaphor:    Two iPhones on a white table, with the phone line between them drawn as a live track.
Signature:   The Live Activity capsule above the line: a small black pill at rest, it springs open
             into a card (clinic, caller, language, timer) when a call starts. The step on the line
             below it lights up as the caller moves on.
Emotion:     Calm, exact and expensive. Nothing shouts.
Motion verb: Spring and settle. Things open with a short spring and come to rest without bounce.
Screenshot:  Mid-call. The patient's phone on its call screen, the capsule open, "Main menu" lit on
             the line, and the receptionist's phone ringing with the clinic's number.
```

## System
**Palette** (Apple's own neutrals; the brief asks for that look, so it's deliberate):
| Role | Hex | Use |
|---|---|---|
| ground | #f5f5f7 | page |
| surface | #ffffff | phone screens, cards |
| ink | #1d1d1f | text, the capsule, device bezels |
| muted | #6e6e73 | secondary text (4.7:1 on ground) |
| line | #d2d2d7 | hairlines, the idle track |
| accent | #0071e3 | links, focus ring, selected segment, the lit step |
| call / end | #1a7f37 / #d70015 | accept and end buttons; white text is 5.1:1 and 5.2:1 (was #1f8a3b at 4.41:1, which failed AA; caught by the login QA) |

**Type:** Inter variable with optical sizing on (the free cut closest to SF Pro, which can't be
licensed for the web). Weights 400/500/600/700. The display is 600 to 700 with tracking from
-0.035em; body is 17 px with 1.47 leading (Apple's text rhythm); UI text is 12 to 15 px. Tabular
figures everywhere numbers change.

**Grid:** max 1200 px, 12 columns, 24 px gutters. The stage runs phone 300 px | line 1fr | phone 300 px.
At 390 px it stacks: patient phone, line, receptionist phone.

**Shape:** a device is 48 px, the screen inside it 38 px, cards 22 px, controls fully round or 12 px. No other radii.

**Motion:** ease `cubic-bezier(0.32, 0.72, 0, 1)`. The spring is a CSS `linear()` curve, used only for
the capsule opening and the segmented thumb. Durations: press 0.15 s, hover 0.3 s, the capsule
0.6 s, the step change 0.45 s. Only transform, opacity and clip-path animate. Under reduced
motion, everything snaps and keeps its colour change.

**Micro-interactions (one per role):**
- **Round call buttons:** grow 4% on hover and press to 94%.
- **List rows (clinics, calls):** the row tints and its phone or play glyph slides 3 px.
- **Segmented control:** the white thumb slides under the selected tab.
- **Inline text links:** underlined at rest, and the underline rises.
- **Keypad keys:** lighten on hover and press like glass (scale 0.94, darker fill).
- **Focus:** a 3 px accent ring everywhere.

**Idle:** at rest the page is still, on purpose. It's a tool, and calm reads as premium. During a call
the lit step breathes (its ring expands and fades every 2 s), because a call is in progress. The
receptionist's lock screen shows the real time.

**Genericness test:** a generic take would be SaaS cards with a stats row and a table. Changed: the
two devices are the layout, the call is a line you watch, and the record uses iOS's own forms
(notifications for alerts, a grouped list for calls) instead of dashboard tiles.

## Login page (the first thing a tunnel visitor sees)
**Brief:** someone opens a link they were sent, with a password. In 3 seconds they should
know what this is and what to do. Getting in should already feel like the product.

**Concepts considered:**
| Concept | Orig | Fit | Feasible | Portable |
|---|---|---|---|---|
| **Answer the call to get in:** the receptionist's phone rings beside the form; the right password accepts the call and hands off into the console | 4 | 5 | 5 | 1 |
| iPhone passcode keypad as the password entry | 3 | 2 | 4 | 3 (the password isn't digits) |
| The console blurred behind a frosted sheet | 2 | 3 | 5 | 4 |

**Picked:** answer the call. The demo is about calls being answered, so entering it is one.

```
Idea:        The demo rings for you. Enter the password to pick it up.
Signature:   Right password: the accept button presses, the screen turns to "Connected 0:00",
             then the page hands off into the console. Wrong password: an iOS passcode shake.
Motion verb: Spring and settle (same as the console).
Screenshot:  The form on the left, the phone ringing with +91 120 456 7890 on the right.
```

**Layout:** a split frame. The form sits on 5 columns, left-aligned to the console's text line;
the device sits on the right half. On phones the device becomes an incoming-call banner above
the form, so the idea survives without a 600 px phone.

**Decisions:**
- It works without JavaScript: it's a real form that posts to `/login`, and the server renders
  errors into the same page. JavaScript adds the shake and the answer hand-off.
- `noindex`: a private demo.
- No skip link: the page is a single form, and the password field has focus on arrival, so
  the first Tab already lands past nothing.
- `font-display: optional` here (the console uses `swap`). On a slow first visit the login keeps
  the system font instead of repainting the headline. That repaint made mobile LCP 4.0 s.
- Idle: the accept button's pulse is the only motion, and it means "ringing". Off under reduced
  motion.

## QA (skill's shoot.mjs, against the live lab; pass 2)
- **Clean:** 0 axe violations, skip link first, every focus stop visible, no small targets, no overflow.
- **Speed:** mobile LCP 1.4 s with CLS 0.015 (throttled), desktop CLS 0.006, 57 fps desktop and phone.
- **Hover:** every hover target moves (`noHoverChange` and `colorOnly` empty).
- **Deliberate:**
  - `idleMotion: false`: the page is still at rest, as decided above.
  - `reduced.hiddenText: 6`: the phones' inactive screens and the closed capsule card, which are hidden
    by call state in every mode, not by motion.
- **Fixed in pass 1:**
  - The clinic buttons' accessible name didn't contain their visible text.
  - The test-call link was a 21 px tap target.
  - The phone frames were 1.5 screens tall on phones.
  - The capsule left a hole above the track.
  - The play buttons all had the same label.
- **Found by live calls:**
  - The patient's phone didn't show scripted calls; it now mirrors any call it didn't place.
  - The breathing ring restarted on every poll.
- **Removed accessory:** the backdrop blur on the lock-screen notification (invisible over a flat ground).

## Composition
```
desktop 1440
┌ bar: Clinic IVR · demo                               ● IVR  ● Patient  ● Reception ┐
│                                                                                    │
│ Call a clinic.                                      This is the real clinic       │
│ Watch it answer.            (h1, 72px)             phone system on a lab line...  │
│                                                     Place a scripted test call     │
│                                                                                    │
│  ┌────────┐          ( capsule: No call )            ┌────────┐                   │
│  │ patient│          ● Patient dials                 │ recep- │                   │
│  │ phone  │          ● Jio line                      │ tionist│                   │
│  │        │          ● Language                      │ phone  │                   │
│  │        │          ● Welcome & recording notice    │        │                   │
│  │        │          ● Menu                          │        │                   │
│  │        │          ● Staff phones ring             │        │                   │
│  └────────┘          ● Talking or voicemail          └────────┘                   │
│                                                                                    │
│ Every call, on record.                         [Calls|Alerts|Clinics|How it works] │
│ ┌──────────────── white card, grouped list ───────────────────────────────────────┐│
│ └─────────────────────────────────────────────────────────────────────────────────┘│
│ footer: small print                                                                │
```
