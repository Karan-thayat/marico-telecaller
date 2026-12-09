# Marico General Trade AI Telecalling — prototype

A simulated outbound sales call in the browser. The agent speaks first, verifies the retailer, asks about shelf stock,
recommends from that retailer's own history, builds a stock-checked basket, reads the whole order back, and creates one
correctly priced order **only after an explicit yes to the latest read-back**.

**Status: PARTIAL.** Human testing found two transaction defects (a deferred confirmation created an order; "half a
dozen" became 12) and two setup problems (voice unavailable with no explanation; retry gap with no explanation). All
four are fixed and covered by regression tests, page-level checks and spoken-phrase checks with a synthetic speaker
(`docs/13_round3_human_findings.md`). The fixes have **not** been re-tested by a person at a microphone, and the Anthropic
adapter still awaits live testing, so the build is not called ready.

Round 2 added: several requests in one utterance, references ("the first one"), refusal of rule-bypass requests,
interruption while the assistant speaks, a read-back that must be *heard in full* before a yes counts, protection
against late, duplicate and echoed turns, reconnect after a page reload, budget-aware ordering, explained
recommendations, structured hand-offs, an unmet-demand summary, a decision trail, Marathi at demonstration level,
and a Test-voice panel for the human microphone test.

Nothing here places a real call or sends a real order. Data is the synthetic workbook; telephony, OMS and stock
movements are simulated.

## 1. Set up

Python 3.11 or newer (built on 3.13).

```bash
python -m venv .venv
source .venv/bin/activate                 # Windows: .venv\Scripts\activate
pip install -r requirements.txt           # core: API, evaluator view, text adapter
cp .env.example .env                      # optional; defaults work, no secrets needed
```

Voice, choose one:

```bash
# A. Local offline voice (recommended; ~0.7 GB one-time download, ~1.2 GB on disk; about 2 GB of memory; no account)
pip install -r requirements-voice.txt
python scripts/download_models.py         # Whisper turbo + Hindi/English Piper voices  (--small for a lighter model)
                                          # Marathi uses the same recogniser and the Hindi voice; nothing extra to download
python scripts/voice_doctor.py            # checks packages, model files, model loading and a spoken round trip;
                                          # prints the exact fix for the first thing that is wrong

# B. No install: use Chrome. The page falls back to Chrome's Web Speech API (needs internet).
```

## 2. Import the workbook / reset demo state

```bash
python -m app.importer                    # validates and (re)builds data/demo.sqlite from data/source/Marico_Synthetic_Data.xlsx
python scripts/audit_workbook.py          # read-only audit report (counts, keys, joins, discrepancies)
```

The importer never writes to the workbook (its SHA-256 is checked before and after). Running it again is the reset:
orders, callbacks, tasks, opt-outs and stock changes are discarded and the mock OMS outbox is emptied. The
**Reset demo state** button in the page does the same.

## 3. Run

```bash
python -m app.server                      # http://127.0.0.1:8000   (HOST / PORT env vars to change)
```

Open the page in Chrome, allow the microphone, pick a retailer in the call list and press **Start simulated call**.

- The demo clock starts at 2026-11-20 11:00 IST (the workbook's reference date). Change it in the header.
- Retailers outside their window, not yet due, or just called are shown as blocked with the reason. **demo override**
  skips those waits. It never skips do-not-call or opt-outs.
- Voice selector: *Local speech*, *Browser speech* or *Typed test mode*. Typing is a test adapter, not evidence of voice.
- If the header shows **Local voice: NOT available**, panel 2 shows the reason, the command that fixes it, the Python
  the server runs under and the models folder. The page then stays in typed test mode and says so; it does not switch
  to another speech engine on its own. Run `python scripts/voice_doctor.py` for the step-by-step check.
- **Call not started: retry_gap** means the retailer was called less than two hours ago (demo clock). The message
  explains the rule and offers **Start this call with the demo override**, which skips timing rules for one call and
  never skips do-not-call, opt-out or the global calling hours.
- **Reset demo state** deletes the demo's records. It first downloads a full text export and saves a copy on the
  server in `data/exports/`. **Export evidence (.json)** does the export alone.
- In *Local speech* you can talk over the assistant and it stops. **Stop speaking / Correct order** does the same in
  every mode. An order read-back that was cut short, failed to play, or was interrupted by a page reload cannot be
  confirmed; the assistant reads the order again.
- Tabs under the draft: **decision trail** (timestamped facts and rule outcomes for the current call), orders,
  callbacks, handoffs, **unmet demand**, opt outs, signals, sessions.
- Panel **4 · Test voice**: microphone, speaker and one-sentence recognition checks, provider readiness, and a
  text-only test record to download. Microphone audio is recognised and discarded; it is never stored or exported.

Text replay without a browser (functional check only):

```bash
python scripts/replay.py R064 "Haan ji, boliye" "Parachute ka stock thoda kam hai" "500 ml ke 10 de dijiye" \
  "bas itna hi" "Haan, 10 litre bhej dena" "1 litre wala" "haan" "haan confirm kar dijiye"
```

## 4. Test

```bash
pip install -r requirements-dev.txt
python -m pytest tests -q                 # 385 tests, about 2 min with the voice packages, no network; without the voice packages 1 test is skipped
```

Voice smoke test with a synthetic speaker (needs option A plus Chrome and the two extra test voices):

```bash
python scripts/download_models.py --test-voices
python -m app.server &                    # in another terminal
python scripts/voice_smoke.py             # 13 scenarios, about 20 minutes; --only happy_hi,barge_correction_hi for a subset
python scripts/ui_check.py                # evaluator page checks (Test-voice panel, trail, record download)
python scripts/ui_round3_check.py         # deferred confirmations, dozen quantities, retry gap, reset export, through the page
python scripts/audio_phrase_check.py      # the same confirmation and quantity phrases spoken by a synthetic voice
```

This plays machine-generated retailer speech into the page's microphone stream, so capture, end-of-speech detection,
Whisper, the dialogue, Piper and playback all run for real. It is **not** a human microphone test. Recognition of
the same synthetic sentence varies between runs, so a scenario can fail when the assistant asks an extra question;
check that no order was created and run it again.

## 5. Human voice test (not yet run — this is what is still missing)

Follow `docs/12_human_voice_test_sheet.md` (about 20 minutes): device checks in the Test-voice panel, a simple order,
two products with a price question, a correction spoken over the read-back, a refusal with a callback, a disconnect
before confirmation and at least three surprises of your own. Each test lists the order count, stock change and task
that must result. Then press **Download test record (.json)** and keep the file as the evidence.

## 6. Optional language-model providers

For OpenAI, set the following in the app's private `.env` and restart the server:

```dotenv
NLU_PROVIDER=openai
OPENAI_API_KEY=your-openai-api-key
OPENAI_MODEL=gpt-4.1-mini
```

The app sends the transcript of the current turn and its conversation context to the Responses API. Pricing, stock checks and order confirmation run in the backend. The downloaded test record reports `understanding: openai` on turns the model handled. If the request fails, the record gives the reason for using the rule parser.

For Gemini, set the following in the app's private `.env` and restart the server:

```dotenv
NLU_PROVIDER=gemini
GEMINI_API_KEY=your-google-ai-studio-key
GEMINI_MODEL=gemini-3.5-flash-lite
```

Gemini receives the retailer transcript, the last agent prompt and product context to interpret each turn. The server validates the result, calculates prices, checks stock and requires explicit confirmation before saving an order. Gemini uses the existing template replies. The Test voice panel identifies the configured model. The downloaded test record reports `understanding: gemini` after a successful turn and a fallback reason if the rule parser took over.

### Anthropic

Put the key in the environment or in `.env` (never in a chat, a ticket or the repository):

```bash
NLU_PROVIDER=anthropic
ANTHROPIC_API_KEY=...            # your key
ANTHROPIC_MODEL=claude-haiku-5-5
LLM_TIMEOUT_SECONDS=8
LLM_REPLY_MODE=template          # or "naturalise" to let the model reword small-talk replies behind a validator
```

The model may fill the typed `ParsedTurn` (intents, item mentions, references, budget). It has no way to set a price,
stock figure, discount, distributor, total or confirmation, and any number it returns must occur in the caller's words.
Read-backs come from the validated basket through fixed templates. On a timeout, rate limit, unknown model, malformed
output or missing key the rule parser answers that turn, the reason is stored with the turn, and the page shows
"LLM not used for the last turn (reason)". The Anthropic path has been tested with stubs.

## 7. Where things are

| Document | Content |
|---|---|
| `docs/01_research_note.md` | Brief and workbook audit, environment findings, voice options compared, sources |
| `docs/02_implementation_plan.md` | Plan, requirements-to-evidence map, fixtures, milestones, plan changes |
| `docs/03_architecture.md` | Diagram, components, real versus simulated |
| `docs/04_business_rules_and_kpis.md` | When to call, what and how much to recommend, cross-sell, escalation, KPI plan and pilot |
| `docs/05_scale_roadmap.md` | 500,000 outlets a day: capacity, cost, consent, integration, rollout |
| `docs/06_demo_script.md` | 3–5 minute demo and the six surprise scenarios |
| `docs/07_evidence_and_limitations.md` | Rubric checklist, scenario results, limitations, status (round-2 update at the end) |
| `docs/08_baseline_report.md` | State before round 2, evidence level per feature |
| `docs/09_improvement_research_and_plan.md` | Round-2 research, language decision, prioritised plan |
| `docs/10_round2_before_after.md` | Status by area, before/after, rubric mapping, rollback |
| `docs/11_language_capability.md` | What Hindi, English and Marathi support means, and its measured limits |
| `docs/12_human_voice_test_sheet.md` | Plain-language test sheet for the human microphone test |
| `docs/13_round3_human_findings.md` | The four issues found by human testing: reproduction, root cause, fix, evidence, gaps |
| `docs/VERIFICATION_LOG.md` | What was run, what failed, what was fixed (both rounds) |
| `docs/evidence/` | Test output, voice logs, sample order JSON, screenshots; `round2/` for this pass |

Key API routes: `POST /api/calls`, `POST /api/calls/{id}/turn`, `POST /api/calls/{id}/audio`, `POST /api/calls/{id}/hangup`,
`POST /api/calls/{id}/playback`, `POST /api/calls/{id}/resume`, `GET /api/calls/{id}/utterances/{n}/audio`,
`GET /api/calls/{id}` (transcript, decision trail, tasks), `GET /api/orders/{order_id}`, `GET /api/state`
(orders, callbacks, handoffs, unmet demand), `POST /api/voice/transcribe`, `POST /api/reset`, `POST /api/clock`.

Round 3 adds `tests/test_round3_human_findings.py` (deferred confirmation, dozen quantities) and
`tests/test_round3_setup_and_usability.py` (voice diagnostics, retry gap, override limits, export before reset), and
the routes `GET /api/voice/diagnostics` and `GET /api/export`.

Test files: the four original files (143 tests) plus `tests/test_round2_turn_safety.py` (39),
`tests/test_round2_conversation_and_business.py` (40), `tests/test_round2_language.py` (13) and
`tests/test_round2_api.py` (7).
