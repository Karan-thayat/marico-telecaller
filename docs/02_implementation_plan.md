# 02 · Implementation plan (Phase 2)

Written after the audit, before feature code. Changes made later are recorded in section 7.

## 1. Architecture chosen

```
Browser (evaluator view)                    Backend (Python, Starlette)                 Storage
┌──────────────────────────┐   PCM/wav     ┌──────────────────────────────┐
│ mic → VAD → utterance    │ ───────────▶ │ voice provider: STT           │
│ audio player ◀ TTS wav   │ ◀─────────── │ voice provider: TTS           │
│ transcript · draft · JSON│   JSON        │                              │
└──────────────────────────┘ ───────────▶ │ NLU (rules | LLM) → ParsedTurn│
                                           │ Dialogue policy (state machine)│
                                           │ Typed actions: catalogue, stock,│──▶ SQLite
                                           │  recommend, basket, callback,  │    (retailers, products, history,
                                           │  handoff, opt-out, finalise    │     inventory, prefs, sessions,
                                           │ Mock distributor OMS           │──▶  orders, tasks) + OMS outbox JSON
                                           └──────────────────────────────┘
```

- **Thin browser, small backend, SQLite, replaceable voice provider**, as preferred in the brief I was given.
- The model/parser only converts speech text into a typed `ParsedTurn`. Every fact spoken comes from a backend action.
- The order commit is a single SQLite transaction guarded by backend state, not by anything the parser says.

### Alternatives rejected

| Alternative | Why rejected |
|---|---|
| Real telephony (Twilio/Plivo/Exotel) | Brief requires simulation or approved consent setup; no credentials; adds no rubric value over browser audio. |
| Speech-to-speech model as the whole agent | No credentials; confirm gate and stock checks become prompt-dependent; cannot be tested offline. |
| LLM-only dialogue with free-form tool calls | Cannot run here without a key; harder to prove "no order without confirmation". Kept as a pluggable parser instead. |
| Reading Excel at runtime | No transactions; stock decrement and idempotency need a database. |
| Whisper-base | Outputs Hindi in Urdu script (spike). |

### Risks and fallbacks

| Risk | Fallback |
|---|---|
| STT mishears brand/number | Fuzzy brand match; anything unresolved → one clarifying question; never guess. Evaluator can switch to Web Speech. |
| No microphone in build workspace | Synthetic-speech audio loop through the real browser capture path; human mic test documented and marked unverified. |
| No LLM key | Rule parser is default; LLM parser behind the same contract with contract tests on a stub transport. |
| Language switch undetected in Web Speech mode | Explicit "English please" intent, transliterated-English heuristic, and a manual language toggle. |
| Model download blocked on evaluator machine | Web Speech provider needs no download; text adapter remains for functional checks. |

## 2. Requirements-to-evidence map

### Deliverables

| Deliverable | Evidence in repo |
|---|---|
| A. Working prototype | `app/`, `README.md` run commands, `tests/`, `docs/07_evidence_and_limitations.md` |
| B. Architecture + scale roadmap | `docs/03_architecture.md`, `docs/05_scale_roadmap.md` |
| C. Business logic | `docs/04_business_rules_and_kpis.md`, `app/eligibility.py`, `app/recommend.py`, `app/dialogue.py` |
| D. Business impact | `docs/04_business_rules_and_kpis.md` (KPI plan, pilot design) |
| E. Future roadmap | `docs/05_scale_roadmap.md` (prototype → production) |

Note: the test files named in the tables below were later consolidated into four files; see section 7 and `docs/07_evidence_and_limitations.md` for the final mapping.

### Scoring categories

| Category (weight) | What will be shown | Evidence |
|---|---|---|
| Functionality (25%) | Agent speaks first, verifies, discovers need, builds basket, reads back, commits one order, emits OMS JSON | `tests/test_happy_path.py`, voice smoke log, OMS JSON sample |
| Conversation (20%) | Short turns, one question at a time, Hindi/Hinglish/English, switch keeps basket | `tests/test_language.py`, demo script |
| Business logic (20%) | Eligibility, ranked recommendation with reason, quantity heuristic, single cross-sell | `tests/test_eligibility.py`, `tests/test_recommend.py` |
| Architecture (15%) | Typed actions, versioned basket, transactional commit, idempotency, replaceable providers | `docs/03_architecture.md`, `tests/test_order_integrity.py` |
| Exceptions (10%) | Callback, complaint, human, wrong person, opt-out, decline, unclear speech, tool failure | `tests/test_exceptions.py`, `tests/test_scenarios.py` |
| Commercial + scale (10%) | KPI definitions, pilot, 500,000-outlet capacity maths, cost per confirmed order | `docs/04_…`, `docs/05_…` |

## 3. Fixtures (derived from the workbook, verified by `tests/test_fixtures.py`)

Demo clock default: **2026-11-20 11:00 Asia/Kolkata**.

### Fixture 1 — happy path: R064 Mahalaxmi Agency, Indore (Hindi, Kirana, distributor D007)

- Not DNC. Window 10:00–12:00. Purchase frequency 15 days.
- Relevant history at D007: P001 Parachute Coconut Oil 500 ml (last 9, avg 16/month, 32 days ago, stock 26);
  P006 Saffola Gold 1 litre (last 9, avg 16/month, 27 days ago, stock 19); P002 Parachute 200 ml (**out of stock**);
  P009 Saffola Oats 500 g (last 14, stock 8 → stock-constraint case).
