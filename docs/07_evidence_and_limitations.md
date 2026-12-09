# 07 · Evidence checklist, scenario results and limitations

## Status: PARTIAL

**Round 3 (latest).** Human testing found two transaction defects (a deferred confirmation created an order;
"half a dozen" became 12) and two setup problems. All four were reproduced, fixed and covered by tests, page checks and
synthetic-speech runs (`docs/13_round3_human_findings.md`). **None of the fixes has been re-tested by a person**, so the
status stays PARTIAL. The table below is the round-1 record and is kept as written.

| Core acceptance check | Result |
|---|---|
| Clean setup and import from the untouched workbook | **Passed** (fresh virtualenv, pinned installs, hash unchanged) |
| Full automated suite | **Passed**: 143 of 143 (`docs/evidence/pytest_results.txt`) |
| Spoken conversation persists exactly one correct order after explicit confirmation of the latest read-back | **Passed with a synthetic speaker; not run with a human.** Machine-generated Hindi speech went through the real browser capture path, Whisper, the dialogue, Piper and browser playback, and persisted one order of ₹3,440.00 with stock 26→16 and 19→9. |
| A non-order conversation creates no order | **Passed** by voice (callback, opt-out, human request, disconnect) and by test |
| Human speaking into a physical microphone | **Not verified.** The build workspace has no microphone or speaker. |
| LLM parser against the live API | **Not verified.** No API key was available. Contract-tested on a stub only. |
| Chrome Web Speech mode | **Not verified.** Google's recognition service is unreachable from the build workspace. |

Because the key check was not run with a real person speaking, the honest status is PARTIAL, not COMPLETE.

**Exact next step to reach COMPLETE** (about 10 minutes on a laptop with Chrome and a microphone): follow "Manual
voice test" in `README.md`: run the Hindi happy path on R064 and three exceptions by voice, then confirm in the
evaluator view that there is one order of ₹3,440.00 for R064, D007 stock is 16 and 9, and the non-order calls created
no order.

## Rubric-to-evidence checklist

| Category | Weight | Evidence | State |
|---|---|---|---|
| Working prototype and functional completeness | 25% | `tests/test_happy_path_and_integrity.py` (both fixtures, OMS JSON); `tests/test_api_nlu_and_business_rules.py::test_api_full_call_and_reset`; `docs/evidence/voice_smoke_synthetic.md`; `docs/evidence/sample_order.json`; `docs/evidence/evaluator_view.png` | Verified by test and synthetic voice; human voice pending |
| Conversation quality and naturalness | 20% | Speaks first, AI disclosure, verify-before-disclose, one question per turn, Hindi/Hinglish/English, switch keeps basket: `test_CS05…`, `test_SURPRISE1…`, voice scenario `switch_en` | Flow verified; naturalness of a live call is a human judgment not yet made. Replies are templates, not LLM-generated |
| Business logic and personalisation | 20% | `docs/04_business_rules_and_kpis.md`; `test_quantity_heuristic…`, `test_ranking…`, `test_cross_sell_is_single…`, `test_trade_up…`, `test_import_and_eligibility.py` | Verified by test |
| Technical architecture and integration | 15% | `docs/03_architecture.md`; typed actions, versioned drafts, transactional commit, idempotency, replaceable NLU and voice providers | Verified by test; LLM adapter unverified live |
| Exception handling and reliability | 10% | `tests/test_scenarios.py` (38 tests); voice scenarios callback, opt-out, human, disconnect | Verified by test and synthetic voice |
| Commercial thinking and scalability | 10% | `docs/04_business_rules_and_kpis.md` (KPI definitions, pilot), `docs/05_scale_roadmap.md` (500,000-outlet model, cost per confirmed order) | Written; projections only, no observed commercial result |

## Deliverables

