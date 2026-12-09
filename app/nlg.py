"""Spoken replies in Hindi (colloquial, with common English trade words), English and Marathi.

The Marathi wording was written for this prototype and has not been reviewed by a native speaker (see the capability table).

Every number, product name, price and stock figure is passed in from a backend action; templates add no facts.
Turns are kept short and end with at most one question.
"""
from __future__ import annotations

from datetime import datetime

from .catalog import Product

HI_NAMES = {
    "Parachute Coconut Oil": "पैराशूट कोकोनट ऑयल", "Parachute Advansed Jasmine": "पैराशूट एडवांस्ड जैस्मिन",
    "Parachute Advansed Aloe Vera": "पैराशूट एडवांस्ड एलोवेरा", "Parachute Hair Cream": "पैराशूट हेयर क्रीम", "Saffola Gold": "सफोला गोल्ड",
    "Saffola Active": "सफोला एक्टिव", "Saffola Oats": "सफोला ओट्स", "Saffola Masala Oats": "सफोला मसाला ओट्स", "Livon Serum": "लिवॉन सीरम",
    "Set Wet Hair Gel": "सेट वेट हेयर जेल", "Set Wet Deodorant": "सेट वेट डिओडरेंट", "Nihar Naturals Coconut Oil": "निहार नेचुरल्स कोकोनट ऑयल",
    "Saffola Honey": "सफोला हनी", "Saffola Peanut Butter": "सफोला पीनट बटर",
}
HI_PACK_UNITS = {"ml": "एम एल", "litre": "लीटर", "g": "ग्राम", "kg": "किलो"}

