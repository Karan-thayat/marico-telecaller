# 05 · Production roadmap: 500,000 outlets called in a day

"5 lakh outlets called in a day" is read as **500,000 unique outlets attempted in one calendar day**. That is not the
same as attempts, connections or orders, so each is counted separately below. Every figure in section 1 is an
assumption or arithmetic on assumptions; none is an observed result. Vendor facts are cited in section 6.

## 1. Capacity model

### Assumptions

| Item | Value | Basis |
|---|---|---|
| Unique outlets to attempt | 500,000 | target |
| Calling hours | 8 hours in four 2-hour windows (10–12, 12–14, 15–17, 17–19) | windows in `Retailer_Preferences` |
| Share of outlets in the busiest window (17–19) | 40% | 39 of 97 callable retailers in the synthetic data |
| Connect rate, first attempt | 45% | assumption; measure in pilot |
| Same-day retry | one retry for unanswered outlets, in a later window | retry rule (max 2 a day) |
| Connect rate, retry | 35% | assumption |
| Channel time, unanswered attempt | 30 s (set-up + ring) | assumption |
| Channel time, connected call | 155 s (150 s talk + 5 s wrap) | assumption: mix of ~3.5 min order calls and ~1 min declines/callbacks |
| Target channel occupancy | 80% | planning choice |
| Peak headroom | +25% | planning choice |

### Volumes

| Quantity | Calculation | Result |
|---|---|---|
| Unique outlets | given | 500,000 |
| Attempts | 500,000 × (1 + 0.55) | **775,000** |
| Connections | 500,000 × (0.45 + 0.55 × 0.35) | **321,250** (64% of outlets reached) |
| Retries | 500,000 × 0.55 | 275,000 |
| Unanswered attempts | 775,000 − 321,250 | 453,750 |
| Channel-hours | (453,750 × 30 s + 321,250 × 155 s) ÷ 3,600 | **17,613** |
| Average concurrency over 8 h | 17,613 ÷ 8 | 2,202 |
| Busiest-window concurrency | 40% × 17,613 ÷ 2 h | 3,523 |
| Channels at 80% occupancy | 3,523 ÷ 0.8 | 4,403 |
| **Channels with 25% headroom** | × 1.25 | **≈ 5,500 concurrent channels** |
| Call starts per second, busiest window | 40% × 775,000 ÷ 7,200 s | 43 CPS average, **≈ 65 CPS** with 1.5× burst |
| Concurrent live conversations (STT/TTS streams) at peak | 79% of busy channel time is talk | ≈ 2,800, provision ≈ 4,300 |
| LLM requests | 321,250 × ~8 turns | ≈ 2.6 million a day, ≈ 143 a second at peak |

Levers if capacity is short: spread load by assigning each outlet a slot inside its window, let retries use the two
quieter midday windows, shorten ring time, and cap attempts per distributor to its stock.

### Provider limits

A standard India telephony account is far below this. Plivo documents a default of 50 concurrent calls and
calls-per-second = concurrency ÷ 25 (2 CPS) for India accounts, raised only on request. By that formula 5,500
channels corresponds to 220 CPS, enough for the 65 CPS needed, but it requires a negotiated enterprise limit, and
prudently two carriers with independent trunks. Speech and LLM providers need matching concurrency commitments
(≈ 4,300 streams, ≈ 150 requests a second) or self-hosted capacity.

### Cost per confirmed order (projection)

| Cost element per connected call | Assumption | ₹ |
|---|---|---|
| Telephony | 2.5 min at ₹0.60/min (Plivo India SIP list price; India is billed in 30 s pulses) | 1.50 |
| Speech-to-text | 150 s at ₹30/hour (Sarvam list price) | 1.25 |
| Text-to-speech | ~600 characters at ₹30 per 10,000 (Sarvam Bulbul v3 list price) | 1.80 |
| LLM | ~8 short turns on a small model | 0.60 (assumption) |
| Platform, storage, monitoring | | 0.50 (assumption) |
| **Total per connected call** | | **≈ 5.65** |

- Daily variable cost: 321,250 × ₹5.65 ≈ **₹18.2 lakh**. Unanswered attempts are assumed unbilled; confirm with the carrier.
- If 35% of connected calls end in a confirmed order (assumption): ≈ 112,000 orders, **≈ ₹16 per confirmed order**.
- Human comparison under stated assumptions (₹1,136 loaded cost a day, 80 connected calls a day, same telephony, same
  35% conversion): ≈ ₹15.70 per connected call, **≈ ₹45 per confirmed order**; and about 4,000 telecallers to reach the same 321,250 connections.
- Sensitivity: cost per order scales with 1 ÷ conversion. At 20% conversion the AI figure is ≈ ₹28. Human escalation
  time is not included and must be added from pilot data.

List prices will be lower at volume; none of these numbers has been observed.

## 2. Consent and compliance

- **Consent ledger**: per outlet, store explicit consent for AI/automated ordering calls, its source and date, preferred
  window and language. No consent, no call.
- **Do-not-call**: one suppression service checked at list build, at dial time and before any callback; opt-outs spoken
  in a call take effect immediately (already implemented) and sync to CRM within minutes.