| Brief deliverable | Where |
|---|---|
| A. Working prototype | `app/`, `README.md` |
| B. Architecture and scale roadmap | `docs/03_architecture.md`, `docs/05_scale_roadmap.md` |
| C. Business logic | `docs/04_business_rules_and_kpis.md` sections 1–5 |
| D. Business impact | `docs/04_business_rules_and_kpis.md` section 6 |
| E. Future roadmap | `docs/05_scale_roadmap.md` sections 2–6 |

## Workbook scenarios (19) → tests

All in `tests/test_scenarios.py`; all passed in the clean-room run. The brief and README say 20 scenarios; the sheet has 19.

| ID | Scenario | Test | Persisted evidence asserted |
|---|---|---|---|
| CS01 | Interested retailer | `test_CS01_…` | One order line P001 × 12, ₹2,112; stock 26 → 14 |
| CS02 | Busy retailer | `test_CS02_…` | Callback at 17:00 with consent; no order; eligible again only at 17:00 |
| CS03 | Out-of-stock SKU | `test_CS03_…` | P002 never in basket or order; one alternative offered; unmet-demand signal |
| CS04 | Quantity changed | `test_CS04_…` | Order line quantity 15 |
| CS05 | Language switch | `test_CS05_…` | Language `en`, basket preserved, order ₹3,440 |
| CS06 | Previous order complaint | `test_CS06_…` | High-priority complaint handoff; no order |
| CS07 | Box versus piece | `test_CS07_…` | Basket empty until a piece count is given |
| CS08 | Discount request | `test_CS08_…` | Pricing-request note; order at full billing price |
| CS09 | Not interested | `test_CS09_…` | Outcome `declined`; no order, no callback |
| CS10 | Human request | `test_CS10_…` | Human-request handoff; call ended; no order |
| CS11 | Ambiguous quantity | `test_CS11_…` | Basket empty until "12" is said |
| CS12 | SKU ambiguity | `test_CS12_…` | Pack question lists 200 ml, 500 ml, 1 litre; P001 chosen only after "500 ml" |
| CS13 | Stock constraint | `test_CS13_…` | Offered 8 of 20; order 8; stock 8 → 0 |
| CS14 | Cross-sell | `test_CS14_…` | Exactly one suggestion with reason; refusal → read-back without it |
| CS15 | Wrong retailer | `test_CS15_…` | No product words or numbers spoken; session unverified; no order |
| CS16 | Do not call again | `test_CS16_…` | Opt-out row; existing callback cancelled; future calls and callbacks blocked |
| CS17 | Summary correction | `test_CS17_…` | New full read-back; order has corrected quantity only |
| CS18 | Unclear speech | `test_CS18_…` | Low confidence, noise, silence: nothing added |
| CS19 | Demand signal | `test_CS19_…` | Competitor-promotion signal stored; no order |

## Surprise scenario types (6) → tests

| Surprise scenario | Test | Overlaps | Also by synthetic voice |
|---|---|---|---|
| Hindi → English switch | `test_SURPRISE1_…` | CS05 | `switch_en` |
| Out-of-stock product | `test_SURPRISE2_…` | CS03 | – |
| Complaint about a previous order | `test_SURPRISE3_…` | CS06 | – |
| Quantity changed midway | `test_SURPRISE4_…` | CS04, CS17 | `switch_en` |
| 10 boxes instead of 10 pieces | `test_SURPRISE5_…` | CS07 | – |
| Refuses order, agrees to callback | `test_SURPRISE6_…` | CS02, CS09 | `callback_hi` (callback), not the refusal variant |

## Required integrity tests

