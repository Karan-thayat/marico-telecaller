# 10 · Round 2: what changed, with evidence

Improvement pass on the existing prototype. Nothing was rebuilt; the stack is unchanged (Python, Starlette, SQLite,
local Whisper + Piper, plain JavaScript page). All 143 original tests still pass unmodified.

## Status by area

| Area | Status | Basis |
|---|---|---|
| Core ordering safeguards | **VERIFIED** (automated) | 242 tests pass, including duplicate finalisation, concurrent stock competition, stale confirmations, price and stock changes before commit, rollback, opt-outs. Browser-audio scenarios persisted the expected orders and stock. |
| Natural conversation: understanding several requests, references, refusals | **VERIFIED** (automated, rule parser) | `tests/test_round2_conversation_and_business.py` (40 tests) |
| Natural conversation: LLM adapter | **BLOCKED** for live verification; contract-tested | No API key in the build environment. Nine failure modes and the grounding guard are tested on stubs; the fallback warning was seen in the browser. No live model call was made. |
| Voice and interruptions | **PARTIAL** | Browser-audio runs with a synthetic speaker: 11 of 13 scenarios passed at the first attempt, the other two passed on re-run after the scripted retailer was taught to answer a follow-up question. Not tested: a human voice, real loudspeaker echo, phone-line audio, Chrome Web Speech mode. |
| Language support | **PARTIAL** | Hindi and English: typed and browser-audio tests. Marathi: typed tests pass; browser-audio passes with chosen phrases, a Hindi voice on both sides and no native review. Eight other workbook languages: permission or hand-off only. |
| Business additions (budget, explanations, hand-offs, unmet demand, decision trail) | **VERIFIED** (automated) | Typed tests, HTTP tests and the UI check. No commercial effect has been measured. |
| Human microphone verification | **NOT DONE** | Needs a person, a microphone and a speaker. The Test-voice panel and `docs/12_human_voice_test_sheet.md` are ready. |

## Before and after

| Topic | Before (baseline, `docs/08_baseline_report.md`) | After |
|---|---|---|
| Automated tests | 143 | 242 (143 unchanged + 99 new) |
| Browser-audio scenarios | 6 | 13 (+ interruption, early yes, echo, playback failure, microphone loss, reload, Marathi) |
| One utterance, several requests | One branch per turn; the rest was lost | Correction + price question, complaint + order, several products and packs are all handled in the turn |
| References | Only by product name | "the first one", "दूसरा वाला", "10 की जगह 15"; an unclear reference asks which line |
| Instructions to bypass rules | Discount requests noted | "Ignore stock", "apply a discount", "book it without confirming" are refused and logged; rules unchanged |
| Read-back | Confirmable as soon as the text was generated | Confirmable only when the audio of that exact utterance finished playing on the current basket version |
| Interruption | Half-duplex; the retailer could not interrupt | Speaking stops the assistant (local speech mode); a "Stop speaking / Correct order" button always works |
| Late, duplicate or simultaneous turns | Processed like any turn | Stale turns discarded, duplicate ids answered from the stored response, one turn at a time per call |
| Assistant hearing itself | No protection | Echo guard built on measured recogniser output; barge-in turns itself off after two false alarms |
| Page reload during a call | Call lost in the page | Reconnect button; the open question (or the whole read-back) is repeated |
| Parser fallback | Silent | Requested parser, parser used and reason stored per turn; warning chip in the page |
| LLM adapter | One generic fallback | Timeout, rate limit, unknown model, overload, bad request, network, malformed output and missing key are told apart; model numbers must occur in the utterance |
| Budget | "budget 2000" capped suggestions only | Firm limit or preference; spoken amounts; running total and remainder; asks before any change; never reduces a line or forces a cross-sell |
| "Why this quantity?" | Not answered | Answered from history, ordering cycle and distributor stock; shelf stock is quoted as the retailer's statement |
| Hand-off | One line of free text | Reason, languages, verified status, callback preference, open question, draft labelled as an unconfirmed draft, confirmation status |
| Unmet demand | Loose signal rows | One row per call and SKU with requested, available, outcome and time; estimates labelled; separate from orders |
| Evaluator trail | Raw action log | Timestamped events with basket version: eligibility, identity, recommendation basis, stock check, basket change, read-back delivery, confirmation, order, hand-off |
| Languages spoken | Hindi, English | Hindi, English, Marathi (see `docs/11_language_capability.md` for exactly what "Marathi" means here) |
| Hindi numbers | Up to 20 and a few tens | Every number word to 99, compound hundreds and thousands |
| Recogniser output | Trusted as given | Output in a foreign script or fake "English" is discarded and the assistant asks again |
| Memory for local voice | One Whisper instance per language (5.6 GB with three languages; the server was killed) | One instance, language set per utterance (1.8 GB measured) |
| Human test support | README steps | Test-voice panel (microphone, speaker and recognition checks, readiness list, notes, text-only record download) and a plain-language test sheet |

