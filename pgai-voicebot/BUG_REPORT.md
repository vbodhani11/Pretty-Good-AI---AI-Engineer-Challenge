# Pretty Good AI / Office Agent — Bug Report

This report documents defects and quality issues observed in the **Pretty Good AI office
voice agent** (the system under test at `+18054398008`), based strictly on evidence from
actual completed test calls made by our caller simulator. It intentionally excludes:

- Issues that were caused by our own caller bot (see our internal fix history / commits instead).
- Issues that are more likely artifacts of the local development/sandbox environment than
  of the Pretty Good AI product itself (see "Test-environment notes" at the bottom).

Every finding below is backed by an exact Call SID and transcript timestamp. Where causation
is not proven, that is stated explicitly rather than implied.

All calls were placed to the single hard-locked assessment number `+18054398008`.

---

## 1. Repeated failure to locate the patient record after successful identity verification

**Severity:** High

**Calls:**
- `CAd27e3ffee62b46cc74d9d602e3eac295` (scenario 01)
- `CAb41e7049319eff193311a941785d9903` (scenario 01)
- `CAb77cbcd537f15a3a7016da36de7c0292` (scenario 03)
- `CA61ef55c10670d5641a0a433adc6564ad` (scenario 02)
- `CA24fc9d5db39a939ff85dda11586da2c4` (scenario 02)
- `CA53ef4f18a0d886ac485b13d92595040a` (scenario 01)

**Timestamp(s):**
- `CAd27e3ffee62b46cc74d9d602e3eac295` — record confirmed at 114.41s, appointment flow blocked at 127.45s
- `CAb41e7049319eff193311a941785d9903` — record confirmed at 088.59s, blocked at 109.68s
- `CAb77cbcd537f15a3a7016da36de7c0292` — record confirmed at 105.96s, failure at 122.26s
- `CA61ef55c10670d5641a0a433adc6564ad` — record confirmed at 120.38s, failure at 147.64s
- `CA24fc9d5db39a939ff85dda11586da2c4` — record confirmed at 149.66s, failure at 167.02s
- `CA53ef4f18a0d886ac485b13d92595040a` — record confirmed at 122.65s, failure at 141.23s

**Observed behavior:**
In every one of these 6 calls, the office agent walked the caller through a full identity
verification sequence (date of birth, name spelling, and/or phone number), explicitly
confirmed back that the details were correct, and then still reported it could not find the
patient's record, e.g.:

> `[141.23s] OFFICE_AGENT: I'm unable to find your record in our system, so I'll connect you to our patient support team for help.`

This happened regardless of which synthetic identity was used (Alex Morgan, Jordan Lee, Taylor
Reed), and regardless of whether identity fields were internally consistent across the call.

**Expected behavior:**
Either the identity verification step should not proceed to a false "confirmed" state if the
system cannot actually resolve a record, or the agent should offer a path forward (e.g. create
a new patient record, or clearly explain why lookup is failing) instead of confirming details
and then failing anyway.

**Why this matters:**
This is the single most impactful defect observed: it prevented every scheduling,
rescheduling, and cancellation scenario from reaching a successful outcome after the initial
call. A real patient going through 1–2 minutes of identity verification, being told their
details are correct, and then being told their record can't be found and getting transferred
to a dead line, is a severe, trust-breaking experience.

**Evidence:**
```
[122.65s] PATIENT_BOT: Yes, that's correct. You have the right phone number and date of birth. Thank you.
[141.23s] OFFICE_AGENT: I'm unable to find your record in our system, so I'll connect you to our patient support team for help.
```
(`CA53ef4f18a0d886ac485b13d92595040a`)

**Reproduction:**
Call the office agent, choose any scheduling/rescheduling/cancellation intent, and complete
the identity-verification sequence (DOB + name spelling, and/or phone lookup) when asked.

**Reproducibility:** Reproduced in 6 of 6 calls where identity verification was completed and
a scheduling/rescheduling/cancellation action was subsequently attempted.

