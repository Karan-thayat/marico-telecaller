# 04 · Business decision rules, impact and KPI plan

All thresholds are in `app/config.py`. Everything here is a rule the prototype actually executes unless marked "proposed".

## 1. When to call a retailer

Checks run in this order; the first failure blocks the call (`app/eligibility.py`).

| # | Rule | Source |
|---|---|---|
| 1 | **Do-not-call always wins**: workbook flag (R001, R025, R082) or an opt-out recorded in a call. Nothing overrides it, including a callback or the demo override. | `Do_Not_Call_Flag`, `opt_outs` |
| 2 | Global hours 09:00–21:00 Asia/Kolkata. | config |
| 3 | A consented, time-specific callback: due now → call (even outside the preferred window); agreed for later → wait. | `callbacks` |
| 4 | Retry limits: at most 2 attempts a day, 2 hours apart, 4 in any 7 days. | `call_attempts` |
| 5 | Cool-down: after an order or an explicit decline, wait one purchase cycle unless a callback was agreed. | `call_sessions` |
| 6 | Preferred calling window in local time. | `Preferred_Calling_Window` |
| 7 | Cadence: at least one SKU with days since last order ≥ `Purchase_Frequency_Days` (recomputed from `Order_Date` and the clock). | history, preferences |

Call list order: callbacks first, then replenishment value at stake (Σ cycle quantity × billing price of due SKUs).

## 2. What to recommend

- Only after the retailer is verified, and only from **their own purchase history**.
- The agent first asks about the retailer's shelf, because the workbook has distributor stock only.
- Rank = stated need (brand/product the retailer mentions, +2) + replenishment timing (days since last order ÷
  purchase frequency, capped at 2) + availability at the mapped distributor (+0.3).
- Out-of-stock and unverified-stock SKUs are never recommended.
- The spoken reason is factual: last quantity and days since the last order.

## 3. How much to recommend

Heuristic, not a forecast (`recommend.suggest_quantity`):

1. Cycle need = average monthly quantity × purchase frequency ÷ 30.
2. Compare with the last order: if they differ by more than half the cycle need, take the midpoint.
3. Shelf stock stated by the retailer: "khatam" → not less than the last order; "stock pada hai" → no suggestion.
4. A stated budget caps the quantity at what the remaining budget buys.
5. Cap at available distributor stock; drop the suggestion if that falls below MOQ.

Example, R064 / Parachute 500 ml: 16 a month × 15 ÷ 30 = 8; last order 9 is close, so 8 is suggested. The retailer
decides; nothing is added without a stated quantity or an explicit yes to the suggested one.

Quantities the agent will not infer: "a few more than last time", "thoda sa", "2 boxes", "10 litres" where two packs
exist. Each gets one clarifying question. "Same as last time" is accepted because the number exists in history; it is
said aloud and read back.

## 4. When to cross-sell

- At most one per call, after the retailer says they are done, never before the core need is handled.
- Candidate from the `Cross_Sell_Opportunity` hint, mapped to SKUs; it must be in stock and not already in the basket.
- If the hinted SKU is in history it is described as a regular purchase with days since last order. If it is **not**
  in history it is offered only as "a suggestion" and never described as something they buy.
- "Parachute 200 ml to 500 ml trade-up" is offered only when the 200 ml pack is in the basket.
- No hint candidate → the most overdue regular purchase from a product family not in the basket (due ratio ≥ 0.8).
- A refusal ends it. The agent goes straight to the read-back.

## 5. When to escalate to a human

| Trigger | Action | Record |
|---|---|---|
| Asks for a representative | Agree immediately, end politely | `handoffs.human_request` (high), draft noted, no order |
| Complaint about a previous order | Apologise, log verbatim, ask whether to continue | `handoffs.complaint` (high) |
| Discount or scheme request | State none can be offered; note the request | `handoffs.pricing_request` (low); billing price unchanged |
| Preferred language not supported | Ask to continue in Hindi/English, else arrange a colleague | `handoffs.language_support` |
| Three turns not understood | Offer a human callback | `handoffs.human_request` on acceptance |
| Stock cannot be verified | Do not add the line | `handoffs.stock_unverified` |
| Tool or persistence failure | Say so; never claim success | `handoffs.system_error` (high) with the confirmed draft |
| Wrong person | Apologise, disclose nothing, end | `handoffs.contact_verification` (low) |

Separate from escalation: opt-outs (`opt_outs`), callbacks (`callbacks`), market and unmet-demand signals
(`demand_signals`: competitor promotion, retailer stocked up, out-of-stock request, stock shortfall).

## 6. Business impact: KPI plan

**Observed in this build:** functional results only (tests and a synthetic-speaker voice run). No commercial KPI has
been observed; there has been no retailer and no pilot. Everything in the "Expected direction" column is a hypothesis.

