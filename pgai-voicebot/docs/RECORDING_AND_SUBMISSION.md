# Recording and Submission Plan

## Before the final calls

1. Create the PG AI Athena test account for product context. Do not call the number shown on that confirmation page.
2. Confirm Twilio is upgraded and has one voice-capable caller number.
3. Run unit tests.
4. Run 1-3 smoke calls and listen end-to-end.
5. Make at least one real code/prompt improvement based on what you heard; commit it separately so iteration is visible.

## Final call quality gate

A call counts only if:
- it is a complete conversation, roughly 1-3 minutes when the scenario supports it;
- both speakers are clear;
- the patient bot responds to what the office agent actually said;
- turns are not dominated by long silence or overlap;
- the patient bot steers toward the intended scenario outcome;
- recording.mp3 and transcript.txt both exist.

If a call is bad, do not count it toward the 10. Run a replacement.

## Final bug report quality gate

For every bug kept in the report:
- verify it by listening to the audio;
- point to the exact call and approximate timestamp;
- explain why it is a product problem, not merely awkward wording;
- state expected behavior without inventing unsupported office policy;
- prefer 3-6 strong findings over many weak nitpicks.

## Final form

Submit:
- public GitHub URL;
- public Loom walkthrough URL;
- public AI-debugging Loom URL;
- the ONE Twilio caller number used for all calls in E.164 format.
