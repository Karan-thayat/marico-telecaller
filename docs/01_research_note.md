# 01 · Research note and audit (Phase 1)

Written before any feature code. Reference date of the data: **2026-11-20**. Audit date: 2026-12-07.

## 1. Brief: what is actually scored

| Rubric category | Weight | What the brief says wins it |
|---|---|---|
| Working prototype and functional completeness | 25% | End-to-end call → structured order. "A visually impressive interface should not compensate for a non-functional agent." |
| Conversation quality and naturalness | 20% | Sales-rep feel, not IVR; preferred language. |
| Business logic and personalisation | 20% | When to call, what/how much to recommend, cross-sell, escalation. |
| Technical architecture and integration | 15% | Voice, STT, TTS, LLM, conversation logic, recommendation, data, OMS. |
| Exception handling and reliability | 10% | Objections, callbacks, complaints, human escalation. |
| Commercial thinking and scalability | 10% | Impact on six KPIs; 5 lakh outlets/day. |

Deliverables A–E: prototype; architecture + scale roadmap; business logic; impact assessment; future roadmap.
Six surprise scenario types (three picked live): Hindi→English switch, out-of-stock product, wrong previous order
complaint, quantity changed midway, 10 boxes vs 10 pieces, refuses order but agrees to callback.
Constraint: real outbound calling must be simulated or consent-based; synthetic contacts only.

## 2. Workbook audit (run programmatically; see `scripts/audit_workbook.py`)

| Sheet | Data rows | Key | Finding |
|---|---|---|---|
| README | 10 | – | Says 100 inventory rows and 20 scenarios. Both are wrong (below). |
| Retailer_Master | 100 | `Retailer_ID` unique | 10 distributors × 10 retailers. 20 retailer **names repeat** (e.g. two "Gupta Stores"), so identity = ID + name + city, never name alone. |
| Product_Master | 20 | `SKU_ID` unique | Integer INR prices; billing price = 80% of MRP on every row; `MOQ_Units` = 1 everywhere; `Selling_Unit` ∈ piece, 1-litre pack, 5-litre pack, sachet. |
| Purchase_History | 1,000 | `Transaction_ID` unique; `(Retailer_ID, SKU_ID)` also unique | Exactly 10 SKUs per retailer. `Order_Date + Days_Since_Last_Order` = **2026-11-20** on all 1,000 rows. |
| Distributor_Inventory | **200** (README: 100) | `(Distributor_ID, SKU_ID)` unique | Complete 10 × 20 grid, all dated 2026-11-20. 141 Available (16–180 units), 43 Low stock (1–15), 16 Out of stock (0). |
| Retailer_Preferences | 100 | `Retailer_ID` unique, same set as master | 4 calling windows; frequency 4–33 days; **DNC = Yes for R001, R025, R082**. |
| Call_Scenarios | **19** (brief/README: 20) | `Scenario_ID` CS01–CS19 | Test fixtures only; never loaded into runtime customer context. |

Confirmed known findings:

- Inventory has 200 rows, not 100. Scenarios: 19, not 20.
- R001 **Sharma Traders is do-not-call**. The brief's sample "Sharma ji" dialogue cannot be a default outbound fixture.
  Its history also has no Parachute 500 ml and only the 5-litre Saffola Gold, so the sample dialogue is illustrative only.
- Saffola Gold exists as **P006 (1 litre)** and **P007 (5 litre)**. The README's "10 litres = 10 units" holds only for P006.
  "10 litres" is therefore ambiguous (10 × 1 L or 2 × 5 L) and must be clarified.
- No box/carton-to-piece conversion exists anywhere. "Boxes" cannot be converted.
- Stock is **distributor** stock. Retailer shelf stock is not in the data and must be asked.
- No nulls, no orphan keys, no language mismatch between master and preferences.