| Requirement | Test |
|---|---|
| Do-not-call | `test_do_not_call_always_wins[R001/R025/R082]`, `test_do_not_call_retailers_cannot_be_dialled`, `test_CS16_…` |
| Aggregate stock per SKU | `test_aggregate_quantity_per_sku_is_checked_against_mapped_distributor_stock` |
| Stock changing before commit | `test_stock_change_before_commit_blocks_order_and_requires_new_readback` |
| Duplicate confirmation | `test_duplicate_confirmation_creates_one_order_and_decrements_once` |
| Disconnect before confirmation | `test_disconnect_before_confirmation_creates_no_order` |
| Persistence failure | `test_persistence_failure_rolls_back_and_never_announces_success` |
| Model-supplied confirmation is not enough | `test_model_supplied_confirmation_is_not_sufficient`, `test_finalize_rejects_forged_state`, `test_llm_parser_cannot_bypass_the_confirmation_gate` |
| Unclear acknowledgment | `test_unclear_acknowledgment_never_creates_an_order` (8 phrasings) |

## Voice evidence (synthetic speaker)

`scripts/voice_smoke.py`, run against the server in the clean environment: **6 of 6 scenarios passed**, 26 spoken turns.
Recognition took a median 1.8 s (maximum 6.7 s on a cold model) on 2 CPU cores; the reply text followed a median 2.9 s
after the retailer stopped speaking, which includes the 0.9 s end-of-speech wait.

Defects this run found and that are now fixed and covered by tests:

- Whisper returned "दस्पीस" for "दस पीस"; the agent then took "कर दीजिये" as acceptance of its suggested 8. The read-back
  would have exposed it, but the order was not what was said. Fixed: glued number-plus-unit is parsed, and an unknown
  word next to a yes re-asks the quantity (`test_misheard_quantity_is_not_silently_replaced_by_the_suggestion`).
- The read-back was spoken twice after a declined cross-sell. Fixed (`test_CS14_…` asserts a single read-back).

## Remaining limitations

