# 03 · Product and technology architecture

## Diagram

```mermaid
flowchart LR
  subgraph Browser["Browser - evaluator view (thin client)"]
    MIC["Microphone capture + energy VAD"]
    SPK["Audio player"]
    UI["Call list · transcript · draft · order JSON · tasks"]
    WS["Chrome Web Speech API (optional STT/TTS)"]
  end
  subgraph Backend["Backend - Python / Starlette"]
    API["HTTP API"]
    STT["Voice provider: STT (Whisper via sherpa-onnx)"]
    TTS["Voice provider: TTS (Piper)"]
    NLU["NLU: rule parser (default) or LLM parser -> typed ParsedTurn"]
    DM["Dialogue policy (state machine, one open question)"]
    ACT["Typed actions: catalogue · stock · recommend · basket · callback · handoff · opt-out"]
    FIN["finalize_order: confirm gate + stock recheck + single transaction + idempotency"]
    ELIG["Eligibility: DNC · window · cadence · callbacks · retries"]
    OMS["Mock distributor OMS (JSON outbox)"]
  end
  DB[("SQLite: workbook tables, simulated stock, sessions, transcript, draft versions, orders, tasks, action log")]
  XLSX["Marico_Synthetic_Data.xlsx (read-only)"]

  MIC -- "WAV utterance" --> API --> STT --> NLU --> DM --> ACT --> DB
  WS -- "text + confidence" --> API
  DM --> FIN --> DB
  FIN --> OMS
  DM -- "reply text" --> TTS -- "WAV" --> SPK
  API --> UI
  ELIG --> DB
  XLSX -- "validated import / reset" --> DB
```

Plain-text fallback: browser mic → `/audio` → STT → NLU → dialogue policy → typed actions → SQLite; reply → TTS →
browser. Order commit is a separate, gated transaction that also writes the mock OMS JSON.

## Components: real versus simulated

| Component | What it is in this prototype | Real or simulated |
|---|---|---|
| Outbound call | Evaluator presses "Start simulated call"; eligibility is enforced first | **Simulated.** No telephony, no number is dialled |
| Voice interface | Browser microphone and speaker, half-duplex turn taking | Real audio |
| Speech-to-text | Whisper turbo (int8) through sherpa-onnx on the server; or Chrome Web Speech API | Real models, local, no credentials |
| Text-to-speech | Piper voices `hi_IN-priyamvada`, `en_GB-alba`; or browser `speechSynthesis` | Real models, local |
| Language model | Deterministic Hindi/Hinglish/English parser by default; optional Anthropic LLM parser behind the same typed contract | Rule parser real and tested; **LLM path implemented, not verified live (no key)** |
| Conversation logic | State machine in `app/dialogue.py` | Real |
| Recommendation engine | Transparent heuristics over purchase history, cadence and mapped-distributor stock in `app/recommend.py` | Real logic on synthetic data |
| Data integration | Validated workbook import to SQLite; joins by `Retailer_ID`, `SKU_ID`, `(Distributor_ID, SKU_ID)` | Real import of synthetic data |
| Inventory | Workbook snapshot of 2026-11-20, decremented when an order commits | **Simulated stock** |
| Order management | `orders` + `order_lines` tables and one JSON file per order in `data/oms_outbox/` | **Mock OMS** |
| Human escalation | `handoffs` table (complaint, human request, language support, pricing request, system error) | Task record only; no CRM integration |
| Clock | Configurable demo clock in Asia/Kolkata | Simulated time |

## How each part works

**Voice in.** The page captures microphone audio, detects the end of an utterance with an energy threshold and 0.9 s of
silence, and posts one WAV per turn. The server runs Whisper with automatic language identification; if the detected
language is not Hindi or English it re-decodes in the session language. The detected language is passed on as a hint,
which is how a retailer who simply starts speaking English is followed. The microphone is closed while the agent speaks.

**Understanding.** A parser turns the transcript into a `ParsedTurn`: intents, product keywords, pack measures, numbers,
units (piece / box / dozen), relative quantities ("more than last time"), a callback time and a yes-strength. It contains
no prices, no stock and no "order confirmed" field. Devanagari and romanised text are normalised to one matching key so
"पैराशूट", "parachute" and "parashoot" meet the same vocabulary, with fuzzy matching for mis-heard brand names.