| KPI | Definition (numerator ÷ denominator) | Expected direction and why | Measured from |
|---|---|---|---|
| Retailer engagement | Verified conversations ÷ connected calls; also connect rate = connected ÷ attempts, and opt-out rate = opt-outs ÷ connected | Up: calls land in the retailer's own window and language; callbacks are honoured to the minute | `call_attempts`, `call_sessions`, `opt_outs` |
| Calling productivity | Connected conversations ÷ channel-hour (AI) versus ÷ paid agent-hour (human); unique outlets reached ÷ day | Up: no idle time between calls; all windows staffed at once | dialler logs |
| Order conversion | Confirmed orders ÷ verified conversations (primary); confirmed orders ÷ unique eligible outlets called (secondary) | Up modestly: every call opens with that retailer's due items and live stock | `orders`, `call_sessions` |
| Average order value | Σ order value at billing price ÷ confirmed orders | Up: quantity suggestion anchored on cycle need; fewer stock-out lines | `orders.total_paise` |
| Assortment penetration | Distinct SKUs per order; share of orders with a line not bought in the previous cycle; cross-sell acceptance = accepted ÷ offered | Up: one relevant, stocked cross-sell per call | `order_lines`, action log |
| Cost per confirmed order | (telephony + STT + TTS + LLM + platform + human escalation time) ÷ confirmed orders | Down versus a human call | billing + `orders` |

Guardrails that must not get worse: order accuracy (audited order lines that match the audio ÷ audited orders), complaint
rate per 100 orders, OMS rejections for stock, escalation rate, calls to DNC numbers (target 0), unconfirmed orders
(target 0, enforced in code).

### Human-versus-AI pilot (proposed)

- **Design:** randomise outlets, not calls, within strata of state × segment × preferred language. Two arms with the
  same call-list logic, windows, catalogue and prices: human telecallers versus the AI agent. Hold out a third group
  that gets no proactive call to measure cannibalisation of self-initiated orders.
- **Scope to start:** Hindi-belt distributors, Hindi and English only, about 2,000 outlets per arm.
- **Duration:** at least two purchase cycles for the median outlet (median `Purchase_Frequency_Days` in the data is 16), so 4–6 weeks.
- **Primary metrics:** confirmed orders per eligible outlet per cycle; cost per confirmed order.
- **Secondary:** AOV, lines per order, cross-sell acceptance, opt-out rate, complaint rate, callback-kept rate.
- **Analysis:** intention-to-treat at outlet level; report observed values with intervals, separately from projections.
- **Stop rules:** any DNC breach, order accuracy below the human arm by more than an agreed margin, opt-out rate above
  an agreed ceiling.

### Projection inputs (assumptions, to be replaced by pilot data)

Connect rate, conversion, call length and price points used in `05_scale_roadmap.md` are stated there as assumptions.
They are not results.


## Round 2 additions

### Budget stated by the retailer

| Situation | Rule |
|---|---|
| "under / within / not more than ₹X", "X से ज़्यादा नहीं", "X च्या आत" | Firm limit |
| "around / about ₹X", "लगभग", "साधारण" | Preference: the assistant notes when the total passes it, and does not block |
| A bare amount with the word budget | Asked once: firm or flexible? Unanswered, it is treated as firm |
| A request would pass a firm limit | Not added. The assistant states the new total, the excess and how many units fit, and asks |
| The limit is lowered below the current total | Nothing is removed. The assistant states the excess and asks what to change; no read-back until it fits or the limit changes |
| Cross-sell under a firm limit | Capped to what fits, or skipped |
| Arithmetic | Backend only, in paise, from billing prices |

### Explaining a recommendation

"Why 8?" is answered from stored facts: average monthly quantity, ordering cycle, last order and its age, distributor
stock, and whether the retailer said the product was low. Shelf stock is never stated as known: the workbook has
distributor stock only, so the wording is "you told me it is running low".

### Hand-off record

Each hand-off stores: reason, summary, conversation and preferred language, whether the retailer was verified, callback
preference, the open question, the draft (labelled "UNCONFIRMED DRAFT - not an order") and the confirmation status.
Assignment is recorded as open; no person or queue exists in the prototype.

### Unmet demand

One row per call and SKU that the mapped distributor could not fully supply: requested quantity (if stated), available
units, outcome (not added, reduced to available, alternative accepted) and time. Kept apart from orders. A value is
shown only when a quantity was stated, as *unsupplied units × billing price*, and is labelled an estimate, not lost
revenue. Repeated mentions in one call update the same row.

### KPIs these additions make measurable (definitions only; no targets claimed)

| KPI | Definition | Source |
|---|---|---|
| Read-back delivery rate | Read-backs delivered ÷ read-backs issued | `readback_issued`, `readback_delivered` events |
| Interruption rate | Calls with `agent_interrupted` ÷ connected calls | events |
| Confirmation rejections | `confirmation_rejected` by reason | events |
| NLU fallback rate | Turns with `fallback_reason` ÷ turns, by reason | transcript metadata |
| Budget-constrained orders | Orders in calls where a budget was set; average utilisation | `budget_set` events, orders |
| Unmet demand | Units and estimated value by SKU and distributor | `unmet_demand` |
| Hand-off reasons | Count by reason and confirmation status | `handoffs.details_json` |