**Notes / Caveats:**
- **Proven fact:** identity verification succeeded and was explicitly confirmed by the office
  agent in all 6 calls; "record not found" followed in all 6.
- **Proven fact:** in exactly one other call, `CA0f75f250bb94e6424f3bab2bc35fdc87`, the office
  agent instead proactively asked: *"would you like to create a demo patient profile?"* (36.33s),
  and that call went on to successfully book an appointment (see the "what worked" call below).
  That call never attempted to look up a pre-existing record — it created a fresh demo profile
  in-call instead.
- **Hypothesis, not proven:** these two facts together suggest the office agent's backend may
  not persist/seed patient records between independent calls, and that the "record not found"
  failures may stem from always trying to look up a record that never existed in the first
  place, rather than from a lookup-logic defect. We cannot confirm this from the caller side —
  it is plausible this is a test/demo-environment characteristic (see Test-environment notes)
  rather than a genuine product defect. What IS a fair product-level observation, if this
  pattern continues, is that the office agent inconsistently decides whether to offer profile
  creation vs. assume an existing record for what are functionally similar requests.
- We are explicitly **not** claiming the phone-number transcription issue (#3 below) causes
  this failure — it was only observed in one of the six affected calls.

---

## 2. Every failed lookup leads to a dead-end transfer, leaving the user's task unresolved

**Severity:** High

**Calls:** Same 6 calls as issue #1 above.

**Timestamp(s):**
- `CAd27e3ffee62b46cc74d9d602e3eac295` — 129.60s (transfer announced) → 135.53s (dead line)
- `CAb41e7049319eff193311a941785d9903` — 109.68s → 120.82s
- `CAb77cbcd537f15a3a7016da36de7c0292` — 129.60s → 135.53s
- `CA61ef55c10670d5641a0a433adc6564ad` — 147.64s → 167.96s
- `CA24fc9d5db39a939ff85dda11586da2c4` — 129.60s → 171.83s
- `CA53ef4f18a0d886ac485b13d92595040a` — 141.23s → 146.99s

**Observed behavior:**
After the record lookup fails, the office agent says it will transfer the caller to "patient
support." Every single one of these transfers reaches an automated dead end:

> `OFFICE_AGENT: Hello, you've reached the Pretty Good AI test line. Goodbye.`

The call then ends without the caller's original request (scheduling, rescheduling, or
cancellation) ever being resolved.

**Expected behavior:**
A "transfer to patient support" offer should lead to an actual support path — a live/simulated
agent, a voicemail, a callback queue, or at minimum a message that isn't a generic test-line
stub — so a real caller isn't left with an unresolved appointment issue and no path forward.

**Why this matters:**
This turns every failed-lookup call into a hard dead end. Combined with issue #1, it means no
scheduling/rescheduling/cancellation scenario that hits this path can ever complete
successfully, which is a significant product-level gap for a system whose whole purpose is
handling these calls end-to-end.

**Evidence:**
```
[147.64s] OFFICE_AGENT: I'm unable to locate your record in our system, so I can't reschedule your appointment right now. I can connect you to our patient support team for help. Would you like me to transfer you?
[149.90s] PATIENT_BOT: Yes, please transfer me...
[163.17s] OFFICE_AGENT: Thanks for now. Thank you.
[167.96s] OFFICE_AGENT: Hello, you've reached the Pretty Good AI test line. Goodbye.
```
(`CA61ef55c10670d5641a0a433adc6564ad`)

**Reproduction:**
Trigger issue #1 (a failed record lookup after identity verification), then accept the offered
transfer to patient support.

**Reproducibility:** Reproduced in 6 of 6 calls that reached a failed lookup and accepted transfer.

