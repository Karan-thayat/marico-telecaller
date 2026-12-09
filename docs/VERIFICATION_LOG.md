# Verification log

Short record of what was run, what failed, and what was changed. Times are build-session order, 7 Dec 2026.

## Phase 1 — audit and feasibility

| Check | Result |
|---|---|
| Workbook audit script on all seven sheets | 100 / 20 / 1,000 / 200 / 100 / 19 rows; keys unique; no orphans; DNC = R001, R025, R082; reference date 2026-11-20 |
| Network probes | PyPI, npm, GitHub releases reachable; Hugging Face, OpenAI, Sarvam, Google blocked; Anthropic reachable but no key |
| sherpa-onnx 2.0.3 + Piper voice | Failed: no phonemiser in 2.x wheels |
| sherpa-onnx 1.12.40 Whisper Hindi | Failed: Devanagari text garbled (multi-byte tokens dropped) |
| Whisper-base Hindi | Rejected: output in Urdu script |
| sherpa-onnx 2.0.3 (STT) + piper-tts 1.9.0 (TTS) | Works; Hindi needs `max_tokens_per_second` raised |
| Whisper-small vs turbo on 27 synthetic Hindi/English utterances | Small: many Hindi errors ("हाँ जी, बोलिए" → "आजी, बोली ए"). Turbo: mostly correct, 1.3–2.9 s. **Turbo made default.** |

## Milestone A — data and eligibility

- First run: 15 of 15 passed (import counts, hash unchanged, invalid workbook rejected, DNC, window, cadence, retries, callbacks, unverified stock).
- Later change: scenario CS02 showed `retry_gap` reported instead of `callback_pending`. Consented callbacks are now evaluated before retry limits. Re-ran: pass.

## Milestones B and C — conversation and order integrity

| Failure found | Fix | Re-test |
|---|---|---|
| "Parachute 10 nahi 15 kar do" asked for a pack instead of editing the basket line | A change that names a product already in the basket edits that line | pass |
| "…10 piece aur badha do" was not treated as "10 more" | Increment marker after a conjunction applies to the previous item | pass |
| Parser collisions found by probing: "tha" read as 8, "few" as 5, "pack" as "pakka" (yes), "wet" as "wait" (no), "बड़ा" as "baar" | Vocabulary corrected; ambiguous number words count only in numeric positions | pass |
| After an accepted cross-sell the agent asked "anything else?" again | Goes straight to the read-back once the retailer has said they are done | pass |

Result: 32 of 32 in `test_happy_path_and_integrity.py`.

## Milestone D — exceptions and evaluator view

| Failure found | Fix | Re-test |
|---|---|---|
| "shaam ko" answer to "when should I call?" was treated as an identity answer during verification | Open callback questions are handled before verification | pass |
| "10 piece nahi, 10 box chahiye" set quantity 10 | Corrections are detected across commas; a box count on an existing line triggers the box clarification | pass |
| "1 box mein 12, to 120 piece" re-asked the box question | An explicit piece count wins over a box count in the same breath | pass |
| "abhi nahi" to a cross-sell would have started a callback flow | Bare "not now" is a callback request only before ordering starts or with a time | pass |

Result: 38 tests in `test_scenarios.py`, 58 in `test_api_nlu_and_business_rules.py`.

## Voice

| Run | Result |
|---|---|
| Browser audio loop, Hindi happy path, first run | **Failed check**: order had 8 Parachute, not 10. Whisper heard "दस्पीस"; "कर दीजिये" accepted the suggestion. Pipeline itself worked end to end. |
| Fix | Glued number+unit parsing; unknown word beside a yes re-asks quantity; confirmation vocabulary rejects glued numbers. Regression test added. |
| All six scenarios | 6 of 6 passed. Found duplicated read-back after a declined cross-sell; fixed; test added. |
| Evaluator page driven in headless Chrome (text mode) | No page errors after adding a favicon; screenshot saved |

## Phase 4 — clean-room acceptance

| Step | Command | Result |
|---|---|---|
| Fresh environment | `python -m venv .venv && pip install -r requirements.txt -r requirements-voice.txt -r requirements-dev.txt` | Installed pinned versions |
| Import | `python -m app.importer` | ok; counts as above; workbook SHA-256 `ae0c07a9…e167b7` identical to the uploaded file |
| Automated suite | `python -m pytest tests -q` | **143 passed** |
| Voice smoke (synthetic speaker, real browser audio) | `python scripts/voice_smoke.py` | **6 of 6 scenarios passed**; happy path order ₹3,440.00, stock 16 and 9 |
| Human microphone test | not possible here | **Not run** |
| LLM parser live | no key | **Not run** |

---

# Round 2 — improvement pass (7 Dec 2026)