- **Regulatory classification (needs legal confirmation; I am not a lawyer)**: TRAI's TCCCPR framework separates
  promotional calls (140-series numbers, registration through the operators' DLT platform, explicit consent) from
  service and transactional calls (1600-series, designated so far for government and BFSI entities). Under the 2025
  amendment a communication that mixes promotional content into a service one is treated as promotional. A replenishment
  call that includes a cross-sell may therefore fall in the promotional category. Decide the category, numbering series,
  header/CLI registration and consent artefacts with Marico's legal and the telecom operators before any live dialling.
- **Disclosure**: the agent says it is an AI assistant in its first sentence (implemented). Offer a human at any point.
- **Recording and data**: announce recording, retain audio and transcripts for a fixed period, restrict access, and keep
  Indian personal data in-region.

## 3. Scheduling

- Nightly: build the call list per distributor from cadence, due value and stock; drop DNC and cooling-off outlets.
- Intraday: a pacing dialler assigns each outlet a slot in its window, honours consented callbacks to the minute, applies
  retry limits, and throttles by live channel occupancy and by remaining distributor stock.
- Language routing: Hindi and English first; add a language only after its STT/TTS/NLU pass an acceptance set
  recorded from real retailers. Until then those outlets go to human callers.

## 4. Stock and OMS integration

- Replace the snapshot with a live availability API per distributor (DMS), with a timestamp and a staleness limit.
  Stale or missing stock means "unverified": the agent does not promise it.
- Reserve stock at commit with a short hold, post the order to the distributor OMS/DMS with the idempotency key, and
  handle the OMS reply asynchronously (accepted, partially accepted, rejected). A rejection triggers a human follow-up,
  never a silent change.
- Pull prices, schemes and MOQ from the pricing master; the agent quotes only what the master returns.
- Add pack hierarchy (pieces per case) to the product master so box orders can be converted instead of clarified.

## 5. Monitoring, rollout and human escalation

**Monitoring**

- Live: connect rate, concurrency and CPS versus limits, STT/LLM/TTS latency (p50/p95), turn-level "not understood"
  rate, escalation rate, opt-out rate, order rejections, DNC-block counts.
- Quality: daily human audit of a sample of orders against audio; word error rate on a labelled set per language;
  automatic alerts and a kill switch per distributor, language and campaign.
- Safety invariants as alerts, not hopes: orders without a confirmed read-back = 0; calls to DNC = 0.

**Rollout**

| Stage | Scope | Gate to pass |
|---|---|---|
| 0. Lab (this prototype) | Synthetic data, browser audio | Automated suite and voice smoke test |
| 1. Friendly pilot | ~50 consenting retailers, one distributor, Hindi/English, human listening live | Order accuracy, no DNC breach, retailer feedback |
| 2. A/B pilot | ~2,000 outlets per arm, 4–6 weeks (see `04_business_rules_and_kpis.md`) | Conversion and cost per order versus human arm |
| 3. Regional scale | 25,000–50,000 outlets a day, live DMS/OMS, two carriers | Latency, capacity and escalation SLAs under load |
| 4. Multi-language | Add languages one at a time behind acceptance sets | Per-language accuracy gates |
| 5. National | 500,000 outlets a day | Section 1 capacity proven in a load test at 1.25× |

**Human escalation at scale**

- Warm transfer to a live agent during working hours for complaints and human requests; otherwise a callback task with
  an SLA (for example, complaint within 4 working hours).
- Size the human team from the escalation rate: at 5% of 321,250 connected calls that is about 16,000 tasks a day.
- Every hand-off carries the transcript, the unconfirmed draft and the reason, so the retailer never repeats themselves.

## 6. What must change from prototype to production

| Area | Prototype | Production |
|---|---|---|
| Telephony | Browser audio | SIP trunks, 8 kHz audio, answering-machine detection, DTMF fallback |
| Speech | Whisper turbo on CPU, half-duplex, ~2 s recognition | Streaming STT with language ID and code-mix output, barge-in, sub-second first response |
| Understanding | Rule parser by default | LLM parser with the same typed contract, evaluated on recorded calls, rule parser as fallback |
| Voice | Piper | Natural Indic voices, pronunciation dictionary for brands and pack sizes |
| Data | SQLite, single node | Managed relational database, queue-based dialler, stateless call workers |
| Security | Local demo, no auth | Authentication, role-based access, encryption, audit trail, PII minimisation |
| Evaluation | Scenario tests | Continuous evaluation set from real calls per language and region |

Sources: Plivo India concurrency (https://docs.plivo.com/docs/voice/concepts/india-concurrency.md) and SIP pricing
(https://www.plivo.com/sip-trunking/pricing/in/); Sarvam pricing (https://docs.sarvam.ai/api/getting-started/pricing);
TRAI press releases of 12 Feb 2025 (https://cms.trai.gov.in/sites/default/files/2025-02/PR_No.11of2025.pdf) and
10 Jul 2026 (https://trai.gov.in/sites/default/files/2026-07/PR_No91of2026.pdf), and the amended regulation text
(https://trai.gov.in/sites/default/files/2025-02/Regulation_12022025.pdf).
