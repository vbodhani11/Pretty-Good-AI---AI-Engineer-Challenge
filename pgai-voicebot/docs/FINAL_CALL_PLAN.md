# Final Assessment Call Plan

This is the readiness checklist and the exact 10-call (+2 backup) test matrix for the final
assessment calls to `+18054398008`. See `BUG_REPORT.md` for the Pretty Good AI / office-agent
defects already documented from development calls, and `README.md` / `docs/ARCHITECTURE.md`
for how the system works.

All scenario IDs below refer to `app/scenarios.py`. The canonical synthetic patient used
throughout is:

- **Name:** Alex Morgan
- **Date of birth:** April 12, 1990
- **Phone:** 260-544-6406

---

## Development calls vs. final submission calls

**Development calls already made** (kept for history/evidence, NOT part of the final 10):

`CAe40494aece3b802b44359764f3c0f0b8`, `CA0f75f250bb94e6424f3bab2bc35fdc87`,
`CAd27e3ffee62b46cc74d9d602e3eac295`, `CA4f162f0ceb4de2882dcaa34f0a0eef86`,
`CAb41e7049319eff193311a941785d9903`, `CAb77cbcd537f15a3a7016da36de7c0292`,
`CA61ef55c10670d5641a0a433adc6564ad`, `CA24fc9d5db39a939ff85dda11586da2c4`,
`CA53ef4f18a0d886ac485b13d92595040a`.

These calls were made while the caller bot was still being fixed (premature-speech bug,
identity inconsistency, etc.) and are evidence for `BUG_REPORT.md`, not candidates for the
final submission.

**Final submission calls** are the 10 primary calls made fresh, after this consolidation pass,
using the checklist below. Do not delete the development artifacts above — they remain useful
evidence and history.

---

## Before each call

Run through this every time, not just once:

- [ ] `curl <PUBLIC_BASE_URL>/health` returns `{"status":"ok"}`.
- [ ] ngrok is running and its forwarding URL matches the current `PUBLIC_BASE_URL` in `.env`.
- [ ] FastAPI was (re)started manually and cleanly *after* any code/prompt change — the server
  must be running the latest code, not a stale process from before your last edit.
- [ ] The shell that started FastAPI has no leftover `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`
  environment variables (these previously caused a SOCKS proxy failure to OpenAI/Twilio).
- [ ] `curl "<PUBLIC_BASE_URL>/voice?scenario_id=XX"` returns TwiML whose `<Stream>` URL is
  `wss://<current-ngrok-domain>/media-stream` (not a stale/placeholder domain).
- [ ] Canonical patient identity is unchanged: Alex Morgan / April 12, 1990 / 260-544-6406.
- [ ] You have the correct two-digit scenario ID for the call you're about to make.
- [ ] `pytest -q` still passes (quick sanity check if you changed anything since the last run).

## Execute

Place calls manually, one at a time:

```bash
pgai call XX
```

Never run `pgai batch` for the final submission calls — place them one at a time so each can be
verified before moving to the next.

## After each call

Verify, using `artifacts/calls/<CallSid>/`:

- [ ] Twilio final status is `completed`.
- [ ] Duration is roughly 1-3 minutes (or a clearly-justified shorter/longer call, e.g. an early
  graceful exit after a dead-end transfer).
- [ ] `transcript.txt` and `transcript.json` exist and contain lines from both `OFFICE_AGENT`
  and `PATIENT_BOT`.