Baseline first: `docs/08_baseline_report.md` (143 passed, workbook hash unchanged, rollback commit `064d7ea`).
Plan: `docs/09_improvement_research_and_plan.md`. Each row below is something that was run and observed.

## Milestone 1 — turn safety (read-back delivery, stale and duplicate turns, echo, reconnect)

| Check | Result |
|---|---|
| New tests written first (`tests/test_round2_turn_safety.py`), run against the new backend | First run: 17 errors, `log() got multiple values for argument 'kind'` (my own keyword clash). Renamed; all passed. |
| Yes before the read-back audio finished | No order; fresh full read-back; order only after `completed` + a new yes |
| Playback "completed" reported sooner than the clip length | Rejected (`rejected_too_early`); read-back not confirmable |
| Playback report alone | Never creates an order (asserted at action, dialogue and HTTP level) |
| Late turn answering an older utterance; same turn submitted twice; two confirmations at once; two retailers competing for the last stock | Discarded / processed once / one order / one order, stock never negative |
| Echo guard against **measured** recogniser output of the assistant's own speech | First version (word overlap ≥ 80%) caught 2 of 5 measured echoes: the recogniser writes "order" for "ऑर्डर", "प्लिस" for "प्लेस", splits words and writes numbers differently. Rewritten (loose word match, letter-run coverage, numbers ignored, a yes/no the agent did not say is never echo). It had also discarded a legitimate "Yes, place exactly this order" after playback; fixed. Now 19 of 19 cases. |

## Milestone 2 — several requests in one utterance, references, refusals

| Failure found | Fix | Re-test |
|---|---|---|
| "keep it under ₹2,000" read as the numbers 2 and 0 | Thousands separators joined before clause splitting | pass |
| "Rs. 1,500 se zyada nahi" created an order mention ("more than last time") | A clause holding an amount is not a relative-quantity request | pass |
| "No, make the Parachute 15" asked which pack | A product already in the basket resolves to that line | pass |
| "haan confirm kar dijiye" after an English read-back switched language and voided the read-back | A plain yes/no at confirmation never switches language | pass |
| "8 kyon?" and later "ये आठ पीस क्यों?" accepted the suggested 8 | A why-question about an offer explains and asks again; nothing is added | pass |
| Asking about an out-of-stock item did not record unmet demand | Recorded from stock questions too | pass |

## Milestone 3 — LLM adapter hardening (contract-tested; **not run live**)

| Check | Result |
|---|---|
| Stub transports for timeout, HTTP 429, 404 (unknown model), 529, 400, network error, malformed output, a number not in the utterance, missing key | Each falls back to the rule parser for that turn and records the reason (9 parametrised tests + missing-key test) |
| Model output containing a price, stock figure, discount or "confirmed" | No such field exists in the typed structure; extra fields are dropped; confirmation still needs the fixed-vocabulary yes after a delivered read-back |
| Server started with `NLU_PROVIDER=anthropic` and no key; evaluator page driven in Chrome | Warning chip "LLM not used for the last turn (no_api_key); rule parser answered"; call continued (`scripts/ui_check.py`) |
| Live API call | **Not run: no key in the environment.** |

## Milestone 4 — budget, why, hand-offs, unmet demand, trail

| Failure found | Fix | Re-test |
|---|---|---|
| Bare "no" to "firm or flexible?" would have been read as "flexible" | Asked again; unanswered defaults to firm | pass |
| "budget 2000 se zyada nahi" at "anything else?" was taken as "nothing else" and jumped to the cross-sell (seen in the UI screenshot) | A budget, complaint, discount or override statement is never an answer to "anything else?" | pass |
| "बजट दो हज़ार से ज़्यादा नहीं" not understood (spoken thousands), then a later "पाँच पैक" changed the wrong line | Spoken thousands ("दो हज़ार", "dhai hazaar", "two thousand five hundred") supported | pass |
| "एक सौ बीस पीस" set 20; "छब्बीस कर दो" was treated as "do it" | Compound hundreds; all Hindi number words 21–99 by exact spelling; a spelled number is never a bare yes | pass |
| A recommendation was dropped when the retailer ordered something else first | The suggestion is parked and asked again after their request is handled | pass |
| Decision trail showed the frozen demo clock on every row and had no "confirmation accepted" event | Real time (`at_utc`, seconds into call) added; `confirmation_accepted` event added | pass |

## Milestone 5 — Marathi and language switching

