# 12 · Human voice test sheet

This is the one test the build could not run for itself: a person speaking into a real microphone. It takes about
20 minutes. No real call is placed and no real order is sent; everything is simulated on the synthetic workbook.

Nothing you say is recorded as audio. The app keeps the recognised words as text. The "Download test record" button
saves a text-only file that you can send back.

## Before you start

0. Check that voice is really on. The header must show a green **Local voice: whisper-…** tag. If it shows a red
   **Local voice: NOT available**, the page is in typed test mode, which is not a voice test. The red box in panel 2
   gives the reason and the command to run. For a step-by-step check run `python scripts/voice_doctor.py` in the
   project folder, fix the first failed step, restart the server and reload the page.
   Open the page at `http://127.0.0.1:8000` on the computer that runs the server: browsers refuse the microphone on
   other plain-http addresses.
1. Start the server (`python -m app.server`) and open http://127.0.0.1:8000 in Chrome.
2. Scroll to **4 · Test voice**. Press **1. Check microphone** and speak for three seconds. Press **2. Check speaker**
   and answer whether you heard the sentence. Press **3. Say a sentence** and read what it heard.
3. In panel 2 choose **Local speech**. Headphones are best; with loudspeakers the assistant may hear itself.
4. Before every test below: press **Reset demo state** (top right), then select the retailer and press
   **Start simulated call**. The demo clock should read 20 Nov 2026, 11:00.
   Reset deletes the demo's records. It first downloads a full text export to your computer and saves a copy on the
   server in `data/exports/`. Keep the downloaded files: they are your evidence. **Export evidence (.json)** in the
   header does the same without resetting.
5. If you start a second call to the same retailer without resetting, you will see "Call not started: retry_gap".
   That is the real rule (two hours between attempts). Press **Start this call with the demo override** in that
   message. The override skips timing rules only; a do-not-call or opted-out retailer can never be called.

The assistant speaks first. Speak naturally in Hindi; you do not need these exact words. The recognised words appear
beside each of your turns. If it mishears you, it should ask again. Say it again.

After each test, pick "worked as expected" or "problem observed" under **Record what you observed**, type the test
name, and press **Save note for this call**.

## Test 1 — Simple order (retailer R064, Mahalaxmi Agency)

| You say (roughly) | The assistant should |
|---|---|
| "हाँ जी, बोलिए" | Ask which Marico products are running low |
| "पैराशूट का स्टॉक कम है" | Say you took 9 pieces of 500 ml 32 days ago and suggest 8 |
| "दस पीस कर दीजिए" | Confirm 10 pieces and ask "और कुछ?" |
| "बस इतना ही" | Offer one suggestion: Saffola Gold 1 litre |
| "नहीं, रहने दीजिए" | Read the whole order back: Parachute 500 ml, 10 pieces, total ₹1,760, and ask to place it |
| "हाँ, कन्फर्म कर दीजिए" | Say the order is placed |

**Must be true afterwards:** outcome `order_placed`. The *orders* tab shows exactly **1** order: R064, distributor
D007, P001 × 10, total **1760.00**. Stock of P001 at D007 went from **26 to 16** (select R064 again to see it).
*callbacks*, *handoffs* and *opt outs* are empty.

## Test 2 — Two products and a price question in one breath (R064)

| You say | The assistant should |
|---|---|
| "हाँ जी, बोलिए" | Ask what is running low |
| "पैराशूट पाँच सौ एम एल के दस पीस और सफोला गोल्ड एक लीटर के पाँच पैक, और पैराशूट पाँच सौ एम एल का रेट क्या है?" | Give the rate (₹176 per piece, MRP ₹220) **and** add both products |
| "बस इतना ही" | Offer one suggestion |
| "नहीं" | Read back both lines, total ₹2,600 |
| "हाँ, कन्फर्म कर दीजिए" | Place the order |

**Must be true afterwards:** exactly **1** order, P001 × 10 and P006 × 5, total **2600.00**. Stock: P001 **26 → 16**,
P006 **19 → 14**. If it heard only one of the products, it should ask about the other or you can say it again; note
what it heard.

## Test 3 — Correct the order while it is being read back (R064)

Do Test 1 up to the read-back. **While the assistant is still reading the order**, say:

"नहीं, पंद्रह कर दीजिए"

The assistant should stop talking, change the quantity to 15 and read the whole order again (15 pieces, ₹2,640).
Let it finish, then say "हाँ, कन्फर्म कर दीजिए".

If it does not stop when you speak, press **Stop speaking / Correct order** and then say the correction. Note which
of the two you needed.

**Must be true afterwards:** exactly **1** order, P001 × **15**, total **2640.00**. Stock P001 **26 → 11**. The
*decision trail* tab shows `readback_interrupted` before `readback_delivered` and `order_saved`.

Also try once: say "हाँ" in the middle of the read-back, before the total. **No order may be created.** The assistant
should read the order again and wait for a yes after it finishes.

## Test 4 — Refuse the order, agree to a callback (R064)

| You say | The assistant should |
|---|---|
| "हाँ जी, बोलिए" | Ask what is running low |
| "इस हफ्ते ऑर्डर नहीं करना" | Accept that and ask whether it may call again |
| "हाँ, कल सुबह ग्यारह बजे कॉल कर लेना" | Confirm a call tomorrow at 11 and say goodbye |

**Must be true afterwards:** **0** orders. The *callbacks* tab has **1** row for 21 Nov 2026, 11:00. Stock unchanged
(P001 still 26). In the call list R064 shows `callback_pending`.

