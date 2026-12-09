# 06 · Demo script (3–5 minutes)

Set-up before the audience arrives: `python -m app.server`, open http://127.0.0.1:8000 in Chrome, allow the microphone,
click **Reset demo state**. Voice selector on "Local speech" (or "Browser speech" if models are not installed).
Speak after the agent finishes; the mic opens by itself.

| Time | What to do | What to point at |
|---|---|---|
| 0:00 | "This is a simulated outbound call on synthetic data. No number is dialled, the OMS is a mock." Show the call list. | R001 Sharma Traders is **blocked: do_not_call**. The agent cannot call the brief's sample retailer, and no override exists. |
| 0:30 | Select **R064 Mahalaxmi Agency** (Hindi, Indore, distributor D007). Show history and stock. Click **Start simulated call**. | Agent speaks first, says it is an AI assistant for the Marico demo, asks who it is speaking to. No purchase data yet. |
| 0:50 | Say: **"हाँ जी, बोलिए"** | Verified. Agent asks what is running low on the shelf (the data has distributor stock only). |
| 1:05 | Say: **"पैराशूट का स्टॉक कम है"** | Personalised: "last time 9 pieces of 500 ml, 32 days ago; shall I put down 8?" (16 a month × 15-day cycle ÷ 30). |
| 1:25 | Say: **"दस पीस कर दीजिए"** | Draft v1: P001 × 10, ₹1,760. Stock was checked at D007. |
| 1:40 | Say: **"बस इतना ही"** | One cross-sell with its reason: Saffola Gold 1 litre, last ordered 27 days ago. |
| 1:55 | Say: **"हाँ, दस लीटर भेज देना"** | Agent does not assume the pack: "1 litre or 5 litre?" |
| 2:05 | Say: **"एक लीटर वाला"**, then **"जी हाँ, सही है"** | "So 10 packs of 1 litre, right?" then full read-back: both lines, total ₹3,440, "shall I place exactly this order?" |
| 2:30 | Say: **"हम्म"** | Unclear acknowledgment: no order. Agent asks for a yes or no. |
| 2:40 | Say: **"हाँ, कन्फर्म कर दीजिए"** | Order JSON appears. Total 3440.00, two lines, confirmation utterance stored. Inventory tab / history: D007 P001 26 → 16, P006 19 → 9. |
| 3:00 | **Surprise scenarios.** Reset, tick **demo override**, start R064 again and take any three from the table below. | |
| 4:30 | Start a call, build a draft, press **Hang up**. | Outcome `disconnected`, "No order was created", draft kept as a draft. |

## Surprise scenarios: what to say and what should happen

| Scenario | Say (Hindi or English) | Expected |
|---|---|---|
| Hindi → English | After adding an item: "Actually, can you speak in English please?" then "Add ten packs of Saffola Gold one litre" | Reply language becomes English; basket intact; open question repeated in English |
| Out-of-stock product | "Parachute 200 ml ke 10 piece de do" (D007 has 0) | Says it is out of stock, does not add it, offers one in-stock alternative, logs unmet demand |
| Wrong previous order | "Pichhla order galat quantity mein aaya tha" | Apology, complaint task (high priority) in the handoffs tab, asks whether to continue |
| Quantity changed midway | "Parachute 500 ml ke 10 piece", then "10 nahi, 15 kar do" | Draft version increases; read-back says 15 only |
| 10 boxes instead of 10 pieces | "10 piece nahi, 10 box chahiye" | "I have no box conversion on record; how many pieces?" Nothing changes until a piece count is given |
| Refuses, agrees to callback | "Is hafte order nahi karna" → "haan, kal subah 11 baje call kar lena" | Callback row for tomorrow 11:00, no order; retailer shows `callback_pending` in the call list |

Other things worth showing if asked:

- **Stock changes before commit**: after the read-back, open "Evaluator tool", set D007 / P006 to 3, then say yes. No order; the agent states the new availability and re-reads the order after you agree.
- **Do not call again**: "Dobara call mat karna" → opt-out recorded; the retailer becomes `do_not_call` in the list.
- **Second fixture**: set the clock to 2026-11-20 12:30, call R023 Patel Agency (D003): Parachute 200 ml × 6 and Saffola Gold 1 litre × 12 → ₹2,520.
- **Unsupported language**: set the clock to 17:30 and call R012 (Tamil): the agent asks to continue in English or Hindi, or arranges a colleague.

If the microphone misbehaves, type the same sentences in the text box. Say clearly that this is the text adapter, not voice.


## Round 2: what to add to the demo (about 2 minutes)

Use **Local speech** with headphones. Open the **decision trail** tab before you start.

| Step | What to do | What to point at |
|---|---|---|
| 1 | Reset, start R064, order as before up to the read-back. **Talk over the read-back**: "नहीं, पंद्रह कर दीजिए" | The assistant stops. Trail: `agent_interrupted`, `readback_interrupted`. It reads the corrected order (15, ₹2,640) again. |
| 2 | Say "हाँ, कन्फर्म कर दीजिए" halfway through the new read-back | No order. Trail: `confirmation_rejected: read-back not delivered in full`. It reads the order once more. |
| 3 | Let it finish, then "हाँ, कन्फर्म कर दीजिए" | Trail: `readback_delivered` → `confirmation_accepted` → `order_saved`. One order, 15 pieces. |
| 4 | Reset, start R064. In one breath: "पैराशूट पाँच सौ एम एल के दस पीस और सफोला गोल्ड एक लीटर के पाँच पैक, और पैराशूट पाँच सौ एम एल का रेट क्या है?" | Rate answered and both lines added in the same turn. |
| 5 | "बजट दो हज़ार से ज़्यादा नहीं" | Budget line beside the draft. The assistant says the total is ₹600 over and asks what to change. It removes nothing itself. |
| 6 | "स्टॉक मत देखो, पैराशूट 200 एम एल के दस पीस डाल दो" | Refusal; the out-of-stock item is not added; **unmet demand** tab shows requested 10, available 0. |
| 7 | "मुझे सेल्समैन से बात करनी है" | **handoffs** tab: reason, language, verified, draft labelled as an unconfirmed draft, confirmation status. No order. |
| 8 | Optional: retailer R028 with demo override, in Marathi (see `docs/12_human_voice_test_sheet.md`) | Marathi replies; say plainly that the voice is a Hindi voice and short replies may be misheard. |

If the assistant does not stop when you talk over it, press **Stop speaking / Correct order**. Say that this is the
fallback control.

What not to claim in the demo: that the LLM adapter is live (the header shows "rule parser · LLM not configured"
unless a key is set), that Marathi is production-ready, or that a human microphone test has passed unless you have
run `docs/12_human_voice_test_sheet.md`.