| Check | Result |
|---|---|
| Local recognition probes before choosing the language | Malayalam, Gujarati, Bengali unusable with local Whisper; Marathi usable on longer sentences when forced to `mr` |
| First Marathi text call | Every turn answered "system problem": the typed contract did not allow `mr`. The safe-failure path worked (no order, hand-off logged). Contract extended. |
| "…200 एम एल चे दहा पीस" gave 6 pieces | "चे" matched Hindi "छे" (six); Marathi particles are skipped in Marathi turns |
| "दहा पीस" lost; "हो, कन्फर्म करा" asked which item to change | "दहा" shared a matching key with Hindi "आधा", and "करा" with "अकरा" (11); Marathi numbers are matched by exact spelling first |
| Server killed by the memory limit during the first Marathi audio run (5.6 GB) | One Whisper instance per language. Replaced by a single instance with the language set per utterance: 1.8 GB resident, measured |
| "आणखी काही नको" recognised as "आनखी का हिना को" flipped the call to Hindi | Leaving the current language needs two points of evidence including a full word; particles alone never switch |
| "नको" recognised in Cyrillic, "हो, कन्फर्म करा" as Greek-letter noise | Output in a script the caller cannot have spoken is discarded; the assistant asks again |
| "हो हो, बोला" → "Ho bola…", "नाही नको" → "Na hi na ko." labelled English | English is accepted only if the words are English; Latin noise on a voice turn never switches language |

## Milestone 6 — browser: barge-in, playback reports, Test-voice panel

| Check | Result |
|---|---|
| `scripts/ui_check.py` (headless Chrome, synthetic microphone) | Microphone, speaker and one-sentence checks; readiness list; budget line; stop control; trail tab; text-only record download; LLM-fallback chip. First run: 1 mismatch (no `confirmation_accepted` event existed) → added. |
| Voice smoke, first run of the 7 new scenarios | Barge-in correction, early yes, echo leak, playback failure, microphone loss, reload: passed. Marathi: server out of memory (above). |
| Later full runs | One run heard "दा स्पीस" for "दस पीस": the assistant asked again and the scripted retailer had no answer → the mis-split is now parsed, and the scripted retailer repeats itself like a person would. One Marathi run heard "गोर्ड" for "गोल्ड": the assistant asked "Saffola Gold or Saffola Active?"; the scripted retailer now answers that. |

## Final regression (final code; nothing changed in `app/` afterwards)

| Step | Command | Result |
|---|---|---|
| Workbook untouched | `sha256sum data/source/Marico_Synthetic_Data.xlsx` | `ae0c07a9…e167b7`, same as baseline and as the uploaded file |
| Clean copy, fresh virtualenv, core dependencies only | `pip install -r requirements.txt -r requirements-dev.txt`; `python -m app.importer`; `python -m pytest tests -q` | Import ok; **241 passed, 1 skipped** (the audio-endpoint test needs the voice packages) |
| Full suite with voice packages | `python -m pytest tests -q` | **242 passed** (`docs/evidence/round2/pytest_round2.txt`). The 143 baseline tests are unchanged and pass. |
| Integrity re-checks inside that suite | – | Duplicate finalisation, simultaneous confirmations, two retailers competing for stock, stale confirmation, stock and price change before commit, persistence failure rollback, do-not-call and opt-out: all pass |
| Browser audio, 13 scenarios, synthetic speaker | `python scripts/voice_smoke.py` | **11 of 13 passed at the first attempt.** `switch_en` and `barge_correction_hi` failed on recognition variance; in both the assistant asked a follow-up question, the scripted retailer had no answer, and no order was created. |
| Re-run of those two (scripted retailer now answers; application code unchanged) | `python scripts/voice_smoke.py --only switch_en,barge_correction_hi` twice | **2 of 2 and 2 of 2 passed.** In both `barge_correction_hi` re-runs the spoken-over correction was misheard first ("पंदा", "पन्रा" for "पंद्रह") and succeeded when repeated. |
| Marathi scenario repeated | `--only marathi_mr` three more times | **4 of 4 passed** on the final code (it failed twice on earlier code; causes fixed or handled, see above) |
| Evaluator page checks | `python scripts/ui_check.py --llm-base http://127.0.0.1:8011` | **25 of 25 checks passed** (`docs/evidence/round2/ui_check.json`), including the LLM-fallback warning on a server started with `NLU_PROVIDER=anthropic` and no key |
| Timing over 94 spoken turns | from the voice logs | Recognition median 1.8 s, 90th percentile 2.8 s, maximum 7.5 s; speech start to reply text median 4.8 s (2 CPU cores) |
| Server memory with local voice | `ps` after a Marathi call | About 1.8 GB resident |

Summary and per-scenario detail: `docs/evidence/round2/voice_smoke_round2.md`.

## Not verified in round 2