## Defects found by the round-2 checks and fixed

Listed in `docs/VERIFICATION_LOG.md` (round 2). The ones a user would have met in a live call:

1. A budget sentence ("…से ज़्यादा नहीं") was read as "nothing else" and jumped to the cross-sell.
2. "ये आठ पीस क्यों?" accepted the suggested eight pieces instead of explaining them.
3. "एक सौ बीस पीस" became 20; "छब्बीस कर दो" was treated as "do it".
4. A legitimate "Yes, place exactly this order" could be discarded as echo.
5. A Marathi sentence mangled by the recogniser flipped the call to Hindi.
6. Three languages loaded three copies of the speech model and the server ran out of memory.

## Mapping to the evaluation rubric (verified changes only)

| Rubric category | What round 2 adds that is verified | Evidence | Not verified |
|---|---|---|---|
| Working prototype and functional completeness | Read-back delivery gate; reconnect; 13 browser-audio scenarios | `tests/test_round2_turn_safety.py`, `tests/test_round2_api.py`, `docs/evidence/round2/voice_smoke_round2.md` | Human microphone |
| Conversation quality and naturalness | Several requests per turn, references, why-questions, interruption, repeat on doubt | `tests/test_round2_conversation_and_business.py`; scenarios `barge_correction_hi`, `yes_mid_readback_hi` | How natural it sounds to a person; LLM wording; live LLM understanding |
| Business logic and personalisation | Budget-aware ordering, explained recommendations, a parked suggestion is asked again | Budget tests (9), `test_why_question…`, `test_recommendation_is_asked_again…` | Effect on order value |
| Technical architecture and integration | Typed provider contract with failure classification; turn attribution; idempotent turns; single-model speech | `docs/03_architecture.md` (round 2), LLM contract tests, `test_stale_and_duplicate_turns_over_http` | Live LLM; multi-process deployment |
| Exception handling and reliability | Playback failure, microphone loss, reload, echo, stale and duplicate turns, unsupported script | Voice scenarios `playback_failure_hi`, `mic_lost_hi`, `reload_mid_readback_hi`, `echo_leak_hi`; echo test (19 cases) | Real acoustic echo; noisy shop audio |
| Commercial thinking and scalability | Unmet-demand summary, hand-off records and KPI definitions that these make measurable | `docs/04_business_rules_and_kpis.md` (round 2), `test_unmet_demand…`, `test_handoff…` | Any commercial result; these are definitions and data, not outcomes |

No score and no commercial uplift is predicted from these changes.

## Demonstrated versus planned

| Demonstrated in this build | Planned or documented only |
|---|---|
| Everything in the "After" column above, at the evidence level stated | LLM understanding and LLM rewording on a live model |
| Marathi as a third language at demonstration level | Marathi with a native voice, an Indian-language recogniser and reviewed wording; the other eight languages |
| Barge-in with a synthetic speaker | Barge-in with real loudspeaker echo; phone-line (8 kHz) audio; telephony |
| Single server process | Shared locks and stores for several processes; the 500,000-outlet design in `docs/05_scale_roadmap.md` |
| Unmet-demand and hand-off data captured | Feeding them to a distributor or a field-sales system |

## Rollback

The package includes its local git history. The baseline is commit `064d7ea` ("baseline before improvements"); the
round-2 work is uncommitted in the working tree and nothing was pushed anywhere. `git stash -u` returns to the
baseline and `git stash pop` brings round 2 back. The round-1 package delivered earlier is the same baseline. Individual features can be switched off without
code changes: untick "Let me interrupt" (barge-in), `NLU_PROVIDER=rules`, `LLM_REPLY_MODE=template`; removing `"mr"`
from `SUPPORTED_LANGUAGES` in `app/config.py` returns Marathi retailers to the permission-or-hand-off path.