T = {
    "open_verify": {"hi": "नमस्ते! मैं Marico डेमो की AI कॉलिंग असिस्टेंट बोल रही हूँ। क्या मेरी बात {name}, {city} से हो रही है?",
                    "en": "Hello! This is the AI calling assistant for the Marico demo. Am I speaking with {name}, {city}?"},
    "lang_permission": {"en": "Hello, this is the AI calling assistant for the Marico demo. Today I can speak Hindi, English or Marathi. May I continue in English, or would you prefer Hindi or Marathi? "
                              "If you would rather speak in {language}, I can arrange a call from a colleague.",
                        "hi": "नमस्ते, मैं Marico डेमो की AI कॉलिंग असिस्टेंट हूँ। आज मैं हिंदी, अंग्रेज़ी या मराठी में बात कर सकती हूँ। क्या हिंदी में बात करें, या {language} बोलने वाले साथी से कॉल करवा दूँ?"},
    "lang_handoff": {"en": "No problem. I have asked a colleague who speaks {language} to call you. Thank you, goodbye.",
                     "hi": "कोई बात नहीं। {language} बोलने वाले साथी आपको कॉल करेंगे। धन्यवाद, नमस्ते।"},
    "verify_named": {"hi": "क्या मेरी बात {name}, {city} से हो रही है?", "en": "Am I speaking with {name}, {city}?"},
    "verify_retry": {"hi": "माफ़ कीजिए, क्या मैं {name} से बात कर रही हूँ?", "en": "Sorry, am I speaking with {name}?"},
    "verify_fail": {"hi": "माफ़ कीजिए, मैं पुष्टि नहीं कर पा रही हूँ। मैं बाद में संपर्क करूँगी। नमस्ते।",
                    "en": "Sorry, I could not confirm who I am speaking with. I will try again later. Goodbye."},
    "wrong_person": {"hi": "माफ़ कीजिए, लगता है गलत नंबर लग गया। आपका समय लेने के लिए क्षमा चाहती हूँ। नमस्ते।",
                     "en": "I'm sorry, I seem to have reached the wrong number. Apologies for the disturbance. Goodbye."},
    "ask_time": {"hi": "धन्यवाद। क्या अभी दो मिनट बात कर सकते हैं?", "en": "Thank you. Is now a good time for two minutes?"},
    "discovery": {"hi": "आपकी दुकान में अभी Marico का कौन सा माल कम चल रहा है?", "en": "Which Marico products are running low in your shop right now?"},
    "recommend": {"hi": "पिछली बार आपने {product} के {last} लिए थे, {days} दिन पहले। इस बार {qty} भेज दूँ, या आप मात्रा बताइए?",
                  "en": "Last time you took {last} of {product}, {days} days ago. Shall I put down {qty} this time, or tell me the quantity?"},
    "recommend_stock_cap": {"hi": "डिस्ट्रीब्यूटर के पास अभी इतने ही उपलब्ध हैं।", "en": "That is all the distributor has available right now."},
    "ask_which_product": {"hi": "ज़रूर, कौन सा प्रोडक्ट चाहिए?", "en": "Sure, which product would you like?"},
    "ask_qty": {"hi": "{product} के कितने {unit} चाहिए?", "en": "How many {unit} of {product} would you like?"},
    "ask_qty_last": {"hi": "{product} के कितने {unit} चाहिए? पिछली बार {last} लिए थे।", "en": "How many {unit} of {product} would you like? Last time you took {last}."},
    "ask_pack": {"hi": "{family} में कौन सा पैक चाहिए — {options}?", "en": "Which pack of {family} would you like — {options}?"},
    "ask_product": {"hi": "कौन सा प्रोडक्ट — {options}?", "en": "Which product do you mean — {options}?"},
    "box_clarify": {"hi": "एक बॉक्स में कितने {unit} आते हैं, यह जानकारी मेरे पास नहीं है। {product} के कुल कितने {unit} चाहिए?",
                    "en": "I don't have a box-to-{unit_singular} conversion on record. How many individual {unit} of {product} would you like?"},
    "more_than_last": {"hi": "पिछली बार आपने {product} के {last} लिए थे। इस बार ठीक-ठीक कितने भेजूँ?",
                       "en": "Last time you took {last} of {product}. Exactly how many should I put down this time?"},
    "volume_pack": {"hi": "{family} का {options} — कौन सा पैक चाहिए?", "en": "For {family}, would you like the {options} pack?"},
    "confirm_count": {"hi": "तो {product} के {qty} — सही है?", "en": "So that is {qty} of {product} — is that right?"},
    "added": {"hi": "ठीक है, {product} — {qty}।", "en": "Done — {qty} of {product}."},
    "updated": {"hi": "ठीक है, {product} अब {qty} कर दिया।", "en": "Updated — {product} is now {qty}."},
    "removed": {"hi": "{product} हटा दिया।", "en": "Removed {product}."},
    "skip_item": {"hi": "ठीक है, इसे नहीं जोड़ रही।", "en": "Okay, I won't add that."},
    "anything_else": {"hi": "और कुछ?", "en": "Anything else?"},
    "tell_more": {"hi": "बताइए, और क्या चाहिए?", "en": "Sure, what else would you like?"},
    "oos": {"hi": "{product} अभी डिस्ट्रीब्यूटर के पास स्टॉक में नहीं है, इसलिए इसे ऑर्डर में नहीं जोड़ रही।",
            "en": "{product} is out of stock at your distributor right now, so I am not adding it."},
    "oos_alt": {"hi": "{alt} स्टॉक में है — क्या वह चाहिए?", "en": "{alt} is in stock — would you like that instead?"},
    "stock_limit": {"hi": "{product} के अभी {available} ही उपलब्ध हैं, आपने {requested} कहे। क्या {available} कर दूँ, या कोई और मात्रा बताइए?",
                    "en": "Only {available} of {product} are available right now; you asked for {requested}. Shall I put down {available}, or would you like a different quantity?"},
    "stock_changed": {"hi": "माफ़ कीजिए, अभी-अभी स्टॉक बदल गया है, इसलिए ऑर्डर प्लेस नहीं किया।", "en": "Sorry, the stock has just changed, so I have not placed the order."},
    "stock_unverified": {"hi": "{product} का स्टॉक मैं अभी कन्फर्म नहीं कर पा रही, इसलिए इसे ऑर्डर में नहीं जोड़ रही। सेल्स टीम इस पर आपसे संपर्क करेगी।",
                         "en": "I can't verify stock for {product} right now, so I am not adding it. The sales team will follow up with you on it."},
    "moq": {"hi": "{product} की न्यूनतम मात्रा {moq} है। कितने चाहिए?", "en": "The minimum order for {product} is {moq}. How many would you like?"},
    "price": {"hi": "{product} का बिलिंग रेट {price} रुपये प्रति {unit} है, MRP {mrp} रुपये।", "en": "The billing rate for {product} is {price} rupees per {unit}; MRP is {mrp} rupees."},
    "stock_yes": {"hi": "हाँ, {product} के {n} उपलब्ध हैं।", "en": "Yes, {n} of {product} are available."},
    "stock_no": {"hi": "{product} अभी स्टॉक में नहीं है।", "en": "{product} is out of stock right now."},
    "catalogue": {"hi": "{family} में ये पैक हैं: {options}।", "en": "{family} comes in: {options}."},
    "cross_history": {"hi": "एक सुझाव: {product} आप नियमित लेते हैं और पिछला ऑर्डर {days} दिन पहले था। क्या {qty} जोड़ दूँ?",
                      "en": "One suggestion: you regularly take {product}, and your last order was {days} days ago. Shall I add {qty}?"},
    "cross_trade_up": {"hi": "एक सुझाव: आप छोटा पैक ले रहे हैं; {product} वाला बड़ा पैक भी स्टॉक में है। क्या {qty} जोड़ दूँ?",
                       "en": "One suggestion: you are taking the smaller pack; the larger {product} is also in stock. Shall I add {qty}?"},
    "cross_hint": {"hi": "एक सुझाव: {product} भी स्टॉक में है। क्या {qty} से शुरू करना चाहेंगे?",
                   "en": "One suggestion: {product} is also in stock. Would you like to start with {qty}?"},
    "no_problem": {"hi": "कोई बात नहीं।", "en": "No problem."},
    "readback": {"hi": "आपका ऑर्डर दोहरा देती हूँ: {lines}। कुल {total} रुपये। क्या मैं यही ऑर्डर प्लेस कर दूँ?",
                 "en": "Let me read back your order: {lines}. The total is {total} rupees. Shall I place exactly this order?"},
    "confirm_reask": {"hi": "कृपया हाँ या ना में बताइए — क्या मैं यह ऑर्डर प्लेस कर दूँ?", "en": "Please say yes or no — shall I place this order?"},
    "not_placed": {"hi": "ठीक है, ऑर्डर प्लेस नहीं किया। क्या बदलना है?", "en": "Okay, I have not placed it. What would you like to change?"},
    "order_done": {"hi": "धन्यवाद! आपका ऑर्डर दर्ज हो गया है, कुल {total} रुपये। नमस्ते!", "en": "Thank you! Your order has been placed, total {total} rupees. Goodbye!"},
    "order_failed": {"hi": "माफ़ कीजिए, सिस्टम की दिक्कत के कारण ऑर्डर अभी दर्ज नहीं हो पाया। मैंने सेल्स टीम को बता दिया है, वे आपसे संपर्क करेंगे।",
                     "en": "I'm sorry, a system problem means your order has not been placed. I have informed the sales team and they will contact you."},
    "price_changed": {"hi": "एक प्रोडक्ट का रेट अभी बदला है, इसलिए दोबारा बता रही हूँ।", "en": "A price has just changed, so let me read the order again."},
    "empty_basket": {"hi": "अभी ऑर्डर में कुछ नहीं है। क्या कुछ मँगवाना है?", "en": "There is nothing in the order yet. Would you like to order anything?"},
    "decline_offer_callback": {"hi": "ठीक है, कोई बात नहीं। क्या मैं कुछ दिन बाद दोबारा कॉल कर लूँ?", "en": "No problem at all. Would it be okay if I called again in a few days?"},
    "decline_close": {"hi": "ठीक है। आपका समय देने के लिए धन्यवाद। नमस्ते!", "en": "Understood. Thank you for your time. Goodbye!"},
    "callback_ask_time": {"hi": "ज़रूर। किस दिन और कितने बजे कॉल करूँ?", "en": "Sure. What day and time should I call?"},
    "callback_propose": {"hi": "ठीक है, {when} कॉल करूँ?", "en": "Okay — shall I call {when}?"},
    "callback_set": {"hi": "ठीक है, मैं {when} कॉल करूँगी। धन्यवाद, नमस्ते!", "en": "Sure, I will call you {when}. Thank you, goodbye!"},
    "callback_hours": {"hi": "मैं सुबह 9 से रात 9 बजे के बीच ही कॉल कर सकती हूँ। इस बीच कौन सा समय ठीक रहेगा?",
                       "en": "I can only call between 9 in the morning and 9 at night. What time in that range suits you?"},
    "callback_none": {"hi": "ठीक है, मैं अभी कोई कॉलबैक तय नहीं कर रही। धन्यवाद, नमस्ते!", "en": "Okay, I won't schedule a callback for now. Thank you, goodbye!"},
    "complaint_ack": {"hi": "आपको हुई परेशानी के लिए माफ़ी चाहती हूँ। मैंने आपकी शिकायत दर्ज कर ली है और सेल्स टीम आपसे संपर्क करेगी।",
                      "en": "I'm sorry for the trouble. I have logged your complaint and the sales team will contact you about it."},
    "complaint_new_order": {"hi": "क्या आप आज नया ऑर्डर भी देना चाहेंगे?", "en": "Would you still like to place a new order today?"},
    "complaint_close": {"hi": "ठीक है। आपकी शिकायत पर टीम जल्द संपर्क करेगी। धन्यवाद, नमस्ते।", "en": "Understood. The team will contact you about your complaint. Thank you, goodbye."},
    "human": {"hi": "ज़रूर। मैंने आपकी रिक्वेस्ट दर्ज कर ली है, हमारे सेल्स प्रतिनिधि आपको कॉल करेंगे। धन्यवाद, नमस्ते!",
              "en": "Of course. I have logged your request and a sales representative will call you. Thank you, goodbye!"},
    "human_draft": {"hi": "अब तक का ड्राफ्ट मैंने उनके लिए नोट कर दिया है; ऑर्डर प्लेस नहीं हुआ है।", "en": "I have noted your draft for them; no order has been placed."},
    "discount": {"hi": "मैं कोई अतिरिक्त डिस्काउंट या स्कीम नहीं दे सकती। आपकी रिक्वेस्ट मैंने सेल्स टीम के लिए नोट कर ली है।",
                 "en": "I'm not able to offer any additional discount or scheme. I have noted your request for the sales team."},
    "competitor_ack": {"hi": "यह बताने के लिए धन्यवाद, मैंने नोट कर लिया है।", "en": "Thanks for telling me — I have noted that."},
    "opt_out": {"hi": "ठीक है, मैं आपका नंबर कॉल लिस्ट से हटा रही हूँ। अब आपको यह कॉल नहीं आएगा। असुविधा के लिए क्षमा करें। नमस्ते।",
                "en": "Understood. I am removing your number from our calling list and you will not be called again. Sorry for the inconvenience. Goodbye."},
    "unclear": {"hi": "माफ़ कीजिए, मैं ठीक से समझ नहीं पाई। कृपया दोबारा बताइए।", "en": "Sorry, I didn't catch that. Could you say it again?"},
    "unclear_audio": {"hi": "माफ़ कीजिए, आवाज़ साफ़ नहीं आई। कृपया दोबारा बताइए।", "en": "Sorry, the line was not clear. Could you repeat that?"},
    "escalate_offer": {"hi": "माफ़ कीजिए, मैं समझ नहीं पा रही हूँ। क्या मैं सेल्स प्रतिनिधि से आपको कॉल करवा दूँ?",
                       "en": "Sorry, I am having trouble understanding. Shall I ask a sales representative to call you?"},
    "switch": {"hi": "जी, हिंदी में बात करते हैं।", "en": "Sure, I'll continue in English."},
    "unknown_product": {"hi": "यह प्रोडक्ट मेरी Marico लिस्ट में नहीं मिला। कृपया प्रोडक्ट का नाम दोबारा बताइए।",
                        "en": "I couldn't find that in my Marico list. Could you tell me the product name again?"},
    "budget_noted": {"hi": "ठीक है, {amount} रुपये के बजट का ध्यान रखूँगी।", "en": "Okay, I will keep to a budget of {amount} rupees."},
    "system_error": {"hi": "माफ़ कीजिए, सिस्टम में दिक्कत आ रही है और मैं यह जानकारी कन्फर्म नहीं कर पा रही। मैंने सेल्स टीम को बता दिया है।",
                     "en": "I'm sorry, I am having a system problem and cannot confirm that. I have informed the sales team."},
    "no_recommendation": {"hi": "आप बताइए, कौन सा प्रोडक्ट और कितनी मात्रा चाहिए?", "en": "Please tell me which product and how many you would like."},
    "goodbye": {"hi": "धन्यवाद, नमस्ते!", "en": "Thank you, goodbye!"},
    "budget_set_strict": {"hi": "ठीक है, ऑर्डर {amount} रुपये के अंदर रखूँगी।", "en": "Okay, I will keep the order within {amount} rupees."},
    "budget_set_soft": {"hi": "ठीक है, लगभग {amount} रुपये का ध्यान रखूँगी।", "en": "Okay, I will aim for about {amount} rupees."},
    "budget_kind_q": {"hi": "क्या {amount} रुपये पक्की सीमा है, या थोड़ा ऊपर चल जाएगा?", "en": "Is {amount} rupees a firm limit, or is a little over acceptable?"},
    "budget_over_offer": {"hi": "{product} के {requested} जोड़ने पर कुल {total} रुपये हो जाएगा, जो आपके {budget} रुपये के बजट से {over} रुपये ज़्यादा है। बजट में {fit} आ सकते हैं — {fit} कर दूँ, या बजट बदलना है?",
                          "en": "Adding {requested} of {product} would bring the total to {total} rupees, {over} over your {budget} rupee budget. {fit} would fit — shall I put down {fit}, or would you like to change the budget?"},
    "budget_over_nofit": {"hi": "{product} के {requested} जोड़ने पर कुल {total} रुपये हो जाएगा, जो आपके {budget} रुपये के बजट से {over} रुपये ज़्यादा है। यह बजट में नहीं आ रहा — बजट बदलना है, या इसे छोड़ दूँ?",
                          "en": "Adding {requested} of {product} would bring the total to {total} rupees, {over} over your {budget} rupee budget. It does not fit — would you like to change the budget, or shall I leave it out?"},
    "budget_soft_note": {"hi": "कुल {total} रुपये हो गया, जो आपके {budget} के अंदाज़ से {over} रुपये ऊपर है।", "en": "The total is now {total} rupees, {over} above the {budget} you had in mind."},
    "budget_remaining": {"hi": "बजट में {remaining} रुपये बचे हैं।", "en": "{remaining} rupees are left in your budget."},
    "budget_now_over": {"hi": "अभी कुल {total} रुपये है, जो {budget} रुपये के बजट से {over} रुपये ज़्यादा है। मैं अपने आप कुछ कम नहीं करूँगी — क्या बदलना है, बताइए।",
                        "en": "The total is {total} rupees, {over} over your {budget} rupee budget. I will not reduce anything on my own — tell me what you would like to change."},
    "budget_cleared": {"hi": "ठीक है, बजट की सीमा हटा दी।", "en": "Okay, I have removed the budget limit."},
    "override_refused": {"hi": "मैं स्टॉक की जाँच, रेट या कन्फर्मेशन के नियम नहीं बदल सकती। जो स्टॉक में है, वही बिलिंग रेट पर जोड़ सकती हूँ।",
                         "en": "I can't skip the stock check, change rates or place an order without your confirmation. I can add what is in stock at the billing rate."},
    "why_qty": {"hi": "{product}: आप महीने में औसतन {avg} लेते हैं और लगभग हर {freq} दिन में ऑर्डर करते हैं, इसलिए {cycle} का अंदाज़ा। पिछली बार {last} लिए थे, {days} दिन पहले। डिस्ट्रीब्यूटर के पास अभी {stock} उपलब्ध हैं।",
                "en": "{product}: you average {avg} a month and order about every {freq} days, which suggests {cycle}. Last time you took {last}, {days} days ago. The distributor has {stock} available now."},
    "why_need": {"hi": "आपने बताया कि यह कम चल रहा है।", "en": "You told me it is running low."},
    "why_capped": {"hi": "सुझाव उपलब्ध स्टॉक तक सीमित है।", "en": "The suggestion is limited to available stock."},
    "why_hint": {"hi": "{product} आपकी पिछली खरीद में नहीं है; यह सिर्फ़ एक सुझाव है क्योंकि यह स्टॉक में है।", "en": "{product} is not in your purchase history; it is only a suggestion because it is in stock."},
    "why_none": {"hi": "अभी मैंने कोई सुझाव नहीं दिया है।", "en": "I have not made a suggestion yet."},
    "confirm_deferred": {"hi": "ठीक है, ऑर्डर अभी प्लेस नहीं किया है — यह सिर्फ़ ड्राफ्ट है।", "en": "Understood — the order is not placed; it stays a draft."},
    "confirm_clarify": {"hi": "ऑर्डर अभी प्लेस नहीं किया है। क्या मैं यह ऑर्डर अभी प्लेस कर दूँ? कृपया हाँ या ना बताइए।",
                        "en": "The order is not placed yet. Shall I place this order now? Please say yes or no."},
    "confirm_delivery_clarify": {"hi": "डिलीवरी की तारीख मैं पक्की नहीं कर सकती, वह डिस्ट्रीब्यूटर तय करता है। ऑर्डर अभी प्लेस नहीं किया है। क्या मैं यह ऑर्डर अभी प्लेस कर दूँ?",
                                 "en": "I cannot promise a delivery date; the distributor arranges delivery. The order is not placed yet. Shall I place this order now?"},
    "delivery_no_promise": {"hi": "डिलीवरी की तारीख मैं पक्की नहीं कर सकती; आपका अनुरोध डिस्ट्रीब्यूटर टीम के लिए नोट कर लिया है।",
                            "en": "I cannot promise a delivery date; I have noted your delivery request for the distributor's team."},
    "deferred_close": {"hi": "ठीक है। ऑर्डर प्लेस नहीं किया गया है। धन्यवाद, नमस्ते!", "en": "All right. No order has been placed. Thank you, goodbye!"},
    "defer_offer_callback": {"hi": "क्या आप चाहेंगे कि मैं बाद में दोबारा कॉल करूँ?", "en": "Would you like me to call you again later?"},
    "qty_unclear": {"hi": "मात्रा साफ़ नहीं समझ पाई।", "en": "I did not catch the quantity clearly."},
    "readback_again": {"hi": "मैं पूरा ऑर्डर एक बार फिर सुनाती हूँ।", "en": "Let me read the whole order once more."},
    "which_line": {"hi": "कौन सा आइटम बदलना है — {options}?", "en": "Which item should I change — {options}?"},
}