**Conversation state.** `Session` holds phase, verified flag, reply language, the basket and its version, the single open
question (`pending`), queued item mentions, the last complete read-back and any confirmation. It is saved to SQLite
after every turn. Because the open question is data, it can be re-asked in another language or after an interruption
without losing the basket.

**Typed actions.** `app/actions.py` is the only path to facts and state changes: `check_stock`, `validate_quantity`,
`purchase_history`, `recommendations`, `cross_sell`, `basket_set`, `basket_remove`, `create_callback`,
`create_handoff`, `record_opt_out`, `record_demand_signal`, `mark_readback`, `record_confirmation`. Rules enforced there:
distributor always from `Retailer_Master`; no purchase history before verification; missing stock is "unverified";
every basket change bumps the draft version and voids the read-back.

**Validation.** Exact SKU, pack and selling unit must be resolved; quantity must be a positive whole number at or above
MOQ and at or below the mapped distributor's stock, checked per aggregated SKU line. Stock is checked when recommending,
when accepting a quantity, before the read-back and again inside the commit transaction.

**Order commit.** `orders.finalize_order` takes no "confirmed" argument. It requires (1) a complete read-back of the
current basket version, (2) a confirmation for that version whose stored retailer utterance passes a fixed-vocabulary
"clear yes" check, (3) unchanged prices and (4) sufficient stock, then decrements stock and inserts the order in one
`BEGIN IMMEDIATE` transaction. `session_id` and the idempotency key are unique, so a retry returns the same order.
The agent announces success only after `COMMIT`.

**Voice out.** Replies are short templates in Hindi (Devanagari, with everyday English trade words) and English. Every
number in them comes from an action result. Piper synthesises the audio; the browser plays it and then re-opens the mic.

**Mock OMS.** Each order produces JSON with order and session IDs, retailer and distributor IDs, confirmation status and
timestamp, currency, total, and per line: SKU, pack, selling unit, quantity, unit billing price, line value. See
`docs/evidence/sample_order.json`.

## Module map

| Path | Responsibility |
|---|---|
| `app/importer.py`, `app/db.py` | Workbook validation, import, reset, schema |
| `app/clock.py`, `app/eligibility.py` | Demo clock; when a retailer may be called |
| `app/catalog.py` | SKU resolution without guessing |
| `app/recommend.py` | Ranking, quantity heuristic, the single cross-sell |
| `app/actions.py`, `app/orders.py` | Typed actions; confirm gate, transaction, OMS JSON |
| `app/nlu/` | `ParsedTurn` contract, rule parser, LLM parser |
| `app/lexicon.py` | Script normalisation; the fixed "clear yes" vocabulary |
| `app/dialogue.py`, `app/nlg.py` | Conversation policy; spoken templates |
| `app/voice/` | Replaceable STT/TTS provider |
| `app/server.py`, `app/static/` | API and evaluator view |

## Replacing the voice provider

Implement `transcribe(wav_bytes, session_language) -> {text, language, ...}` and `synthesize(text, language) -> wav`
(see `app/voice/__init__.py`). For production the recommended pairing is a streaming Indic STT with language
identification and code-mix output plus an Indic TTS over SIP telephony (see `05_scale_roadmap.md`).


## Round 2 additions

### Turn safety (who said what, and was it heard)

```
browser                                   server
-------                                   ------
agent utterance n  <----------------------  reply + utterance_id n (+ is_readback)
play audio of n    ---- GET /utterances/n/audio (text taken from the stored transcript; duration noted)
  finished         ---- POST /playback {n, completed} --------> read-back n becomes "delivered"
  retailer spoke   ---- POST /audio?barge_in=1&interrupted_utterance=n&in_reply_to=n   (audio stops in the page)
  audio failed     ---- POST /playback {n, failed} ----------> read-back n can never be confirmed
retailer turn      ---- in_reply_to=n, client_turn_id=uuid ---> stale if n is not the latest utterance;
                                                                duplicate id returns the stored response
```

