# 09 · Improvement round: targeted research and prioritised plan

Written before feature changes. "Documented" = vendor documentation; "measured" = run in this workspace.

## 1. Research findings

### Natural language understanding and replies

| Finding | Basis |
|---|---|
| Anthropic Messages API tool use: tools carry `name`, `description`, `input_schema`; `tool_choice: {"type":"tool","name":…}` forces one tool; the answer arrives as a `tool_use` content block with `input`. The existing adapter's request shape matches this. | Documented (platform.claude.com "Define tools", "Strict tool use") |
| `strict: true` on a tool constrains inputs to the schema. | Documented. Not enabled by default here because the supported schema subset could not be checked live; local validation is done instead. |
| Some of the newest large models reject forced tool choice with HTTP 400. A small/fast model that supports forced tool use must be configured, and a 400 must degrade to the fallback. | Documented |
| No API key exists in this workspace. | Measured. **Live LLM behaviour stays unverified.** |

Decision: keep the existing adapter and typed contract; harden error handling; record provider and fallback reason per
turn; add the multi-intent structure to the *contract* so both parsers benefit; keep the rule parser as the labelled fallback.
Replies stay template-based and grounded; an optional LLM "naturaliser" may rephrase non-critical sentences behind a
validator and is off by default. Read-backs are never model-written.

### Interruption, echo and turn-taking

| Option | Assessment |
|---|---|
| Keep mic open during playback, browser echo cancellation (`getUserMedia` `echoCancellation`), energy threshold raised while the agent speaks | Documented and widely available; quality depends on the device. Cannot be measured here (no acoustic path). |
| Server-side echo guard: discard an utterance captured during playback whose words are mostly the agent's own sentence | Device-independent; testable here by feeding the agent's audio back into the microphone stream. Chosen as the second layer. |
| Streaming full-duplex speech model | Needs credentials; rejected for this round. |
| Manual "Stop speaking / Correct order" control and a half-duplex switch | Kept as the safe fallback. |

Decision: implement barge-in in the browser with three layers (browser AEC, raised threshold, server echo guard) and make
the order gate independent of it: a read-back is confirmable only after the server has recorded its playback as completed
for the current basket version.

### Speech recognition and an additional language

Measured with Whisper turbo (int8, sherpa-onnx) on synthetic speech:

| Language | Test audio | Result |
|---|---|---|
| Hindi, English | Piper voices | Usable (round 1) |
| Malayalam | Piper `ml_IN` arjun, meera | **Unusable**: garbage text, wrong language ID |
| Gujarati | mimic3 `gu_IN` | **Unusable** on most sentences |
| Bengali | mimic3 `bn` | **Unusable** on most sentences |
| Marathi | Marathi sentences spoken by the Hindi Piper voice (no Marathi voice can be downloaded) | Usable with language forced to `mr`: 11 of 14 sentences essentially correct |
| Tamil, Telugu, Kannada, Odia, Assamese | no local voice to generate test audio | Not testable here |

Documented support: Sarvam Saaras lists Marathi (`mr-IN`) among its recognition languages and Gemini Live lists `mr-IN`
(see `01_research_note.md`). No speech-provider key is available, and those hosts are blocked from this workspace.

Decision: **Marathi** (10 retailers, Devanagari script shared with the existing normaliser). Recognition is Whisper turbo
forced to `mr`; understanding and replies are native Marathi text; the spoken reply uses the Hindi Piper voice reading
Marathi, because no Marathi voice is available locally. This is stated in the capability table; nothing stronger is claimed.

### Cost, latency, privacy, fallback

- Local path: no per-call cost, no audio leaves the machine, ~2 s recognition on 2 cores. Unchanged.
- LLM parser, if enabled: one short request per turn; only the retailer's words, the open question and basket product
  names are sent. No prices, stock, history or identifiers. Timeout 8 s, then rule parser.
- Microphone audio is processed in memory and never written to disk; the test record export contains text only.

## 2. Prioritised plan

| # | Milestone | Acceptance tests (observable) | Depends on | Rollback |
|---|---|---|---|---|
| 1 | **Turn safety**: decision trail; read-back delivery state; stale/duplicate turn rejection; reconnect | Yes before playback-complete creates no order; stale playback event ignored; a delayed yes (older `in_reply_to`) creates no order; duplicate `client_turn_id` processed once; resume re-reads the order | – | New tables/fields only; `git checkout 064d7ea -- app` |
| 2 | **Multi-intent turns** in the typed contract and rule parser | Correction + price question; complaint + order; refusal + callback; several products/packs; "make the first one 12" and a clarification when unclear; "ignore stock" and "apply discount" refused with rules intact | 1 | Parser/dialogue files only |
| 3 | **LLM adapter hardening** | Timeout, 429, 404-model, malformed output each fall back with a recorded reason; evaluator warning; model cannot confirm, price or bypass stock | 2 | Config flag `NLU_PROVIDER=rules` |
| 4 | **Budget, explainable recommendation, handoff summary, unmet demand** | "Keep it under ₹2,000" blocks an over-budget add and offers a fitting quantity; later budget change; strict vs preference clarified; handoff JSON has reason/draft/status; unmet demand deduplicated | 1, 2 | Additive |
| 5 | **Marathi** end to end + switch robustness | Marathi text suite; switches keep basket, pending question, budget, verification; audio loop with the proxy voice | 2 | Remove `mr` from `SUPPORTED_LANGUAGES` |
| 6 | **Barge-in and playback protocol in the browser**; Test-voice panel | Browser audio tests: interruption during read-back, interruption mid-total, echo leak, playback failure, reconnect | 1 | UI checkbox "allow interruption" off = round-1 half-duplex |
| 7 | Regression, evidence, docs | Full suite, all 19 + 6 scenarios, voice smoke | all | – |

Invariants re-tested after every milestone: DNC/opt-out, distributor mapping, billing price, SKU/pack/MOQ/aggregate stock,
read-back invalidation on edits, no order before confirmation of the latest *delivered* read-back, atomic and
duplicate-safe commit, no fabricated success.