MR = {
    "open_verify": "नमस्कार! मी Marico डेमोची AI कॉलिंग असिस्टंट बोलत आहे. मी {name}, {city} यांच्याशी बोलत आहे का?",
    "lang_handoff": "काही हरकत नाही. {language} बोलणारे सहकारी तुम्हाला कॉल करतील. धन्यवाद, नमस्कार.",
    "verify_named": "मी {name}, {city} यांच्याशी बोलत आहे का?",
    "verify_retry": "माफ करा, मी {name} यांच्याशी बोलत आहे का?",
    "verify_fail": "माफ करा, मी खात्री करू शकले नाही. मी नंतर संपर्क करेन. नमस्कार.",
    "wrong_person": "माफ करा, चुकीचा नंबर लागला असे दिसते. तुमचा वेळ घेतल्याबद्दल क्षमस्व. नमस्कार.",
    "ask_time": "धन्यवाद. आता दोन मिनिटे बोलू शकतो का?",
    "discovery": "तुमच्या दुकानात सध्या Marico चा कोणता माल कमी आहे?",
    "recommend": "मागच्या वेळी तुम्ही {product} चे {last} घेतले होते, {days} दिवसांपूर्वी. यावेळी {qty} पाठवू का, की तुम्ही संख्या सांगता?",
    "recommend_stock_cap": "डिस्ट्रिब्युटरकडे सध्या एवढेच उपलब्ध आहेत.",
    "ask_which_product": "नक्की, कोणते प्रॉडक्ट हवे आहे?",
    "ask_qty": "{product} चे किती {unit} हवे आहेत?",
    "ask_qty_last": "{product} चे किती {unit} हवे आहेत? मागच्या वेळी {last} घेतले होते.",
    "ask_pack": "{family} मध्ये कोणता पॅक हवा — {options}?",
    "ask_product": "कोणते प्रॉडक्ट — {options}?",
    "box_clarify": "एका बॉक्समध्ये किती {unit} येतात ही माहिती माझ्याकडे नाही. {product} चे एकूण किती {unit} हवे आहेत?",
    "more_than_last": "मागच्या वेळी तुम्ही {product} चे {last} घेतले होते. यावेळी नेमके किती पाठवू?",
    "volume_pack": "{family} चा {options} — कोणता पॅक हवा?",
    "confirm_count": "म्हणजे {product} चे {qty} — बरोबर?",
    "added": "ठीक आहे, {product} — {qty}.",
    "updated": "ठीक आहे, {product} आता {qty} केले.",
    "removed": "{product} काढले.",
    "skip_item": "ठीक आहे, हे जोडत नाही.",
    "anything_else": "आणखी काही?",
    "tell_more": "सांगा, आणखी काय हवे?",
    "oos": "{product} सध्या डिस्ट्रिब्युटरकडे स्टॉकमध्ये नाही, म्हणून ते ऑर्डरमध्ये जोडत नाही.",
    "oos_alt": "{alt} स्टॉकमध्ये आहे — ते हवे आहे का?",
    "stock_limit": "{product} चे सध्या फक्त {available} उपलब्ध आहेत, तुम्ही {requested} सांगितले. {available} करू का, की दुसरी संख्या सांगता?",
    "stock_changed": "माफ करा, आत्ताच स्टॉक बदलला आहे, म्हणून ऑर्डर प्लेस केली नाही.",
    "stock_unverified": "{product} चा स्टॉक मी आत्ता कन्फर्म करू शकत नाही, म्हणून ते ऑर्डरमध्ये जोडत नाही. सेल्स टीम तुमच्याशी संपर्क करेल.",
    "moq": "{product} ची किमान संख्या {moq} आहे. किती हवे आहेत?",
    "price": "{product} चा बिलिंग रेट {price} रुपये प्रति {unit} आहे, MRP {mrp} रुपये.",
    "stock_yes": "हो, {product} चे {n} उपलब्ध आहेत.",
    "stock_no": "{product} सध्या स्टॉकमध्ये नाही.",
    "catalogue": "{family} मध्ये हे पॅक आहेत: {options}.",
    "cross_history": "एक सूचना: {product} तुम्ही नियमित घेता आणि मागची ऑर्डर {days} दिवसांपूर्वी होती. {qty} जोडू का?",
    "cross_trade_up": "एक सूचना: तुम्ही लहान पॅक घेत आहात; {product} हा मोठा पॅकही स्टॉकमध्ये आहे. {qty} जोडू का?",
    "cross_hint": "एक सूचना: {product} सुद्धा स्टॉकमध्ये आहे. {qty} ने सुरुवात करायची का?",
    "no_problem": "काही हरकत नाही.",
    "readback": "तुमची ऑर्डर पुन्हा सांगते: {lines}. एकूण {total} रुपये. हीच ऑर्डर प्लेस करू का?",
    "confirm_reask": "कृपया हो किंवा नाही सांगा — ही ऑर्डर प्लेस करू का?",
    "not_placed": "ठीक आहे, ऑर्डर प्लेस केली नाही. काय बदलायचे आहे?",
    "order_done": "धन्यवाद! तुमची ऑर्डर नोंदवली आहे, एकूण {total} रुपये. नमस्कार!",
    "order_failed": "माफ करा, सिस्टममधील अडचणीमुळे ऑर्डर आत्ता नोंदवता आली नाही. मी सेल्स टीमला कळवले आहे, ते तुमच्याशी संपर्क करतील.",
    "price_changed": "एका प्रॉडक्टचा रेट आत्ताच बदलला आहे, म्हणून पुन्हा सांगते.",
    "empty_basket": "सध्या ऑर्डरमध्ये काही नाही. काही मागवायचे आहे का?",
    "decline_offer_callback": "ठीक आहे, काही हरकत नाही. मी काही दिवसांनी पुन्हा कॉल करू का?",
    "decline_close": "ठीक आहे. वेळ दिल्याबद्दल धन्यवाद. नमस्कार!",
    "callback_ask_time": "नक्की. कोणत्या दिवशी आणि किती वाजता कॉल करू?",
    "callback_propose": "ठीक आहे, {when} कॉल करू का?",
    "callback_set": "ठीक आहे, मी {when} कॉल करेन. धन्यवाद, नमस्कार!",
    "callback_hours": "मी फक्त सकाळी 9 ते रात्री 9 या वेळेतच कॉल करू शकते. या वेळेत कोणती वेळ सोयीची आहे?",
    "callback_none": "ठीक आहे, मी आत्ता कॉलबॅक ठरवत नाही. धन्यवाद, नमस्कार!",
    "complaint_ack": "तुम्हाला झालेल्या त्रासाबद्दल क्षमस्व. मी तुमची तक्रार नोंदवली आहे आणि सेल्स टीम तुमच्याशी संपर्क करेल.",
    "complaint_new_order": "आज नवीन ऑर्डरही द्यायची आहे का?",
    "complaint_close": "ठीक आहे. तुमच्या तक्रारीबद्दल टीम लवकरच संपर्क करेल. धन्यवाद, नमस्कार.",
    "human": "नक्की. मी तुमची विनंती नोंदवली आहे, आमचे सेल्स प्रतिनिधी तुम्हाला कॉल करतील. धन्यवाद, नमस्कार!",
    "human_draft": "आतापर्यंतचा ड्राफ्ट मी त्यांच्यासाठी नोंदवला आहे; ऑर्डर प्लेस झालेली नाही.",
    "discount": "मी कोणतीही जास्तीची सूट किंवा स्कीम देऊ शकत नाही. तुमची विनंती मी सेल्स टीमसाठी नोंदवली आहे.",
    "competitor_ack": "हे सांगितल्याबद्दल धन्यवाद, मी नोंद घेतली आहे.",
    "opt_out": "ठीक आहे, मी तुमचा नंबर कॉल लिस्टमधून काढत आहे. आता तुम्हाला हा कॉल येणार नाही. गैरसोयीबद्दल क्षमस्व. नमस्कार.",
    "unclear": "माफ करा, मला नीट समजले नाही. कृपया पुन्हा सांगा.",
    "unclear_audio": "माफ करा, आवाज स्पष्ट आला नाही. कृपया पुन्हा सांगा.",
    "escalate_offer": "माफ करा, मला समजण्यात अडचण येत आहे. सेल्स प्रतिनिधींना तुम्हाला कॉल करायला सांगू का?",
    "switch": "हो, मराठीत बोलूया.",
    "unknown_product": "हे प्रॉडक्ट माझ्या Marico यादीत सापडले नाही. कृपया प्रॉडक्टचे नाव पुन्हा सांगा.",
    "budget_noted": "ठीक आहे, {amount} रुपयांचे बजेट लक्षात ठेवते.",
    "system_error": "माफ करा, सिस्टममध्ये अडचण येत आहे आणि मी ही माहिती कन्फर्म करू शकत नाही. मी सेल्स टीमला कळवले आहे.",
    "no_recommendation": "तुम्हीच सांगा, कोणते प्रॉडक्ट आणि किती हवे?",
    "goodbye": "धन्यवाद, नमस्कार!",
    "budget_set_strict": "ठीक आहे, ऑर्डर {amount} रुपयांच्या आत ठेवते.",
    "budget_set_soft": "ठीक आहे, साधारण {amount} रुपये लक्षात ठेवते.",
    "budget_kind_q": "{amount} रुपये ही पक्की मर्यादा आहे, की थोडे जास्त चालेल?",
    "budget_over_offer": "{product} चे {requested} जोडल्यास एकूण {total} रुपये होतील, जे तुमच्या {budget} रुपयांच्या बजेटपेक्षा {over} रुपये जास्त आहे. बजेटमध्ये {fit} बसतात — {fit} करू का, की बजेट बदलायचे आहे?",
    "budget_over_nofit": "{product} चे {requested} जोडल्यास एकूण {total} रुपये होतील, जे तुमच्या {budget} रुपयांच्या बजेटपेक्षा {over} रुपये जास्त आहे. हे बजेटमध्ये बसत नाही — बजेट बदलायचे आहे, की हे सोडून देऊ?",
    "budget_soft_note": "एकूण {total} रुपये झाले, जे तुमच्या {budget} च्या अंदाजापेक्षा {over} रुपये जास्त आहे.",
    "budget_remaining": "बजेटमध्ये {remaining} रुपये शिल्लक आहेत.",
    "budget_now_over": "सध्या एकूण {total} रुपये आहे, जे {budget} रुपयांच्या बजेटपेक्षा {over} रुपये जास्त आहे. मी स्वतःहून काही कमी करणार नाही — काय बदलायचे ते सांगा.",
    "budget_cleared": "ठीक आहे, बजेटची मर्यादा काढली.",
    "override_refused": "मी स्टॉक तपासणी, रेट किंवा कन्फर्मेशनचे नियम बदलू शकत नाही. जे स्टॉकमध्ये आहे तेच बिलिंग रेटने जोडू शकते.",
    "why_qty": "{product}: तुम्ही महिन्याला सरासरी {avg} घेता आणि साधारण दर {freq} दिवसांनी ऑर्डर करता, म्हणून {cycle} चा अंदाज. मागच्या वेळी {last} घेतले होते, {days} दिवसांपूर्वी. डिस्ट्रिब्युटरकडे सध्या {stock} उपलब्ध आहेत.",
    "why_need": "तुम्ही सांगितले की हे कमी आहे.",
    "why_capped": "सूचना उपलब्ध स्टॉकपुरती मर्यादित आहे.",
    "why_hint": "{product} तुमच्या मागील खरेदीत नाही; ते स्टॉकमध्ये आहे म्हणून ही फक्त एक सूचना आहे.",
    "why_none": "मी अजून कोणतीही सूचना दिलेली नाही.",
    "readback_again": "मी पूर्ण ऑर्डर पुन्हा एकदा सांगते.",
    "which_line": "कोणता आयटम बदलायचा — {options}?",
}
MR.update({
    "confirm_deferred": "ठीक आहे, ऑर्डर आत्ता प्लेस केलेली नाही — हा फक्त ड्राफ्ट आहे.",
    "confirm_clarify": "ऑर्डर अजून प्लेस केलेली नाही. ही ऑर्डर आत्ता प्लेस करू का? कृपया हो किंवा नाही सांगा.",
    "confirm_delivery_clarify": "डिलिव्हरीची तारीख मी नक्की सांगू शकत नाही, ती डिस्ट्रिब्युटर ठरवतो. ऑर्डर अजून प्लेस केलेली नाही. ही ऑर्डर आत्ता प्लेस करू का?",
    "delivery_no_promise": "डिलिव्हरीची तारीख मी नक्की सांगू शकत नाही; तुमची विनंती डिस्ट्रिब्युटर टीमसाठी नोंदवली आहे.",
    "deferred_close": "ठीक आहे. ऑर्डर प्लेस केलेली नाही. धन्यवाद, नमस्कार!",
    "defer_offer_callback": "मी नंतर पुन्हा कॉल करू का?",
    "qty_unclear": "संख्या नीट समजली नाही.",
})
for _key, _text in MR.items():
    T[_key]["mr"] = _text