| Rule | Where | Test |
|---|---|---|
| A read-back is confirmable only when it is the latest basket version **and** its audio finished playing (`readback.delivered`). On the text channel, displaying counts as delivery. | `actions.mark_readback`, `actions.record_playback`, `actions.record_confirmation`, `orders.finalize_order` | `test_generated_readback_is_not_confirmable_until_its_audio_has_played` |
| A playback report can make a read-back confirmable. It never confirms and never saves an order. | `dialogue.playback_event` | `test_playback_endpoint_gates_confirmation_and_never_creates_an_order` |
| "Completed" sooner than the audio could have played is rejected (server knows the clip length it served). | `server._playback_plausible` | same test |
| Interrupted, failed or reconnected: the read-back is void; the order is read again in full. | `record_playback`, `dialogue.resume` | `test_reconnect_during_readback_repeats_it_and_needs_fresh_delivery`, voice scenarios |
| A turn that answers an older utterance is discarded. | `dialogue._handle_turn` (`in_reply_to`) | `test_stale_and_duplicate_turns_over_http` |
| A repeated submission is processed once. | `turn_requests` table | same test |
| One turn at a time per call. | `dialogue.session_lock` (per process) | simultaneous-confirmation test in `test_round2_turn_safety.py` |
| Microphone audio that is the assistant's own sentence is not a retailer turn. | `lexicon.echo_like` | `test_echo_guard_on_measured_recogniser_output` (19 cases), `echo_leak_hi` voice scenario |
| Recogniser output in a script the caller cannot have spoken, or fake "English", is discarded. | `voice/local.py` | `test_recogniser_output_in_a_foreign_script_or_fake_english_is_not_trusted` |

Barge-in is done in the page: the microphone stays open while the assistant's audio plays, with a higher threshold
and only for clips of 2.5 s or more. Speech stops the audio and is sent as a normal turn marked `barge_in`. Two false
alarms in a row (echo or unintelligible) switch barge-in off for the call and tell the user to use headphones or the
**Stop speaking / Correct order** button, which is always available.

### Understanding and wording

```
retailer words -> NLU provider (rule parser | LLM adapter) -> ParsedTurn (typed) -> dialogue -> typed backend actions
                                   |                                                              |
                                   +-- on any failure: rule parser, reason recorded per turn      +-- prices, stock, totals, basket,
                                                                                                      confirmation, order: backend only
```

- `ParsedTurn` carries intents and item mentions with a role per clause (`order`, `price`, `stock`, `remove`, `need`,
  `complaint`), references (`ordinal`, `old_quantity`) and a budget. Only `order` mentions can change the basket.
- The LLM adapter can fill the same structure. Its numbers must occur in the utterance, unknown products are dropped,
  and it has no field for price, stock, discount, distributor, total or confirmation.
- Replies are templates filled from action results. With `LLM_REPLY_MODE=naturalise` a model may reword a reply, and a
  validator keeps the template unless every number and product survives; read-backs and number-critical turns are
  never reworded.
- Every turn stores `requested`, `used` and `fallback_reason`; the page shows a warning chip when the LLM was
  requested but the fallback answered.

### Decision trail

`events(session_id, ts, at_utc, kind, basket_version, summary, detail_json)`. `ts` is the demo clock, `at_utc` the real
time. Events are written by the backend actions (eligibility, verification, recommendation basis, stock check, basket
change, read-back issued / delivered / interrupted / failed, confirmation accepted / rejected, order saved, hand-off,
stale turn, echo, language switch, NLU fallback). They state facts and rule outcomes. They contain no model reasoning.

### New or changed API routes

| Route | Purpose |
|---|---|
| `POST /api/calls/{id}/playback` | Report `completed`, `interrupted` or `failed` for an agent utterance |
| `POST /api/calls/{id}/resume` | Reconnect after a page reload; the open question is asked again |
| `GET /api/calls/{id}/utterances/{n}/audio` | Speech for one stored agent utterance |
| `POST /api/voice/transcribe` | Test-voice panel: recognise one sentence, store nothing |
| `GET /api/calls/{id}` | Now includes `events` and structured hand-off details |
| `GET /api/state` | Now includes `unmet_demand` |
| `GET /api/health` | Now includes `nlu_info` and the language capability list |

### Still single node

The per-call lock and the served-audio table are in process memory. More than one server process needs a shared lock
(for example a database row lock) and a shared store for served audio. SQLite remains the only database.
