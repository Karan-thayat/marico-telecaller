# 13 · Round 3: defects found by human testing

**Build status: PARTIAL.** Two transaction defects and two setup problems were reported from human testing. All four
were reproduced in the build workspace before any code changed, then fixed and covered by tests. The fixes have not
been re-tested by a person at a microphone, so the build is not called ready.

No feature was added in this round. The only new code outside the four issues is what the checks themselves exposed
(listed under "Further defects found while verifying").

## What was preserved before changing anything

| Item | Where |
|---|---|
| The whole round-2 working tree as delivered, before any round-3 edit | `pre_fix_round2_working_tree.tgz` (delivered alongside the package) |
| The build workspace's demo database as it stood | `docs/evidence/round3/pre_fix/demo_state_in_build_workspace.sqlite` |
| Reproduction transcript of both transaction defects on the unfixed code | `docs/evidence/round3/pre_fix/repro_before_fix.txt` |
| The new regression tests failing on the unfixed code (60 failures) | `docs/evidence/round3/pre_fix/pytest_new_tests_before_fix.txt` |

The tester's own transcripts, test records and screenshots were not attached to the report and are not in the build
workspace, so they could not be copied here. They live in the tester's demo database. To keep them: press **Export
evidence (.json)** in the header before any reset. From this build on, **Reset demo state** downloads that export and
saves a copy in `data/exports/` before it deletes anything.

---

## 1. CRITICAL: a deferred confirmation created an order

### Reproduction (unfixed code, typed at a delivered read-back of P001 × 10)

| Said | Order created | Stock P001 |
|---|---|---|
| confirm tomorrow | **yes** | 26 → 16 |
| I will confirm tomorrow | **yes** | 26 → 16 |
| kal confirm karunga | **yes** | 26 → 16 |
| कल कन्फर्म करूँगा, "confirm kal karenge", "yes confirm tomorrow", "ok confirm it tomorrow" | **yes** | 26 → 16 |
| abhi nahi, kal confirm karna | no; but the assistant went straight to "which day and time shall I call?" | 26 |
| yes, but I need to check tomorrow; haan, lekin kal; don't confirm yet | no | 26 |

So three of the seven reported phrases, and four more wordings of the same meaning, placed an order.

### Root cause (checked in the code, not inferred)

`lexicon.affirmation_strength` returned "strong" whenever a positive word such as `confirm`, `yes`, `haan` or
`kar do` was present, unless a negation, one of a few hedge words (`lekin`, `but`, `pehle`) or a number was also
present. It had no notion of time, tense, postponement or conditions. "confirm tomorrow" contains "confirm" and none
of the blockers, so it was a strong yes.

Every order path used that one function, so all of them were open:

| Path | Where it trusted the keyword |
|---|---|
| Dialogue gate | `dialogue._ordering`: `if p.yes == "strong": return self._commit(...)` |
| Confirmation record | `actions.record_confirmation` → `lexicon.is_clear_confirmation` |
| Finalisation (also when called directly) | `orders.finalize_order` → `lexicon.is_clear_confirmation` on the stored words |
| LLM adapter | `nlu/llm.py` sets `yes` from the same function ("deterministic, never model-supplied") |

