# Pretty Good AI — Voice QA Bot

Python voice bot for the Pretty Good AI AI Engineering Challenge. It behaves like a realistic patient, calls the assessment line, records/transcribes both sides, and helps identify material quality issues.

## Architecture at a glance

`Twilio outbound call -> bidirectional Media Stream -> FastAPI WebSocket -> OpenAI Realtime`

- Twilio handles the real phone call and MP3 recording.
- OpenAI Realtime handles low-latency speech-to-speech patient behavior.
- Realtime transcription stores both sides as labeled text.
- A post-call analysis command creates bug-analysis notes.
- The code refuses to call any number except `+18054398008`.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the design rationale.

## 1. Prerequisites

- Python 3.11+
- An **upgraded Twilio account** with one voice-capable phone number. Twilio trial accounts can call only verified recipient numbers, so a trial account generally cannot call the assessment line.
- OpenAI API key with Realtime access
- A public HTTPS URL pointing to this app (ngrok, Cloudflare Tunnel, or a small deployment)

## 2. Install

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\\Scripts\\activate
pip install -e '.[dev]'
cp .env.example .env
```

Fill in `.env`:

```dotenv
TWILIO_ACCOUNT_SID=...
TWILIO_AUTH_TOKEN=...
TWILIO_PHONE_NUMBER=+1...
PUBLIC_BASE_URL=https://abc123.ngrok-free.app
OPENAI_API_KEY=...
REALTIME_MODEL=gpt-realtime-2.1
ANALYSIS_MODEL=gpt-5-mini
REALTIME_VOICE=marin
```

Never commit `.env`.

## 3. Run the server

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

In another terminal, expose port 8000, for example:

```bash
ngrok http 8000
```

Copy the ngrok HTTPS URL into `PUBLIC_BASE_URL`, then restart the server.

Health check:

```bash
curl https://YOUR-PUBLIC-URL/health
```

Expected:

```json
{"status":"ok"}
```

## 4. Test locally before spending money

```bash
pytest -q
ruff check .
pgai scenarios
```

The tests verify the destination safety guard, scenario count, TwiML generation, and web server health. They do **not** place a phone call.

## 5. Make one real smoke-test call

Start with one scenario, listen to the result, and iterate before running finals:

```bash
pgai call 01
```

All real calls are hard-locked to the assessment number `+18054398008`.

Watch the server logs. After the call, you should get:

```text
artifacts/calls/<CALL_SID>/
├── call-status.jsonl
├── scenario.txt
├── transcript.json
├── transcript.txt
├── recording.json
└── recording.mp3
```

Check four things before continuing:

1. Recording contains both speakers and is understandable.
2. Transcript has both `PATIENT_BOT` and `OFFICE_AGENT` turns.
3. Conversation sounds natural and reaches the scenario goal.
4. Interruptions do not leave long overlapping audio.

## 6. Iterate, then complete at least 10 calls

Do **not** blindly run 10 calls before listening to the first few. The challenge explicitly values evidence of iteration.

Recommended progression:

```bash
pgai call 01
pgai call 07
pgai call 08
```

Fix prompt/VAD/turn-taking issues you hear. Commit that iteration. Then run the final diverse set:

```bash
pgai batch --count 10
```

The batch command pauses for confirmation between calls so you can avoid accidental spend and inspect quality.

## 7. Generate bug analyses

For one call:

```bash
pgai analyze artifacts/calls/<CALL_SID>
```

For all calls and a combined report:

```bash
pgai analyze-all
```

This creates `bug-analysis.md` inside each call folder and `artifacts/BUG_REPORT.md`. Manually verify every reported bug against the recording before submitting. Delete false positives and improve wording/location references.

## 8. What to commit to GitHub

Required final structure:

```text
.
├── app/
├── tests/
├── docs/ARCHITECTURE.md
├── artifacts/
│   ├── BUG_REPORT.md
│   └── calls/
│       ├── call-01-or-sid/
│       │   ├── recording.mp3
│       │   ├── transcript.txt
│       │   └── ...
│       └── ... minimum 10 complete calls
├── .env.example
├── .gitignore
├── pyproject.toml
└── README.md
```

Do not commit `.env`, API keys, Twilio auth tokens, or real patient information.

## Suggested 10-call final matrix

1. Simple scheduling
2. Rescheduling
3. Cancellation
4. Medication refill
5. Office hours + weekend probe
6. Insurance question
7. Ambiguous request
8. One intentional barge-in
9. Closed-day/conflicting-date probe
10. Multi-intent conversation

Use scenarios 11–12 as replacements if an earlier call is too short or technically poor. The submission needs **10 good full conversations**, not merely 10 dial attempts.

## Loom #1 — project walkthrough (max 3 minutes)

Keep webcam on and use your own voice.

**0:00–0:25 — Problem + goal**
- "I built a Python patient simulator that makes real calls to the assessment line and tests the office agent through realistic scenarios. My main design goal was conversation quality because that is the first evaluation gate."

**0:25–1:10 — Architecture**
- Show `docs/ARCHITECTURE.md` and `app/realtime_bridge.py`.
- Explain Twilio -> Media Stream -> OpenAI Realtime.
- Explain why direct speech-to-speech reduces latency compared with STT -> LLM -> TTS.
- Point out the hard-coded call allowlist.

**1:10–1:45 — Scenario design + iteration**
- Show `app/scenarios.py`.
- Explain that scenarios specify goals/pressure points rather than fixed dialogue.
- Mention one change you made after listening to an early call (for example VAD eagerness, shorter turns, or interruption behavior). Use a real change you actually made.

**1:45–2:20 — Evidence**
- Show one MP3 + corresponding transcript.
- Show one useful bug entry and point to its timestamp.

**2:20–2:50 — Testing and tradeoffs**
- Run `pytest -q` or show passing output.
- Explain that this is intentionally small rather than production infrastructure.

**2:50–3:00 — Close**
- "The repo includes setup instructions, 10+ recordings and transcripts, and the final bug report."

## Loom #2 — AI-assisted debugging recording

They specifically want to see your prompts and iteration. Record a **real** debugging session; do not fake a solved bug.

A good flow:

1. Start recording with webcam visible.
2. Show a reproducible issue from a smoke call or test (e.g. overlap after interruption, bad VAD pause, missing transcript turn).
3. Prompt your AI coding assistant with the symptom, relevant logs, and desired behavior — not "fix everything".
4. Ask it to explain the suspected root cause before changing code.
5. Review the diff yourself and question anything you do not understand.
6. Run the focused test / smoke call again.
7. If it still fails, give the new evidence and iterate once more.
8. End by explaining what changed and why.

Example prompt you can genuinely use if interruption audio overlaps:

```text
I have a Twilio bidirectional Media Stream bridged to OpenAI Realtime. During a barge-in test,
the remote agent starts speaking but some already-buffered patient-bot audio keeps playing over it.
Review app/realtime_bridge.py. First explain the likely buffering/turn-taking cause. Then propose the
smallest change that keeps Twilio playback and the Realtime conversation synchronized. Do not rewrite
the whole app. After the change, tell me exactly how to reproduce and verify the fix.
```

## Submission checklist

- Public GitHub repo
- Python source code
- README with setup/run instructions
- Architecture explanation
- Minimum 10 **good** calls
- MP3/OGG for every submitted call
- Two-sided transcript for every submitted call
- Clear bug report with call/timestamp references
- Public Loom walkthrough, <= 3 minutes, webcam on, your voice
- Public Loom AI-debugging screen recording, webcam on, your voice
- Same one caller phone number used for all assessment calls, submitted in E.164 format
- Never call any number other than the assessment number