| Item | Why | What would verify it |
|---|---|---|
| Human speaking into a microphone | No microphone, speaker or person in the build workspace | `docs/12_human_voice_test_sheet.md`, then send back the downloaded record |
| LLM adapter against the live API (understanding and rewording) | No API key in the environment | Set `NLU_PROVIDER=anthropic` and `ANTHROPIC_API_KEY` in `.env`, run a call, confirm the header shows the model and no fallback warning appears |
| Real loudspeaker echo | Echo was simulated by feeding the assistant's own audio into the microphone stream | Human test with loudspeakers |
| Chrome Web Speech mode, including `mr-IN` | Google's service is unreachable from the workspace | Run a call in "Browser speech" mode on a normal network |
| Marathi wording and Marathi recognition with a native speaker | No reviewer; no Marathi voice | Native-speaker review and test |
| More than one server process | Locks and served-audio table are in process memory | Shared lock and store, then the concurrency tests against two processes |


---

# Round 3 — defects found by human testing (status: PARTIAL)

Full account: `docs/13_round3_human_findings.md`. Evidence: `docs/evidence/round3/`. No feature work in this round.

## Preserved before any change

| Item | Where |
|---|---|
| Round-2 working tree as delivered | `pre_fix_round2_working_tree.tgz` (delivered beside the package) |
| Build workspace demo database | `docs/evidence/round3/pre_fix/demo_state_in_build_workspace.sqlite` |
| The tester's own transcripts, records and screenshots | **Not available to the build** (not attached). They remain in the tester's demo database until exported with **Export evidence (.json)** |

## Reproduced before fixing

| Issue | Observed on the unfixed code |
|---|---|
| Deferred confirmation | "confirm tomorrow", "I will confirm tomorrow", "kal confirm karunga" and four further wordings each created an order and took 10 units of stock (`pre_fix/repro_before_fix.txt`) |
| Quantity | "half a dozen" → 12; "one and a half dozen" → 6; "dedh darjan" → 12; "six pieces, not a dozen" → 12; correction to half a dozen → 12 |
| Voice unavailable | Five causes reproduced (`voice_unavailable_reproductions.txt`). The tester's own cause is not known |
| Retry gap | Rule working as designed; no explanation on the page |
| New regression tests, written first | 60 failed (`pre_fix/pytest_new_tests_before_fix.txt`) |

## Mistakes made during the round and what they changed

| What happened | Consequence |
|---|---|
| First version of the fix raised `NameError` at every confirmation (answered with the system-error hand-off; no order created) | Caught by the suite; decision now computed inside the confirmation branch |
| The original test `test_model_supplied_confirmation_is_not_sufficient` failed after the first fix (the backend refusal was no longer recorded) | The dialogue still calls the backend check when the parser claims a yes, so the refusal stays on record; the original 143 tests pass unedited |
| A patch script stopped on an assertion and applied nothing, unnoticed for one step | Re-applied; verified by test |
| A background verification chain kept running after it was "killed" and wrote into the next run's log | Those lines are removed from the filed transcript; results quoted are from the final chain only |
| Re-running `scripts/ui_check.py` overwrote four round-2 evidence files | Restored from the preserved round-2 archive; the script now writes elsewhere |
| The log of an earlier, partly failing browser-audio run was overwritten by the final run | Its failures are described in doc 13 without an exact count |

## Final results (final code)

| Step | Result |
|---|---|
| Full suite | **380 passed** |
| Original four test files (unedited) | **143 passed** |
| Round-2 test files (byte-identical to the round-2 delivery) | **99 passed** |
| Clean copy, fresh virtualenv, core dependencies | Import ok; **379 passed, 1 skipped** |
| Workbook hash | `ae0c07a9…e167b7`, unchanged |
| Page check in Chrome, typed (`ui_round3_check.py`) | **46 of 46**: seven deferral phrases → 0 orders, stock 26, 0 callbacks; half a dozen → saved order P003 × 6, ₹1,968.00, stock 136 → 130; retry gap explained and overridable; do-not-call not overridable; reset exports and archives first; no-voice page states the reason and the command |
| Earlier page check (`ui_check.py`) | **25 of 25** after correcting the script; its first run in this round failed on stale wording |
| Browser audio, 17 scenarios, synthetic speaker | **17 of 17; 12 with no repeated utterance, 5 after one or two repeats** |
| Spoken phrases, three runs, one attempt each | Deferrals creating an order **0 of 21**; wrong quantity **0 of 36**; quantities exact at first attempt 7, 8 and 9 of 12; control confirmation refused once in three runs (asked again) |
| After the last message-only correction in `app/voice/diagnostics.py` | Suite, original suite, both page checks and five spoken scenarios repeated: all passed |

## Not verified in round 3

| Item | Why | What would verify it |
|---|---|---|
| Any of the four fixes with a person at a microphone | No microphone, speaker or person in the build workspace | Step 0 and Tests 7 and 8 in `docs/12_human_voice_test_sheet.md` |
| The cause of "Local voice unavailable" on the tester's machine | Screenshot and logs not available to the build | `python scripts/voice_doctor.py` on that machine |
| Everything listed under "Not verified in round 2" | Unchanged | As listed there |