**Notes / Caveats:** This may be a deliberate stub/test-line behavior in a non-production
assessment environment rather than the agent's real production transfer target (see
Test-environment notes) — we cannot confirm what the transfer destination is in production.
The *fact* that every failed-lookup call in our evidence set dead-ends here, leaving the task
unresolved, is proven; whether this reflects the production experience is not.

---

## 3. Phone-number value corrupted when read back during identity confirmation

**Severity:** Medium

**Calls:** `CA53ef4f18a0d886ac485b13d92595040a`

**Timestamp(s):** Patient states the number at 097.96s; office reads back a truncated version
at 121.31s.

**Observed behavior:**
```
[097.96s] PATIENT_BOT: Yes, please use the phone number on file. It's 260-544-6406.
[121.31s] OFFICE_AGENT: I have your phone number as 260-6406 and your date of birth is April 12, 1990. Is that correct?
```
The office agent read back **"260-6406"** — the middle three digits ("544") were dropped —
despite the patient clearly stating "260-544-6406" moments earlier. This was verified from
both the transcript and the dual-channel call recording for this call.

**Expected behavior:**
The office agent should read back the exact 10-digit number it was given, or ask the caller to
repeat/confirm it if it isn't confident it captured it correctly.

**Why this matters:**
An incorrect phone number attached to a patient's file is a real-world data-integrity problem
independent of any one call's outcome — it could misroute callback attempts or confirmations
in a production system.

**Evidence:**
```
[097.96s] PATIENT_BOT: Yes, please use the phone number on file. It's 260-544-6406.
[121.31s] OFFICE_AGENT: I have your phone number as 260-6406 and your date of birth is April 12, 1990. Is that correct?
```

**Reproduction:** Provide a phone number during the phone-lookup identity-verification step
and listen for the office agent's read-back confirmation.

**Reproducibility:** One-off — observed once in `CA53ef4f18a0d886ac485b13d92595040a`. The same
phone number ("260-544-6406") was read back **correctly** in two other calls
(`CAb41e7049319eff193311a941785d9903` at 086.76s and `CA24fc9d5db39a939ff85dda11586da2c4` at
147.66s), so this does not currently appear to be a deterministic/guaranteed defect — it may
be an intermittent transcription or generation error on the office agent's side.

**Notes / Caveats:**
- **Proven fact:** the patient said the full 10-digit number; the office agent's confirmation
  omitted three digits.
- **Not proven:** whether this caused the subsequent "record not found" in the same call. The
  patient bot confirmed the (incorrect) truncated number as correct without flagging the
  discrepancy — that is a separate, now-fixed issue on **our** side (see caller-bot fixes
  below), not a Pretty Good AI defect. We are not claiming the truncation caused the lookup
  failure; we are only stating that an incorrect readback was followed by a lookup failure in
  this one call.

---

## 4. Garbled / non-sequitur utterances near failed transfers

**Severity:** Low

**Calls:**
- `CAd27e3ffee62b46cc74d9d602e3eac295` — 127.45s
- `CA61ef55c10670d5641a0a433adc6564ad` — 163.17s

**Timestamp(s):** As above, both immediately before the "test line" dead-end message.

**Observed behavior:**
```
[127.45s] OFFICE_AGENT: Okay, it's ringing now. Thank you.
```
```
[163.17s] OFFICE_AGENT: Thanks for now. Thank you.
```
Both statements are grammatically broken and contextually disconnected from the immediately
preceding conversation (neither call had discussed anything "ringing," and "thanks for now"
does not fit the flow).

**Expected behavior:** Coherent, grammatically correct speech throughout the call, including
during transfer/handoff sequences.

**Why this matters:** Minor on its own, but this is exactly the kind of glitch a real caller
would notice and find unsettling, especially right before being transferred.

**Evidence:** Quoted above.