A second, smaller fault sat beside it: `dialogue._callback` treats a clock time as consent ("the retailer named the
time"). That is right for "call me at five" and wrong for "I'll confirm at five", which is not a request to be called.

### Fix

`lexicon.confirmation_decision(text, language)` now decides, and it reads meaning before keywords. The utterance is
split into clauses and checked in this order:

| Step | Finding | Verdict |
|---|---|---|
| 1 | Doubt ("maybe", "shayad") | `unclear` |
| 2 | Negation, alone | `decline` |
| 2 | Negation with a time, a future verb, "yet", "abhi" ("abhi nahi, kal…", "don't confirm yet") | `defer` |
| 3 | A condition or reservation ("but", "lekin", "if", "agar", "tabhi") | `conditional` |
| 4 | A delivery word with a time in the same clause as the confirmation ("confirm delivery tomorrow", "haan kal bhej do") | `delivery_unclear` |
| 4 | A delivery word with a time in a clause of its own ("…, delivery tomorrow", "…, kal bhej dena") | noted as a delivery request |
| 5 | A future or pending action ("will", "karunga", "dunga", "let me", "check", "sochta", "pehle", "after") | `defer` |
| 6 | Any time that is not now ("tomorrow", "kal", "later", "shaam", "Monday", "next week", "baje") | `defer` |
| 7 | A number, or an edit word ("aur", "bhi", "piece") | `edit` |
| 8 | Any word left over that is not an explicit yes or an empty word ("please", "ji", "the order", "abhi") | `unclear` |
| 9 | No explicit yes | `unclear` |
| 10 | Otherwise | `confirm` |

Only `confirm` can lead to an order. Step 8 is the fail-closed rule: a positive word surrounded by anything the
function does not positively recognise as empty is not a confirmation. The recogniser's misspellings of "confirm",
"order", "place" and the polite ending "दीजिए" are tolerated beside an explicit yes ("हाँ, कन सर्म कर दिजी"); nothing
else is.

All paths use it:

- `dialogue._route` and `dialogue._ordering` take the decision at the read-back; `p.yes` is no longer consulted there.
- `actions.record_confirmation` and `orders.finalize_order` call `is_clear_confirmation`, which is now
  `confirmation_decision(...).verdict == "confirm"`. A direct call with a forged confirmation record pointing at
  "confirm tomorrow" is refused (`test_backend_refuses_a_deferred_confirmation_even_if_the_dialogue_is_bypassed`).
- The LLM adapter cannot supply the verdict; a stub model that reports "confirmed" for every deferral creates nothing
  (`test_llm_claiming_confirmation_for_a_deferral_cannot_create_an_order`).
- `affirmation_strength` reports "strong" only when the decision is `confirm`, so no other part of the dialogue can
  treat "yes, tomorrow" as a firm yes.

What the retailer hears:

| Verdict | Reply | State afterwards |
|---|---|---|
| `defer` | "The order is not placed; it stays a draft. Would you like me to call you again later?" | No order. Read-back voided. A callback is created only if the retailer agrees and a time is settled. A clock time in the deferral is proposed back as a question, never scheduled. |
| `conditional` | "The order is not placed yet. Shall I place this order now? Please say yes or no." | No order. A plain yes then places it. |
| `delivery_unclear` | "I cannot promise a delivery date; the distributor arranges delivery. The order is not placed yet. Shall I place this order now?" | No order. A plain yes then places it. |
| `confirm` with a delivery request | "I cannot promise a delivery date; I have noted your request for the distributor's team." then the normal confirmation | Order saved. A `delivery_request` follow-up is recorded: "No delivery date was promised." |
| `decline` | "The order is not placed. What would you like to change?" | No order. |
| Change of mind after deferring ("no no, confirm it now") | The whole order is read again | No order until a yes after that fresh read-back. |

**A decision for you.** "confirm now, delivery tomorrow" places the order only when the delivery request stands in its
own clause after a clear confirmation; the reply promises no date. Run together without a pause ("confirm delivery
tomorrow") it is treated as unclear and the assistant asks. If you would rather never place an order when any
delivery time is mentioned, that is a one-line change (treat every delivery request as `delivery_unclear`).

---

## 2. QUANTITY: "half a dozen" became 12

### Reproduction (unfixed code)

| Said | Wanted | Got |
|---|---|---|
| half a dozen | 6 | **12** |
| half a dozen Parachute 1 litre | 6 | **12** |
| one and a half dozen | 18 | **6** |
| dedh darjan | 18 | **12** |
| six pieces, not a dozen | 6 | **12** |
| one dozen, then "no, make it half a dozen" | 6 | **12** |
| aadha darjan, आधा दर्जन, a dozen, ek darjan, two dozen, do darjan | 6, 6, 12, 12, 24, 24 | correct |

### Root cause (checked in `nlu/rules.py`)

1. "Half" was recognised only when the very next word was a unit. In "half **a** dozen" the article sits between, so
   "half" was dropped and the bare "dozen" counted as 12.
2. Fractions ("dedh", "dhai") were only combined with "hundred" and "thousand", never with a unit.
3. "one **and** a half dozen": "and" is the word that separates two requests, so the phrase was cut into "one" and
   "a half dozen", and the second half won.
4. A rejected quantity was recognised only in the Hindi order ("X nahi, Y"). In "six pieces, **not a dozen**" the
   rejected "dozen" was taken as a second quantity, and the last quantity overwrote the first.
5. When one product was given two different quantities, the first was silently used.

### Fix

- Quantities with a fraction are composed from their parts in front of a unit (`_mixed_number`): half, "N and a
  half", dedh (1.5), dhai (2.5), sawa (1.25), pauna (0.75), "saadhe N", "sawa N", "paune N"; an article between the
  number and the unit is allowed.
- The result is multiplied by the unit and must be a whole number of sellable units. "Half a piece" and "dedh piece"
  are not orders: the assistant says the quantity was unclear and asks.
- Rejected quantities are marked in every order: "not (a) X", "X nahi", "Y, X nahi", "instead of X", "X ki jagah Y",
  "from X to Y".
- Two different quantities for one product in one clause ("six pieces a dozen") are a conflict: nothing is added and
  the assistant asks (`quantity_unclear` in the decision trail).
- MOQ, stock and budget checks are unchanged and run on the converted number ("three dozen" of a product with 26 in
  stock is offered as "only 26 available, you asked for 36").
- A quantity change always voids the read-back; the corrected order is read again in full before a yes counts.

---

## 3. "Local voice unavailable", "Text only (testing)", "mic off (text mode)"

### What could and could not be established

The screenshot and the tester's server output were not available to the build, so the cause **on the tester's
machine** is not known and none is claimed. What that screen means in the code is known: `voice.provider_status()`
returned `available: false`, which happens for exactly four reasons, each reproduced here
(`docs/evidence/round3/voice_unavailable_reproductions.txt`):

| Cause | Reproduced by |
|---|---|
| The model files are not on disk. The delivered zip does not contain them (about 1.2 GB); `python scripts/download_models.py` fetches them. | Pointing the server at an empty models folder |
| The voice packages are not importable by the Python that runs the server (not installed, or installed into another virtual environment) | Fresh virtualenv with `requirements.txt` only |
| `VOICE_PROVIDER=none` in `.env` | Setting it |
| A model file is present but incomplete (interrupted download) | Truncating the encoder to 2 MB |

A fifth case does not show as "unavailable" at start-up: files of plausible size that fail to **load** (reproduced
with a truncated decoder: `Protobuf parsing failed`).

### Faults found in the build

1. The reason was shown only as a tooltip on the header tag; nothing on the page said what was wrong or what to do.
2. The page silently selected "Text only" (or Chrome's speech service when present) and carried on.
3. Availability meant "the files exist". Nothing loaded the models before a call, so case five surfaced as an HTTP
   500 in the middle of a call.

### Fix

- `app/voice/diagnostics.py` checks, in order: the setting, the Python in use, each package and its version, the
  models folder, each model file and its size, and (full check) loading the models, speaking a sentence and
  recognising it. Every failed step carries the exact command, using the server's own interpreter path.
- `python scripts/voice_doctor.py` prints that list. `GET /api/voice/diagnostics` serves it; panel 4 shows it under
  **Full voice check**.
- When voice is unavailable the header says **Local voice: NOT available**, and panel 2 shows a red box with the
  reason, the command, the server's Python and the models folder, and the sentence "This is not a voice demo." The
  local-speech option is shown but disabled. The page stays in **Typed test mode (no voice)** and does not switch to
  another speech engine by itself. The microphone label reads "mic off — typed test mode (not voice)".
- A model that fails while a call is running returns a clear message with the fix instead of a 500, the call is left
  untouched, and the failure appears in the diagnostics list.
- The three things are checked separately in panel 4: **microphone capture** (permission, device name, live level,
  and plain-language errors for a blocked page address, denied permission, no device or a busy device; it works
  without the speech models), **speaker playback**, and **recognition**.

**Human testing is not available in the build workspace** (no microphone, no speaker, no person). The microphone
check was exercised with a synthetic audio stream, which proves the page logic and nothing about a real device.

---

## 4. "retry_gap — minimum gap is 2 h"

This is the retry protection working as designed: the retailer had been called less than two hours earlier on the demo
clock. The rule is unchanged. What was missing was an explanation.

- The blocked-call message now says when the last attempt was, what the rule is, when the next attempt is allowed,
  and offers **Start this call with the demo override**.
- The override skips timing rules for that one call and is recorded in the decision trail. It is not offered, and has
  no effect, for do-not-call, in-call opt-out or the global calling hours
  (`test_override_never_bypasses_do_not_call`, `test_override_never_bypasses_an_in_call_opt_out`).
- **Reset demo state** now says that it deletes the demo's records, downloads a full text export first, and the
  server saves its own copy in `data/exports/` before deleting. If that copy cannot be written, nothing is deleted.
  **Export evidence (.json)** exports without resetting.

---

## Further defects found while verifying (all fixed, all with tests)

| Found by | Defect | Fix |
|---|---|---|
| New test | A bare quantity said at the read-back ("half a dozen") was applied to the product last *discussed*, which could be a declined cross-sell item not in the order | At the read-back a bare quantity corrects a line of that order; with several lines the assistant asks which |
| Spoken-phrase check | The recogniser wrote "देड़ दर्जन" for "डेढ़ दर्जन"; the unknown word was dropped and the order became 12 | That spelling is recognised, and any unknown word directly in front of "dozen" makes the quantity unclear (ask, never 12) |
| Spoken-phrase check | "एक दर्जन नहीं, छेह पीस": the replacement was garbled, so the negated dozen was added | A directly negated quantity is rejected even when its replacement was not understood; "छेह" is recognised as six |
| Spoken-phrase check | "आधादर्जन" written as one word was not understood | Fraction and unit run together are split |
| Browser-audio run | "हाँ, कन सर्म कर दिजी" (a clear spoken yes) was refused by the new strict rule because of the garbled verb ending | Misspellings of the polite ending are tolerated beside an explicit yes; deferral, negation, time and condition checks still run first |
| Clean-room run | With nothing downloaded, the voice check named the missing file as the "small" model, although the download command fetches "turbo" | The message now names both folders and says which one the command creates |

---

## Changed files

| File | Change |
|---|---|
| `app/lexicon.py` | `confirmation_decision`, `ConfirmationDecision`, marker vocabularies; `is_clear_confirmation` and `affirmation_strength` rebuilt on it |
| `app/dialogue.py` | Decision at the read-back; deferral, clarification, delivery-request and change-of-mind handling; bare quantity at the read-back; unclear-quantity question |
| `app/nlu/rules.py` | `_mixed_number`, unit conversion with whole-number check, rejected-quantity marking, conflict detection, unknown word before "dozen", spelling variants |
| `app/nlu/base.py` | `ItemMention.quantity_issue` |
| `app/nlg.py` | Seven reply templates in Hindi, English and Marathi |
| `app/voice/diagnostics.py` (new), `app/voice/local.py`, `app/voice/__init__.py` | Step-by-step diagnosis with fixes |
| `app/eligibility.py` | `overridable`, `explanation`, `next_allowed_at` |
| `app/server.py` | `/api/voice/diagnostics`, `/api/export`, archive before reset, voice failures reported instead of HTTP 500 |
| `app/static/app.js`, `app/static/index.html` | Voice banner, disabled option, microphone errors, diagnostics list, blocked-call explanation, export and reset flow |
| `scripts/voice_doctor.py`, `scripts/ui_round3_check.py`, `scripts/audio_phrase_check.py` (new), `scripts/voice_smoke.py` | Checks |
| `tests/test_round3_human_findings.py`, `tests/test_round3_setup_and_usability.py` (new) | Regression tests |
| `scripts/ui_check.py` | Waits for the new microphone-check wording; writes its records outside `docs/evidence/round2/` so a re-run cannot overwrite delivered evidence |
| `README.md`, `docs/07_evidence_and_limitations.md`, `docs/12_human_voice_test_sheet.md`, this file, `docs/VERIFICATION_LOG.md` | Documentation |

The earlier test files were not edited.

---

## Commands and results (final code)

Everything below was run by the build, in the build workspace. **No person spoke into a microphone.** Speech was
machine-generated and fed through the real browser capture path and the local recogniser.

| Check | Command | Result |
|---|---|---|
| New regression tests on the unfixed code | `python -m pytest tests/test_round3_human_findings.py -q` | **60 failed** (`pre_fix/pytest_new_tests_before_fix.txt`) |
| Full suite | `python -m pytest tests -q` | **380 passed** (`pytest_round3.txt`) |
| Original suite, files unchanged since the first delivery | `python -m pytest tests/test_import_and_eligibility.py tests/test_happy_path_and_integrity.py tests/test_scenarios.py tests/test_api_nlu_and_business_rules.py -q` | **143 passed** |
| Round-2 test files, byte-identical to the round-2 delivery | the four `tests/test_round2_*.py` files | **99 passed** |
| Clean copy, fresh virtualenv, core dependencies only | `pip install -r requirements.txt -r requirements-dev.txt`; `python -m app.importer`; `python -m pytest tests -q` | **379 passed, 1 skipped** (the skipped test needs the voice packages) |
| Workbook untouched | `sha256sum data/source/Marico_Synthetic_Data.xlsx` | `ae0c07a9…e167b7`, same as the uploaded file |
| 4,080 generated combinations of a yes with a time, negation, condition or future verb | inside the suite | 0 accepted as a confirmation (`confirmation_fuzz.txt`) |
| The actual page in Chrome, typed | `python scripts/ui_round3_check.py --novoice-base http://127.0.0.1:8012` | **46 of 46** (`ui_round3_check.json`, screenshots) |
| Earlier page check | `python scripts/ui_check.py --llm-base http://127.0.0.1:8011` | **25 of 25** after correcting the script (see first-attempt failures) |
| Browser audio, 17 scenarios | `python scripts/voice_smoke.py` | **17 of 17 passed; 12 without any repeated utterance, 5 after one or two** (below) |
| Spoken phrases, one attempt each, three runs | `python scripts/audio_phrase_check.py` | Deferrals creating an order: **0 of 21**. Wrong quantity added: **0 of 36**. Details below |

All evidence files are in `docs/evidence/round3/`.

### What the page check inspected in the database, not in the replies

| Case (typed into the page) | Orders | Stock | Callbacks |
|---|---|---|---|
| Each of the seven reported deferral phrases at a delivered read-back of P001 × 10 | 0 | P001 stays 26 | 0 |
| "haan, confirm kar dijiye" (control) | 1, total ₹1,760.00 | 26 → 16 | – |
| "Parachute 1 litre half a dozen", then yes | 1 order, one line P003 × 6, ₹1,968.00 | P003 136 → 130 | – |
| "one dozen", then "no, make it half a dozen" | draft shows 6; new read-back issued before a yes counts | unchanged until confirmed | – |

### Spoken deferrals and quantities (synthetic speech), one attempt per phrase

| Phrase | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| The seven deferral phrases | 0 orders, stock 26 | 0 orders, stock 26 | 0 orders, stock 26 |
| Control "haan, confirm kar dijiye" | **No order: heard as "हा, कन दरूम कार दीज़!", assistant asked again** | order placed | order placed |
| 12 quantity phrases: exact at the first attempt | 7 | 8 | 9 |
| …assistant asked again (nothing added) | 5 | 4 | 3 |
| …wrong quantity added | 0 | 0 | 0 |

The quantity phrases that were asked again were English phrases spoken inside a **Hindi** call ("half a dozen",
"one and a half dozen", "two dozen": the recogniser, set to Hindi, writes them as Hindi-script noise) and, in some
runs, "aadha darjan", "ek darjan" or "dedh darjan" when a word was garbled. The same English phrases in an
**English** call gave 6, 18 and 24 in three of three runs.

### First-attempt failures and repeats, reported separately

| Where | What happened at the first attempt | Then |
|---|---|---|
| Browser audio, final run: `switch_en` | "Yes, please place the order" heard as "S. Please place the order." → asked again | Passed on 1 repeat |
| `half_dozen_en` | The same sentence heard as "Desk please…" and "Des, please…" → asked twice | Passed when the retailer said "Yes, confirm the order." |
| `marathi_mr` | "होय, ऑर्डर कन्फर्म करा" heard as "होए आड़र कन सर्म करा" twice → asked twice | Passed on the third attempt |
| `barge_correction_hi` | One early sentence and the correction spoken over the read-back were garbled → asked again | Passed after 2 repeats |
| `defer_confirm_en` | One early sentence garbled ("कन है"), unrelated to the deferral | Passed after 1 repeat; the deferral itself was heard exactly |
| Spoken-phrase check, run 1 | The control confirmation was garbled and not accepted | Runs 2 and 3 accepted it at the first attempt |
| An earlier full browser-audio run on earlier round-3 code | Scenarios failed because the new strict rule refused "हाँ, कन सर्म कर दिजी" and because the scripted retailer answered a repeated question with a bare, clipped "हाँ" that was misheard | Tolerance for the garbled polite ending added; the scripted retailer now repeats its full sentence. **That run's log was overwritten by the final run, so its exact count is not on record.** |
| `ui_round3_check.py`, first full run | 1 check failed: the microphone-level check started its three-second window before the test sound was ready (a fault in the check, not the page) | 46 of 46 after preparing the sound first, and again on the final code |
| `ui_check.py` (round-2 script), first run in round 3 | Timed out waiting for the old microphone-check wording, which round 3 changed (`ui_check_first_attempt_failed.txt`) | Script updated to the new wording: 25 of 25 |
| Clean-room run | `test_missing_models_are_reported…` failed: it assumed the voice packages were installed. It also exposed a misleading message (the missing model was named "small" although the download fetches "turbo") | Message and test corrected; clean room 379 passed, 1 skipped |

After that last correction (a message in `app/voice/diagnostics.py`), these were repeated on the final code: the full
suite (380 passed), the original suite (143 passed), both page checks (46 of 46 and 25 of 25) and five spoken
scenarios (happy path, both deferrals, both half-dozen calls: 5 of 5, `half_dozen_en` again after 2 repeats). The
17-scenario run and the three spoken-phrase runs were done just before that correction and were not repeated in full.

---

## Remaining gaps

| Gap | Consequence | What closes it |
|---|---|---|
| **No human re-test of any of the four fixes.** No microphone, speaker or person in the build workspace. | The build stays PARTIAL. | Tests 7 and 8 and step 0 in `docs/12_human_voice_test_sheet.md`; send back the exported evidence |
| The cause of "Local voice unavailable" on the tester's machine is not known to the build | The page now names it; the build cannot | Run `python scripts/voice_doctor.py` there and send the output, or read the red box in panel 2 |
| The strict confirmation rule costs repeats when the recogniser garbles a clear yes | In the 17 spoken scenarios, 3 confirmations had to be said again (once, twice, twice); in one of three spoken-phrase runs the control yes was asked again. No order was wrongly created or wrongly refused for good: the assistant asks "please say yes or no". | A human test will show whether real voices are recognised better than the synthetic ones. Loosening the rule is possible but trades against defect 1, so it was not done without your decision |
| English quantity phrases spoken inside a Hindi call are usually not recognised | The assistant asks again; it never guesses | Speak the quantity in the call's language, or switch the call to English first; a bilingual recogniser setting would be new work |
| Deferral vocabulary is a list (Hindi, Hinglish, English, Marathi basics) | An unlisted way of postponing is still refused as "unclear" (step 8), but the reply is the generic "please say yes or no" rather than the deferral reply | Add words as testing finds them |
| Marathi deferral and quantity wording was not reviewed by a native speaker | As in round 2 | Native-speaker review |
| "confirm now, delivery tomorrow" places the order when the two parts are separate clauses | Design choice, described above | Your decision |
| LLM adapter against the live API; Chrome's own speech mode; real loudspeaker echo; more than one server process | Unchanged from round 2 | See `docs/VERIFICATION_LOG.md` |