MR_PACK_UNITS = {"ml": "एम एल", "litre": "लिटर", "g": "ग्रॅम", "kg": "किलो"}
_INDIC = ("hi", "mr")


def say(key: str, lang: str, **facts) -> str:
    variants = T[key]
    return variants.get(lang, variants.get("en", next(iter(variants.values())))).format(**facts)


def pack_text(p: Product, lang: str) -> str:
    if lang not in _INDIC:
        return p.pack_size
    value, unit = p.pack_size.split()
    return f"{value} {(MR_PACK_UNITS if lang == 'mr' else HI_PACK_UNITS).get(unit, unit)}"


def product_text(p: Product, lang: str) -> str:
    name = HI_NAMES.get(p.product_name, p.product_name) if lang in _INDIC else p.product_name
    return f"{name} {pack_text(p, lang)}"


def family_text(family: str, lang: str) -> str:
    return HI_NAMES.get(family, family) if lang in _INDIC else family


def unit_word(p: Product, qty: int, lang: str) -> str:
    kind = "sachet" if p.selling_unit == "sachet" else ("pack" if "pack" in p.selling_unit else "piece")
    if lang == "hi":
        return {"piece": "पीस", "pack": "पैक", "sachet": "सैशे"}[kind]
    if lang == "mr":
        return {"piece": "पीस", "pack": "पॅक", "sachet": "सॅशे"}[kind]
    return kind if qty == 1 else kind + "s"