**Reproduction:** Reach the failed-lookup → transfer-offer path (see issue #1/#2) and listen
for the office agent's speech in the few seconds immediately before the transfer completes.

**Reproducibility:** Reproduced in 2 of 6 calls that reached this path.

**Notes / Caveats:** This could be a genuine dialogue-generation glitch on the office agent's
side, or a TTS/transcription artifact produced during a system transition (e.g., truncated
audio while the call is being handed off internally). We cannot distinguish between these two
explanations from the caller side, so this is reported as an observed pattern, not a
root-caused defect.

---

## 5. Patient name corrupted during identity read-back, then falsely confirmed correct

**Severity:** Medium

**Calls:** `CA70b1dc35db93858fc7b32845ad92d628` (scenario 06)

**Timestamp(s):** Patient states the name at 020.57s; office reads back a corrupted
version at 062.21s.

**Observed behavior:**
```
[020.57s] PATIENT_BOT: Hi, I'm Jamie Rivera. I'm a prospective patient, and I just want to check if you accept my commercial insurance plan...
[062.21s] OFFICE_AGENT: I have your name as Janie Rivera and your date of birth as April 12th, 1991. Is that correct?
[064.08s] PATIENT_BOT: Yes, that's correct. So, with that confirmed, can you tell me if you accept my commercial insurance plan in general?
```
The office agent read back **"Janie Rivera"** — a one-letter corruption of the name
"Jamie Rivera" the patient clearly stated a single turn earlier. This is the same class of
defect as issue #3 (phone-number truncation), but on the name field, and in a scenario/persona
unrelated to the canonical Alex Morgan identity used elsewhere, showing it is not specific to
one particular test identity.

**Expected behavior:** The office agent should read back the exact name it was given, or ask
the caller to spell/repeat it if not confident it captured it correctly.

**Why this matters:** A corrupted name attached to a patient record is a real-world
data-integrity problem, and in this call it was compounded by our own (now-fixed) caller-bot
issue of accepting the incorrect read-back at 064.08s without objection — see "Our caller-bot
fixes" below. Together, an office agent that both corrupts identity data and confirms it as
correct back to the caller creates a silent, undetected data-quality failure.

**Evidence:** Quoted above.

**Reproduction:** Provide a name during an identity-verification step and listen for the office
agent's read-back confirmation.

**Reproducibility:** One-off — observed once in `CA70b1dc35db93858fc7b32845ad92d628`. Not
enough evidence yet to call this a deterministic/guaranteed defect; it may be an intermittent
transcription or generation error, structurally similar to issue #3.

**Notes / Caveats:**
- **Proven fact:** the patient said "Jamie Rivera"; the office agent's read-back one turn later
  was "Janie Rivera," and the patient bot at that time incorrectly accepted it as correct.
- **Not proven:** whether this specific corruption caused any downstream effect in this call,
  since the call was cut short by our own 240-second hard limit (see Test-environment notes)
  before the conversation reached a natural conclusion.

---

## 6. Insurer name substituted/hallucinated in a later turn

**Severity:** Medium

**Calls:** `CA70b1dc35db93858fc7b32845ad92d628` (scenario 06)

**Timestamp(s):** Patient states the insurer at 190.98s; office answers about a different
insurer at 225.99s.

**Observed behavior:**
```
[190.98s] PATIENT_BOT: Yes, it's Acme Health, a standard commercial PPO plan. If you can confirm you work with that plan type, that's helpful...
[225.99s] OFFICE_AGENT: Thanks for sharing. Pinnacle Orthopedics does accept most standard commercial PPO plans, including Hackney Health. You'll still want to bring your insurance card and photo ID...
```
The patient explicitly named their insurer as **"Acme Health"**; roughly 35 seconds later the
office agent responded about **"Hackney Health"** instead — a different, never-mentioned
insurer name. "Hackney Health" was not said by either party at any earlier point in this call.

**Expected behavior:** The office agent should answer using the exact insurer name the caller
just provided, or ask for clarification/repetition if it is unsure what was said, rather than
substituting a different name.

**Why this matters:** Answering a coverage question about the wrong insurer entirely defeats
the purpose of the question — a real patient would be given inaccurate information about
whether their actual plan is accepted, potentially believing (incorrectly) that they got a
real answer about their own insurer.

**Evidence:** Quoted above.

**Reproduction:** State a specific, distinctive insurer/plan name to the office agent and
listen for whether it is echoed back accurately in the agent's subsequent answer.

**Reproducibility:** One-off — observed once in `CA70b1dc35db93858fc7b32845ad92d628`. No other
call in our evidence set involved stating a named insurer to the office agent, so we cannot yet
say how often this recurs.

**Notes / Caveats:**
- **Proven fact:** "Acme Health" was stated once, by the patient, at 190.98s; "Hackney Health"
  was said once, by the office agent, at 225.99s, and never by either party before that.
- This finding is independent of issue #7 below (practice identity inconsistency), though both
  occurred within the same 225.99s utterance.

---

## 7. Practice identifies itself with two different names within the same call

**Severity:** Medium

**Calls:** `CA70b1dc35db93858fc7b32845ad92d628` (scenario 06)

**Timestamp(s):** Practice introduces itself at 018.00s; refers to itself differently at
225.99s.

**Observed behavior:**
```
[018.00s] OFFICE_AGENT: Thanks for calling Pivot Point Orthopedics, part of Pretty Good AI. How may I help you today?
...
[225.99s] OFFICE_AGENT: Thanks for sharing. Pinnacle Orthopedics does accept most standard commercial PPO plans, including Hackney Health...
```
The office agent introduced the practice as **"Pivot Point Orthopedics"** at the very start of
the call, then referred to itself as **"Pinnacle Orthopedics"** roughly 3.5 minutes later in
the same call.

**Expected behavior:** A voice agent representing a single practice should refer to that
practice by one consistent name throughout a call.

**Why this matters:** Self-inconsistent identity is disorienting for a real caller and
undermines confidence that the rest of what the agent says (including the insurance answer in
the very same sentence — see issue #6) is reliable.

**Evidence:** Quoted above.

**Reproduction:** Note the practice name given in the office agent's opening greeting, then
listen for whether the same name is used consistently later in the call.

**Reproducibility:** One-off — observed once in `CA70b1dc35db93858fc7b32845ad92d628`. This is
the first call in our evidence set long enough, and with enough later references to the
practice's own name, to have surfaced this pattern; we do not yet know if it recurs.

**Notes / Caveats:** "Pivot Point Orthopedics" also appeared as the self-identified practice
name in the unrelated call `CAc97fb56d09c5873ddd144545d3e59b21` (scenario 03), for context on
what the "normal"/expected name appears to be — "Pinnacle Orthopedics" only appeared this once,
in this one later turn.

---

## Test-environment notes (NOT Pretty Good AI product bugs)

These are documented for internal awareness only. They should not be cited as Pretty Good AI
product defects because they are more plausibly explained by the nature of a development/demo
environment than by the production agent's real behavior:

- **No apparent persistence between independent test calls.** Every call in our evidence set
  appears to start from a blank patient-record state; the one call that succeeded did so by
  creating a *new* demo profile within that same call rather than relying on a pre-existing
  record. Final scenario design should not assume a record created in one call will exist in
  a later, independent call (see `docs/FINAL_CALL_PLAN.md`).
- **"Pretty Good AI test line"** as the transfer destination is very likely a deliberate
  placeholder for this assessment/demo environment, not a production support line.
- **`CA70b1dc35db93858fc7b32845ad92d628` (scenario 06) was cut off mid-conversation at the
  240-second mark and was rejected from the final 10 submission calls for that reason.** This
  was caused by **our own** Twilio `time_limit` safety ceiling in `app/caller.py` (since raised
  to 300s) — it is explicitly **not** a Pretty Good AI defect. Issues #5, #6, and #7 above were
  observed earlier in that same call, before the cutoff, and remain valid findings independent
  of how the call ended.