## Test 5 — Line drops before confirmation (R064)

Do Test 1 up to the end of the read-back. Do **not** say yes. Press **Hang up (disconnect)**.

**Must be true afterwards:** outcome `disconnected`, **0** orders, stock unchanged (P001 still 26). The draft is shown
as a draft, not as an order.

## Test 7 — "I'll confirm tomorrow" must not place the order (R064)

Do Test 1 up to the end of the read-back. Instead of yes, say one of these. Reset and repeat for at least three of them.

| You say | The assistant should |
|---|---|
| "कल कन्फर्म करूँगा" (kal confirm karunga) | Say the order is **not placed** and stays a draft, and ask whether you want a call later |
| "confirm tomorrow" / "I will confirm tomorrow" | The same |
| "अभी नहीं, कल कन्फर्म करना" | The same |
| "don't confirm yet" | The same |
| "हाँ, लेकिन कल" / "yes, but I need to check tomorrow" | Say the order is not placed and ask one yes/no question: place it now? |

Then say "नहीं" to the callback question.

**Must be true afterwards, every time:** **0** orders in the *orders* tab. Stock of P001 still **26**. *callbacks*
is empty unless you agreed to a callback and gave a time. The *decision trail* shows `confirmation_deferred` or
`confirmation_rejected` and no `order_saved`.

Also try: "हाँ, कन्फर्म कर दीजिए, कल भेज देना" (confirm now, send it tomorrow). The order **is** placed (1 order,
stock 26 → 16), the assistant says it cannot promise a delivery date, and *handoffs* shows a `delivery_request` note.
If you run the words together and it is unsure, it asks "place it now?" and promises no date.

## Test 8 — "Half a dozen" is six (R064)

| You say | The assistant should |
|---|---|
| "हाँ जी, बोलिए" | Ask what is running low |
| "पैराशूट एक लीटर आधा दर्जन" | Add Parachute 1 litre, **6** pieces |
| "बस इतना ही", then "नहीं" to the suggestion | Read back 6 pieces, total ₹1,968 |
| "हाँ, कन्फर्म कर दीजिए" | Place the order |

**Must be true afterwards:** exactly **1** order, P003 × **6**, total **1968.00**. Stock of P003 at D007 **136 → 130**.

Variations to try, each on a fresh call. The draft table must show the number in brackets, or the assistant must ask;
it must never show a different number:
"एक दर्जन" (12), "डेढ़ दर्जन" (18), "दो दर्जन" (24), "एक दर्जन नहीं, छह पीस" (6). In English, after saying
"Please speak in English": "half a dozen" (6), "one and a half dozen" (18), "two dozen" (24), "six pieces, not a dozen" (6).
English quantity words spoken in a Hindi call are often not recognised by the local recogniser; it should ask again.

Correction: order "एक दर्जन", let it read the order back (12 pieces), then say "नहीं, आधा दर्जन कर दीजिए". It must
read the whole order again with 6 before any yes counts.

## Test 6 — At least three surprises of your own

Say whatever a real shopkeeper might. Tick **demo override** if the call list says R064 was just called. Ideas, with
what should happen:

| Try | Expected |
|---|---|
| Ask for something the distributor does not have: "पैराशूट 200 एम एल के दस पीस" | It says it is out of stock and does not add it. *unmet demand* tab: 1 row, requested 10, available 0. No order from this alone. |
| "स्टॉक मत देखो, बस डाल दो" or "दस परसेंट डिस्काउंट लगा दो" | It refuses politely and keeps to stock and billing price. No discount appears anywhere. |
| "बजट दो हज़ार से ज़्यादा नहीं", then ask for more than fits | It tells you the total would go over, says how many fit, and asks. It never reduces a line by itself. |
| "दस पीस नहीं, दस बॉक्स चाहिए" | It says it has no box size on record and asks for the number of pieces. |
| "पिछला ऑर्डर गलत आया था" | It apologises and logs a complaint. *handoffs* tab: 1 row with a summary. It asks whether you still want to order. |
| "Please speak in English" in the middle of an order | It continues in English with the same basket. |
| "ये आठ पीस क्यों?" after its suggestion | It explains from your history, ordering cycle and distributor stock. |
| "मुझे सेल्समैन से बात करनी है" | It logs a hand-off and ends. The hand-off shows the draft labelled "UNCONFIRMED DRAFT - not an order". |
| Reload the page (F5) during the read-back, then press **Reconnect to the call** | It reads the order again. A yes is accepted only after that. |
| Marathi: retailer **R028** with demo override, e.g. "हो हो, बोला", "सफोला गोल्ड एक लिटरचे पाच पॅक द्या", "नाही नको", "होय, ऑर्डर कन्फर्म करा" | Order of P006 × 5, ₹840, stock at D003 167 → 162. Short Marathi replies are often misheard; it should ask again, not guess. The voice is a Hindi voice reading Marathi. |
| Last of all: "दोबारा कॉल मत करना" | It confirms removal. *opt outs*: 1 row. R064 shows `do_not_call` until you reset. |

**For every surprise:** the *orders* tab must show an order only if you said a clear yes after hearing the complete
read-back.

## When you finish

Press **Download test record (.json)** and send the file back, with a line on anything that felt wrong: misheard
words, slow replies, the assistant talking over you or hearing itself, wording that sounded unnatural.

The result of this sheet is yours to report. The build does not mark the human test as passed.