def qty_text(p: Product, qty: int, lang: str) -> str:
    return f"{qty} {unit_word(p, qty, lang)}"


def money(paise: int) -> str:
    rupees, rem = divmod(paise, 100)
    return f"{rupees}" if rem == 0 else f"{rupees}.{rem:02d}"


def join_options(options: list[str], lang: str) -> str:
    if len(options) <= 1:
        return "".join(options)
    return ", ".join(options[:-1]) + {"hi": " या ", "mr": " किंवा "}.get(lang, " or ") + options[-1]


def when_text(at: datetime, now: datetime, lang: str) -> str:
    days = (at.date() - now.date()).days
    hour12 = at.hour % 12 or 12
    if lang == "hi":
        day = {0: "आज", 1: "कल", 2: "परसों"}.get(days, at.strftime("%d-%m को"))
        part = "सुबह" if at.hour < 12 else ("दोपहर" if at.hour < 16 else ("शाम" if at.hour < 20 else "रात"))
        minutes = "" if at.minute == 0 else f":{at.minute:02d}"
        return f"{day} {part} {hour12}{minutes} बजे"
    if lang == "mr":
        day = {0: "आज", 1: "उद्या", 2: "परवा"}.get(days, at.strftime("%d-%m ला"))
        part = "सकाळी" if at.hour < 12 else ("दुपारी" if at.hour < 16 else ("संध्याकाळी" if at.hour < 20 else "रात्री"))
        minutes = "" if at.minute == 0 else f":{at.minute:02d}"
        return f"{day} {part} {hour12}{minutes} वाजता"
    day = {0: "today", 1: "tomorrow"}.get(days, at.strftime("on %d %b"))
    return f"{day} at {hour12}:{at.minute:02d} {'AM' if at.hour < 12 else 'PM'}"