- Expected order: P001 × 10 @ ₹176 = ₹1,760; P006 × 10 @ ₹168 = ₹1,680. **Total ₹3,440.00.**
- Expected stock after commit: D007/P001 26 → 16; D007/P006 19 → 9.
- "Saffola Gold 10 litre" must first ask 1-litre vs 5-litre pack, then confirm "10 packs of 1 litre".

### Fixture 2 — second retailer/distributor: R023 Patel Agency, Delhi (Hindi, General Store, distributor D003)

- Not DNC. Window 12:00–14:00 (set demo clock to 12:30). Frequency 25 days.
- History at D003: P002 Parachute 200 ml (last 3, stock 134); P006 Saffola Gold 1 litre (last 9, stock 167);
  P001 Parachute 500 ml (stock 11, Low) → trade-up hint has limited stock.
- Expected order: P002 × 6 @ ₹84 = ₹504; P006 × 12 @ ₹168 = ₹2,016. **Total ₹2,520.00.**
- Expected stock after commit: D003/P002 134 → 128; D003/P006 167 → 155.

### Negative fixtures

- R001 Sharma Traders, R025, R082: DNC → call can never start.
- R012 Gupta Stores, Madurai (Tamil, D002): unsupported preferred language → permission to continue in Hindi/English or human follow-up. P019 Saffola Honey is out of stock at D002.

## 4. Milestones, pass criteria and tests

| Milestone | Pass condition | Tests |
|---|---|---|
| A. Data + eligibility | Import yields 100/20/1000/200/100/19 rows with zero validation errors; source file hash unchanged; DNC always blocks; window, cadence, callbacks and retry limits behave as documented | `test_import.py`, `test_eligibility.py`, `test_fixtures.py` |
| B. Conversation | Agent speaks first, verifies before disclosure, asks shelf stock, recommends with reason and capped quantity, at most one cross-sell, language switch keeps basket | `test_happy_path.py`, `test_language.py`, `test_recommend.py`, `test_nlu.py` |
| C. Order integrity | No order without confirmation of the latest read-back; stock rechecked in the commit transaction; duplicate confirm → one order; persistence failure → no order and no success message; exact totals | `test_order_integrity.py` |
| D. Exceptions + evaluator view | Each exception persists the right task and no order; UI starts a call, shows transcript/draft/outcome; reset restores workbook state | `test_exceptions.py`, `test_scenarios.py`, `test_api.py`, browser smoke |
| Voice | Real audio in and out through the browser capture path produces the same persisted order | `scripts/voice_smoke.py` (synthetic speaker), manual human test in README |

Process per milestone: write the pass condition as tests, implement the smallest working version, run, inspect DB state,
fix, rerun affected tests, log in `docs/VERIFICATION_LOG.md`.

## 5. Calling and retry rules (documented defaults, all configurable in `app/config.py`)

- DNC (workbook flag or in-call opt-out) blocks every call, including consented callbacks. No override exists.
- Call only inside the retailer's preferred window, in Asia/Kolkata local time, and inside global hours 09:00–21:00.
- A consented, time-specific callback may be placed at its agreed time even outside the preferred window (still inside global hours).
- Cadence: a retailer is due when at least one SKU in history has `days since last order ≥ Purchase_Frequency_Days`.
- Retries: at most 2 attempts per retailer per day, at least 2 hours apart, at most 4 in any rolling 7 days.
  After an order or an explicit decline, no further call until the next cadence date unless a callback was agreed.

## 6. Order of work

1. Importer, schema, clock, eligibility (A).
2. Catalogue resolver, recommender, typed actions, basket, commit, OMS (C before B so the policy has real tools).
3. NLU rules, dialogue policy, NLG in Hindi and English (B).
4. Exceptions, API, evaluator UI, reset (D).
5. Voice providers, audio loop smoke test.
6. Scenario mapping, docs, clean-room run.

## 7. Plan changes after evidence

Recorded as they happened (details in `docs/VERIFICATION_LOG.md`).

| Change | Evidence that caused it |
|---|---|
| Local STT default changed from Whisper-small to **Whisper turbo** (small kept as `--small`) | On 16 synthetic Hindi utterances small mis-heard most brand and yes/no phrases; turbo was largely correct at 1.3–2.9 s on 2 cores |
| Consented callbacks are evaluated **before** retry limits (sections 5 above lists them the other way round) | Scenario CS02: a retailer with an agreed 17:00 callback was reported as blocked by the retry gap instead of "callback pending" |
| Added a guard: an unknown word beside a "yes" to a suggested quantity re-asks the quantity | First voice run: "दस पीस" was heard as "दस्पीस" and the suggested 8 was accepted |
| Test files were consolidated into four (`test_import_and_eligibility`, `test_happy_path_and_integrity`, `test_scenarios`, `test_api_nlu_and_business_rules`) instead of the nine named in section 2 | Fewer, larger files were quicker to keep consistent; every planned check exists |
| Voice verification uses a goal-driven synthetic retailer in a real browser rather than a fixed audio script | A fixed script cannot react when the recogniser mis-hears; the persona answers the agent's actual question |
| LLM reply rewording was not built | No key to verify it; templates keep every spoken number tied to a backend result |