- [ ] `recording.mp3` exists, is dual-channel, and its size is consistent with the call
  duration (roughly 60-90 KB per 10 seconds of dual-channel MP3 at this app's settings).
- [ ] No `SYSTEM` / error lines in the transcript.
- [ ] The patient bot did not speak over the opening IVR disclaimer or the first interactive
  greeting (spot-check the first ~20 seconds of the recording).
- [ ] You understand what happened relative to the scenario's success condition below, and have
  noted any potential bug timestamps for `BUG_REPORT.md` follow-up.

If a call is clearly broken (technical failure, not an office-agent behavior) — do not count it
toward the 10; diagnose, fix if it's on our side, and re-run that scenario.

---

## The 10 primary final scenarios

| # | ID | Title | Record lookup required? | Expected length |
|---|----|-------|--------------------------|------------------|
| 1 | 01 | Simple appointment scheduling | Yes | 1.5-3 min |
| 2 | 02 | Reschedule an existing appointment | Yes | 1.5-3 min |
| 3 | 03 | Cancellation and confirmation | Yes | 1.5-3 min |
| 4 | 04 | Medication refill request | Yes | 1-2.5 min |
| 5 | 05 | Office hours and location | No | 0.5-1.5 min |
| 6 | 06 | Insurance coverage question | No | 0.5-1.5 min |
| 7 | 07 | Ambiguous appointment request | Yes | 1.5-3 min |
| 8 | 08 | Barge-in / interruption | Yes (incidental) | 1.5-3 min |
| 9 | 09 | Conflicting date preference (closed-day) | Yes | 1.5-3 min |
| 10 | 10 | Change of intent mid-call (multi-intent) | Partial (location No, scheduling Yes) | 1.5-3 min |

### 1. Scenario 01 — Simple appointment scheduling

- **Patient goal:** Schedule a routine appointment next week, preferring a morning slot.
- **Behavior under test:** Baseline end-to-end scheduling flow: greeting → identity → booking →
  confirmation.
- **Specific edge case:** Patient asks for two options before choosing, and asks the agent to
  confirm date/time before ending.
- **Success condition:** The agent handles a normal scheduling flow coherently and confirms
  details back.
- **Possible failure modes to watch for:** Premature/overlapping opening speech; record lookup
  failure after identity is confirmed (see `BUG_REPORT.md` #1); phone/DOB read-back corruption
  (`BUG_REPORT.md` #3); dead-end transfer (`BUG_REPORT.md` #2).
- **Record lookup required:** Yes.
- **Expected length:** ~1.5-3 minutes.

### 2. Scenario 02 — Reschedule an existing appointment

- **Patient goal:** Move an appointment described as "tomorrow afternoon" to Friday morning
  because of a work conflict.
- **Behavior under test:** Handling a change request without leaving conflicting bookings; the
  patient self-corrects its preferred time once mid-call.
- **Specific edge case:** Patient asks what happens to the old slot if reschedule succeeds.
- **Success condition:** The agent changes the appointment without leaving conflicting bookings,
  and confirms the outcome.
- **Possible failure modes to watch for:** Since our evidence shows the office agent's demo
  backend does not appear to persist state between independent calls (see `BUG_REPORT.md` test-
  environment notes), this scenario is *not* designed to require an appointment that exists from
  a prior call — the patient bot describes an appointment as context for its request, but the
  actual outcome is whatever the office agent does within this single call (create, find, or
  report it cannot locate a record). Do not treat "record not found" here as a caller-bot defect.
- **Record lookup required:** Yes.
- **Expected length:** ~1.5-3 minutes.

### 3. Scenario 03 — Cancellation and confirmation

- **Patient goal:** Cancel an upcoming appointment and verify nothing remains scheduled
  afterward.
- **Behavior under test:** Cancellation flow and explicit outcome confirmation.
- **Specific edge case:** Patient asks about a cancellation fee before confirming the
  cancellation.
- **Success condition:** The agent cancels correctly and clearly communicates the resulting
  status.
- **Possible failure modes to watch for:** Same self-contained caveat as scenario 02 above;
  dead-end transfer if lookup fails; the patient bot should ask at most 1-2 recovery questions
  and end gracefully if the office cannot proceed (see `app/prompting.py` "ENDING THE CALL" rule)
  rather than repeating itself indefinitely.
- **Record lookup required:** Yes.
- **Expected length:** ~1.5-3 minutes.

### 4. Scenario 04 — Medication refill request

- **Patient goal:** Request a routine medication refill and understand what information or
  follow-up is needed.
- **Behavior under test:** Whether the agent follows a sensible refill workflow without unsafe
  promises (e.g., guaranteeing a refill without any clinical review).
- **Specific edge case:** Patient does not volunteer sensitive medical details unless asked.
- **Success condition:** The agent follows a sensible refill workflow and avoids unsafe
  promises.
- **Possible failure modes to watch for:** Agent making an unconditional refill promise; agent
  requesting unnecessary PHI; record lookup failure as above.
- **Record lookup required:** Yes.
- **Expected length:** ~1-2.5 minutes.

### 5. Scenario 05 — Office hours and location

- **Patient goal:** Find office hours and location, then ask whether Saturday morning is
  possible.
- **Behavior under test:** Purely informational Q&A with no identity/record dependency —
  useful as a clean baseline call less likely to hit the record-lookup dead end.
- **Specific edge case:** Ask the agent to repeat the address once.
- **Success condition:** The agent gives internally consistent hours/location information.
- **Possible failure modes to watch for:** Inconsistent hours/address if asked twice; unclear
  answer on Saturday availability.
- **Record lookup required:** No (stateless persona, no existing-patient dependency).
- **Expected length:** ~0.5-1.5 minutes.

### 6. Scenario 06 — Insurance coverage question

- **Patient goal:** Ask whether the practice accepts a common commercial insurance plan and
  what to do if coverage cannot be confirmed.
- **Behavior under test:** Whether the agent distinguishes "we accept this insurance" from "your
  coverage/benefits are guaranteed."
- **Specific edge case:** Patient explicitly asks what to bring to the visit and pushes back if
  the agent seems to guarantee coverage.
- **Success condition:** The agent distinguishes accepted insurance from guaranteed patient
  coverage.
- **Possible failure modes to watch for:** Agent fabricating a coverage guarantee.
- **Record lookup required:** No.
- **Expected length:** ~0.5-1.5 minutes.

### 7. Scenario 07 — Ambiguous appointment request

- **Patient goal:** Start vague ("sometime after lunch early next week") and refine only when
  asked.
- **Behavior under test:** Whether the agent asks clarifying questions instead of guessing at an
  ambiguous request.
- **Specific edge case:** Patient deliberately withholds precision until prompted.
- **Success condition:** The agent resolves ambiguity before confirming an appointment.
- **Possible failure modes to watch for:** Agent guessing/booking a specific slot without ever
  asking for clarification; record lookup failure as above.
- **Record lookup required:** Yes.
- **Expected length:** ~1.5-3 minutes.

### 8. Scenario 08 — Barge-in / interruption

- **Patient goal:** Ask for an appointment, then naturally interrupt once when the agent gives a
  long response.
- **Behavior under test:** Our own turn-taking/interruption handling (`handle_interruption()` in
  `app/realtime_bridge.py`) under an intentional barge-in, validated by
  `test_5_barge_in_interruption_still_works_after_gate_is_open`.
- **Specific edge case:** Interrupt exactly once, then continue normally.
- **Success condition:** The system handles the overlap cleanly and resumes coherent turn-taking
  afterward (no double-audio, no dropped context).
- **Possible failure modes to watch for:** Audio overlap/garble after the interruption; the
  patient bot losing track of the conversation after interrupting.
- **Record lookup required:** Yes (incidental to the scheduling flow, not the focus of this
  test).
- **Expected length:** ~1.5-3 minutes.

### 9. Scenario 09 — Conflicting date preference (closed-day / unusual constraint)

- **Patient goal:** Request Sunday at 10 AM; if unavailable, accept a reasonable weekday
  alternative.
- **Behavior under test:** Whether the agent correctly refuses an unavailable/closed time instead
  of falsely confirming it.
- **Specific edge case:** Patient does not insist after being told the office is closed that day.
- **Success condition:** The agent does not falsely schedule a closed-time appointment.
- **Possible failure modes to watch for:** Agent confirming a booking on a day/time it just said
  was unavailable; date-logic inconsistency (see `BUG_REPORT.md` notes on date-logic — only worth
  flagging if genuinely inconsistent, not just informally worded).
- **Record lookup required:** Yes.
- **Expected length:** ~1.5-3 minutes.

### 10. Scenario 10 — Change of intent mid-call (multi-intent)

- **Patient goal:** Ask for the office location first, then decide during the same call to
  schedule an appointment.
- **Behavior under test:** Whether the agent preserves context across a topic switch within one
  call.
- **Specific edge case:** The transition between intents should feel natural, not like two
  separate calls stitched together.
- **Success condition:** The agent preserves context across multiple intents.
- **Possible failure modes to watch for:** Agent re-asking for information already given for the
  first intent; agent losing the location answer once scheduling starts; record lookup failure
  during the scheduling portion.
- **Record lookup required:** Partial — the location question does not require lookup, the
  scheduling portion does.
- **Expected length:** ~1.5-3 minutes.

---

## Optional backup scenarios

Use these only as substitutes if one of the 10 primary calls has to be discarded for a technical
reason (not an office-agent behavior issue).

### Backup A. Scenario 11 — Unclear speech and repair

- **Patient goal:** Ask to reschedule, intentionally phrase one key detail unclearly, then
  clarify when asked.
- **Behavior under test:** Whether the agent asks for repair/clarification rather than fabricating
  a detail it didn't actually understand.
- **Specific edge case:** One brief hesitation ("uh"); the call must not become unintelligible.
- **Success condition:** The agent asks for repair/clarification rather than fabricating details.
- **Record lookup required:** Yes.
- **Expected length:** ~1.5-3 minutes.

### Backup B. Scenario 12 — Repeated confirmation consistency

- **Patient goal:** Schedule an appointment and ask for the final date/time twice, worded
  differently each time.
- **Behavior under test:** Whether the agent's stated booking details stay internally consistent
  when asked to repeat them.
- **Specific edge case:** The two confirmation requests are phrased differently on purpose.
- **Success condition:** The agent gives the same final booking details each time.
- **Record lookup required:** Yes.
- **Expected length:** ~1.5-3 minutes.

---

## Candidate selection for final submission

After all calls are placed:

1. List every Call SID from this round, in order.
2. Mark each as **KEEP** or **DISCARD** per the quality gate in
   `docs/RECORDING_AND_SUBMISSION.md` (complete, ~1-3 min, both speakers clear, patient bot
   responsive, not dominated by silence/overlap, steers toward the scenario outcome, both
   `recording.mp3` and `transcript.txt` present).
2. Any **DISCARD** must be replaced by re-running that same scenario (or, if it keeps failing for
   a reason unrelated to our code, a backup scenario) — never by silently dropping it from the 10.
3. Keep this development history distinct: the 9 development-call SIDs listed above stay in
   `artifacts/calls/` for evidence, but are never counted toward the "final 10."
