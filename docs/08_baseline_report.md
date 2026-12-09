# 08 · Baseline before the improvement round (7 Dec 2026)

Re-verified before any code change. Rollback point: local git commit `064d7ea` ("baseline before improvements").

## What was re-run

| Check | Command | Result |
|---|---|---|
| Workbook untouched | `sha256sum data/source/Marico_Synthetic_Data.xlsx` | `ae0c07a9…e167b7`, identical to the uploaded file |
| Automated suite | `python -m pytest tests -q` | **143 passed** (confirmed, not assumed) |
| Credentials | environment scan | No `ANTHROPIC_API_KEY`, no speech-provider keys |
| Hardware | – | No microphone, no speaker, 2 CPU cores |

## Evidence level of each feature at baseline

| Feature | Implemented | Automated test | Stub-tested only | Browser audio (synthetic speaker) | Human microphone |
|---|---|---|---|---|---|
| Workbook import, validation, reset | yes | yes | – | – | – |
| Eligibility (DNC, window, cadence, callbacks, retries) | yes | yes | – | – | – |
| Order capture, read-back, confirm gate, atomic commit, idempotency | yes | yes | – | yes (hi, en) | **no** |
| Exceptions (callback, complaint, human, opt-out, wrong person, decline) | yes | yes | – | 4 of them | **no** |
| Recommendation and single cross-sell | yes | yes | – | yes | **no** |
| Hindi / Hinglish / English understanding (rule parser) | yes | yes | – | yes | **no** |
| LLM parser (Anthropic) | yes | – | **yes** | – | – (never run live) |
| Local STT/TTS (Whisper turbo, Piper) | yes | – | – | yes | **no** |
| Chrome Web Speech mode | yes | – | – | no (service unreachable here) | **no** |
| Barge-in / interruption | **no** (half-duplex) | – | – | – | – |
| Read-back *delivery* tracking | **no** (text generation only) | – | – | – | – |
| Budget-aware ordering | partial (only "budget 2000" caps suggestions) | 1 unit test | – | – | – |
| Additional language | **no** (permission-or-handoff only) | yes for the handoff | – | – | – |
| Structured handoff summaries, unmet-demand summary, decision trail | **no** (free-text rows, action log only) | – | – | – | – |
| Scale, KPI, pilot | documented only | – | – | – | – |

## Gaps this round targets

1. One intent branch per turn: a correction plus a price question, or a complaint plus an order, loses one half.
2. The confirm gate trusts that a read-back was *generated*; it does not know whether it was *heard*.
3. The retailer cannot interrupt; a delayed or duplicated turn is processed like any other.
4. A parser fallback is silent.
5. Only Hindi and English are spoken.
6. Budget, handoff and unmet-demand information is thin and not inspectable.