Languages (preferred): Hindi 30, Tamil 15, Gujarati 10, Marathi 10, Telugu 10, Kannada 5, Malayalam 5, Bengali 5, Odia 5,
Assamese 5. There is no English-preferred retailer; English is exercised through the language-switch scenario.

Other data observations that shape logic:

- `Days_Since_Last_Order` is stale the moment the clock moves; the runtime recomputes it from `Order_Date` and the demo clock.
- `Cross_Sell_Opportunity` is a free-text hint (5 values), not purchase history. It may point at a SKU the retailer has
  never bought or that is out of stock at their distributor.
- `Typical_Order_Value_INR` (₹1,212–₹17,615) is used only as a soft sanity band, never as a cap.

## 3. Environment audit

| Item | Finding |
|---|---|
| Repo | Empty workspace; no existing code. New repo created. |
| Runtimes | Python 3.13, Node 22, SQLite (stdlib), Chrome for Testing 158 + Playwright, ffmpeg. 2 vCPU, 7 GB RAM. |
| Microphone / speakers / human | **None.** Headless container. A human cannot speak to it. |
| LLM credentials | **None provided.** `api.anthropic.com` is reachable (401 without a key). The agent's own session credentials are not used for the product. |
| Voice-provider credentials | None. `api.openai.com`, `api.sarvam.ai`, Google endpoints are blocked by the egress proxy. |
| Package/model sources | PyPI, npm and GitHub release downloads work; Hugging Face is blocked. |
| Chrome Web Speech API | Chrome's recogniser is server-based; Google hosts are blocked here, so it **cannot be exercised in this workspace**. |

## 4. Voice options compared

"Documented" = stated in the vendor's official docs. "Verified" = I ran it here.

| | A. Local open models (Whisper-small STT + Piper TTS, server-side) | B. Chrome Web Speech API (browser STT + TTS) | C. Sarvam Saaras STT + Bulbul TTS + LLM | D. Speech-to-speech (OpenAI Realtime / Gemini Live) |
|---|---|---|---|---|
| Credentials / cost | None; free; ~1 GB models | None; free | API key; STT ₹30/hour, TTS ₹30/10K chars (documented) | API key; audio tokens $32/M in, $64/M out for gpt-realtime (documented) |
| Hindi | **Verified** (Devanagari output; moderate accuracy on synthetic voice) | Documented `lang` setting; hi-IN widely used; **not verified here** | Documented | Documented (Gemini Live lists hi-IN) |
| English | **Verified** (accurate) | Not verified here | Documented (en-IN) | Documented |
| Hinglish (code-mixed) | Partly: Whisper returns one script per utterance; my parser accepts both scripts. Verified on a few utterances only. | Not verified; hi-IN usually returns mixed script | Documented `codemix` mode | Documented multilingual; not verified |
| Mid-call language switch | **Verified**: per-utterance auto language ID returned `hi`/`en` correctly on test clips | `lang` is fixed per recognition session; switch needs restart and an external trigger. Not verified | Documented auto-detect with `language_probability` | Documented automatic language choice |
| Other workbook languages | Whisper covers them on paper; **not tested, not claimed** | Not verified | Documented: 22 Indian languages incl. Tamil, Telugu, Kannada, Malayalam, Bengali, Gujarati, Marathi, Odia, Assamese for STT; Bulbul TTS documents 11 languages | Gemini Live documents Tamil, Telugu, Marathi, Bengali (bn-BD) for all models and Gujarati, Kannada, Malayalam, Odia for 3.x; **Assamese not listed** |
| Microphone | Browser `getUserMedia`, 16 kHz PCM upload | Browser, Chrome/Edge only | Browser or 8 kHz telephony (documented) | WebRTC / WebSocket / SIP (documented) |
| Latency (2 vCPU) | **Measured**: STT 0.6–2.0 s per 2–3 s utterance; TTS ~0.7 s per 9 s of speech | Typically sub-second (not measured) | Streaming (documented) | Lowest (documented) |
| Demo reliability | Offline; deterministic; heavy first load | Needs Chrome + internet; easiest for an evaluator | Needs key + network | Needs key + network; least control over gating |
| Typed tool gating | Full (text in the middle) | Full | Full | Function calling documented; harder to audit |