1. **No human voice test and no LLM run** (see status). Whisper-small was rejected for Hindi after measurement; turbo is the default.
2. **Synthetic speech is cleaner than a shop floor.** Noise, accents, overlapping speech and phone-line audio (8 kHz) are untested. A bare "हाँ" from the synthetic voice was mis-heard as "uh" in a probe; the agent then asks again.
3. **Half-duplex.** The retailer cannot interrupt the agent. About 3 s response latency on CPU.
4. **Rule parser coverage.** It handles the tested phrasings in Hindi, Hinglish and English. Unusual phrasing leads to a clarification or, after three misses, a human hand-off. It does not understand free-form reasoning.
5. **Replies are templates.** Grounded and short, but less varied than a person. LLM rewording is not implemented.
6. **Languages.** Hindi, Hinglish (input) and English only. The 70 retailers with other preferred languages are asked for permission to continue in Hindi/English or get a human follow-up. Nothing else is claimed.
7. **Web Speech mode** cannot detect a language switch by itself (the recogniser's language is fixed per utterance); it relies on "English please", a transliterated-English heuristic, or restarting after the switch.
8. **Identity verification** is a spoken shop-name check, not authentication.
9. **Simulated**: telephony, OMS, stock decrement, clock. Stock is a snapshot dated 2026-11-20.
10. **Box orders** can only be clarified, because the data has no pack hierarchy.
11. **Single-node SQLite, no authentication** on the evaluator API (including the stock tool and reset). Local demo use only.
12. **Persistence failure ends the call** with a human hand-off; there is no automatic retry.
13. **Commercial numbers are projections** built on stated assumptions.


---

# Round 2 update

Status by area, before/after and rubric mapping: `docs/10_round2_before_after.md`. Commands and outcomes:
`docs/VERIFICATION_LOG.md` (round 2). Overall status remains **PARTIAL** for the same reason as before: no person has
yet spoken to it through a microphone, and the LLM adapter has not been run against a live model.

## Round-2 evidence files

| File | What it is |
|---|---|
| `docs/evidence/round2/pytest_round2.txt` | Full suite on the final code: 242 passed |
| `docs/evidence/round2/voice_smoke_round2.md` and `.json` | 13 browser-audio scenarios with a synthetic speaker, first attempt |
| `docs/evidence/round2/voice_smoke_rerun1.json`, `…rerun2.json` | Re-runs of the two scenarios that failed at the first attempt |
| `docs/evidence/round2/voice_smoke_marathi_run2–4.json` | Marathi scenario repeated |
| `docs/evidence/round2/ui_check.json`, `ui_round2_full.png`, `ui_llm_fallback_warning.png` | Evaluator page checks and screenshots |
| `docs/evidence/round2/sample_test_record_automated.json` | Example of the downloadable text-only test record (filled by the script, not by a person) |

## Limitations after round 2 (replaces items 3–6 above; the others still stand)

1. **No human voice test.** Every audio result uses machine-generated speech in a quiet digital path.
2. **LLM adapter not run live.** Understanding is the rule parser. It now handles several requests per turn, references,
   budgets and refusals in the tested phrasings; unusual phrasing still leads to a clarification or a hand-off.
3. **Recognition varies.** The same synthetic sentence was transcribed differently between runs ("दस पीस" → "दा स्पीस",
   "पंद्रह" → "पंदा"). The assistant asks again and creates no order from a doubtful turn, but a caller may have to
   repeat. In the last runs a correction spoken over the read-back was misheard at the first attempt in 3 of 3 runs.
4. **Barge-in** works in local speech mode only, for utterances of 2.5 s or longer, and was tested without a real
   loudspeaker-to-microphone path. With loudspeakers it may hear itself; after two false alarms it switches itself off
   and the Stop button remains. In browser speech mode there is no barge-in.
5. **Playback reports come from the page.** The server checks them against the clip length it served, which stops an
   early or stale report, but it cannot prove a person heard the audio. A separate spoken yes is always required.
6. **Marathi is demonstration level**: wording not reviewed by a native speaker, a Hindi voice reads it, short replies
   are often misrecognised, and each turn takes two recognition passes. See `docs/11_language_capability.md`.
7. **Replies are still templates** unless `LLM_REPLY_MODE=naturalise` is used with a live model (unverified). They are
   grounded and short, and can sound repetitive.
8. **Latency**: median 4.8 s from the start of the caller's speech to the reply text on two CPU cores.
9. **Echo guard is text-based.** It compares recognised words with the assistant's last sentence. Short echoes
   (under four words) during playback are only caught when every word matches.
10. **Single process.** The per-call lock, duplicate-turn store and served-audio table assume one server process.
11. **Hand-offs are records, not routing.** No person or queue receives them in the prototype.
12. **Unmet-demand values are estimates** at billing price for stated quantities only; they are not lost revenue.
13. **The test record and Test-voice panel** keep text in the browser's session storage until the tab is closed. No
    audio is stored anywhere; the app offers no audio recording option.


## Round-3 evidence files (`docs/evidence/round3/`)

| File | Content |
|---|---|
| `pre_fix/` | Demo database copy, reproduction on the unfixed code, the new tests failing before the fix |
| `repro_after_fix.txt`, `confirmation_fuzz.txt` | The same phrases after the fix; 4,080 combinations, none accepted |
| `pytest_round3.txt` | Full suite on the final code |
| `ui_round3_check.json`, `ui_round3_check_final.txt`, four screenshots, `sample_evidence_export_before_reset.json` | Page check in Chrome |
| `ui_check_rerun_round3.json`, `ui_check_first_attempt_failed.txt` | Earlier page check: failed first on stale wording, then 25 of 25 |
| `voice_smoke_round3.json`, `voice_smoke_round3_transcript.txt` | 17 browser-audio scenarios with every recognised sentence |
| `voice_smoke_round3_recheck_after_diagnostics_change.json` | Five spoken scenarios repeated after the last correction |
| `audio_phrase_check_run1–3.json` and `.txt` | Spoken deferrals and quantities, three runs; `audio_phrase_check_earlier_code.json` is a run on earlier round-3 code |
| `voice_unavailable_reproductions.txt` | The five reproduced causes of "Local voice unavailable" |

All audio evidence uses machine-generated speech. It is not a human test.