Feasibility spike results (disposable, in `/scratch`, not in the repo):

- `sherpa-onnx 1.12.40` decodes Whisper Hindi tokens incorrectly (multi-byte tokens dropped). `2.0.3` is correct but
  needs `max_tokens_per_second` raised or Hindi text is truncated. `2.0.3` has no bundled phonemiser for Piper voices,
  so TTS uses the `piper-tts` package directly. Both coexist in one environment.
- Whisper-**base** transcribes Hindi in Urdu script and is rejected. Whisper-**small** is the minimum usable size.
- Whisper-small misheard synthetic Hindi brand/number words (e.g. "सफोला गोल्ड" → "अप्फोला गोर्ट"). The parser therefore
  needs fuzzy brand matching and must ask again instead of guessing.

## 5. Decision

- **Voice**: replaceable provider behind one interface. Two shipped: **A (local Whisper + Piper)** because it is the
  only route that can be run and tested in this workspace and needs no credentials, and **B (Chrome Web Speech)** as a
  zero-install option for an evaluator's laptop. C is the recommended production pairing (Indic coverage, 8 kHz
  telephony, rupee pricing); D is rejected for the prototype (no credentials; weaker auditability of the confirm gate).
- **Real two-way browser audio, no telephony.** No real call is ever placed.
- **Language understanding**: one typed `ParsedTurn` contract with two interchangeable parsers. A deterministic
  Hindi/Hinglish/English parser is the default so the prototype runs with no key. An LLM parser (Anthropic Messages
  API, tool-forced JSON) plugs into the same contract. **The LLM path is implemented but unverified live because no
  key was available**; this is called out wherever relevant.
- **Facts and rules live in the backend**: catalogue, stock, price, recommendation, basket, callbacks, escalation and
  order commit are typed, validated actions. Neither parser can create an order.

**Update after voice testing (Milestone D):** Whisper-small proved too error-prone on Hindi, and Whisper **turbo** (same toolchain, 1.3–2.9 s per utterance on 2 cores) replaced it as the default. Measurements are in `docs/VERIFICATION_LOG.md`.

## 6. Sources

- MDN, Web Speech API / SpeechRecognition: https://developer.mozilla.org/docs/Web/API/SpeechRecognition and https://developer.mozilla.org/docs/Web/API/Web_Speech_API/Using_the_Web_Speech_API
- Sarvam Saaras model page and pricing: https://docs.sarvam.ai/api/getting-started/models/saaras.md , https://docs.sarvam.ai/api/getting-started/pricing , https://docs.sarvam.ai/api-reference-docs/building-for-india.md
- OpenAI gpt-realtime model page: https://developers.openai.com/api/docs/models/gpt-realtime
- Gemini Live API limits and languages: https://firebase.google.com/docs/ai-logic/live-api/limits-and-specs
- Azure Speech language support: https://learn.microsoft.com/azure/ai-services/speech-service/language-support
- Plivo India concurrency and pricing: https://docs.plivo.com/docs/voice/concepts/india-concurrency.md , https://www.plivo.com/sip-trunking/pricing/in/
- TRAI TCCCPR amendment press release (12 Feb 2025) and 1600/140-series clarification (10 Jul 2026): https://cms.trai.gov.in/sites/default/files/2025-02/PR_No.11of2025.pdf , https://trai.gov.in/sites/default/files/2026-07/PR_No91of2026.pdf
- Local models: sherpa-onnx release assets (`sherpa-onnx-whisper-small`), Piper voices `hi_IN-priyamvada-medium`, `hi_IN-rohan-medium`, `en_GB-alba-medium`.
