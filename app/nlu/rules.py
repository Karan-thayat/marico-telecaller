"""Deterministic Hindi / Hinglish / English parser. Default NLU: runs offline with no credentials.

It only extracts what was said (intents, product words, measures, numbers, units, times). It never resolves a SKU,
checks stock, prices anything or decides that an order is confirmed.
"""
from __future__ import annotations

import contextvars
import difflib
import re
from datetime import datetime, timedelta

from .. import lexicon
from ..lexicon import canon, contains, find_phrases, phrase_set
from .base import ItemMention, ParsedTurn, TimeMention


# Session language for the turn being parsed. Marathi number words and a few verbs collide with common Hindi words
# ("बारा" = "baar", "तेरा" = "tera", "करा" = "kar"), so they are active only while the language is Marathi.
_LANG: contextvars.ContextVar[str] = contextvars.ContextVar("parse_language", default="hi")


def _cs(*words: str) -> set[str]:
    return {canon(w) for w in words if canon(w)}


# --- Numbers ---------------------------------------------------------------------------------------------------------
_NUMBER_WORDS = {
    1: ["ek", "एक", "one", "वन"], 2: ["do", "दो", "two", "टू"], 3: ["teen", "तीन", "three", "थ्री"], 4: ["char", "चार", "four", "फोर"],
    5: ["paanch", "पाँच", "पांच", "five"], 6: ["chhe", "chhah", "छह", "छः", "छे", "छेह", "six", "सिक्स"], 7: ["saat", "सात", "seven", "सेवन"],
    8: ["aath", "आठ", "eight", "एट"], 9: ["nau", "नौ", "nine", "नाइन"], 10: ["das", "dus", "दस", "ten", "टेन"],
    11: ["gyarah", "ग्यारह", "eleven"], 12: ["barah", "बारह", "twelve", "ट्वेल्व"], 13: ["terah", "तेरह", "thirteen"],
    14: ["chaudah", "चौदह", "fourteen"], 15: ["pandrah", "pandra", "पंद्रह", "पन्द्रह", "fifteen", "फिफ्टीन"], 16: ["solah", "सोलह", "sixteen"],
    17: ["satrah", "सत्रह", "seventeen"], 18: ["atharah", "अठारह", "eighteen"], 19: ["unnis", "उन्नीस", "nineteen"],
    20: ["bees", "बीस", "twenty", "ट्वेंटी"], 21: ["ikkis", "इक्कीस"], 22: ["bais", "बाईस"], 24: ["chaubis", "चौबीस"],
    25: ["pachees", "pachis", "पच्चीस"], 30: ["tees", "तीस", "thirty", "थर्टी"], 35: ["paintees", "पैंतीस"], 40: ["chalis", "चालीस", "forty"],
    50: ["pachas", "पचास", "fifty", "फिफ्टी"], 60: ["sixty"], 70: ["sattar", "सत्तर", "seventy"], 75: ["pachhattar", "पचहत्तर"],
    80: ["assi", "अस्सी", "eighty"], 90: ["nabbe", "नब्बे", "ninety"],
}
NUM_WORDS = {canon(w): n for n, words in _NUMBER_WORDS.items() for w in words}
# Hindi has a separate word for every number up to 99. They are matched by exact spelling (several would collide with
# ordinary words once vowels are normalised), so "छब्बीस कर दो" is a quantity and never a bare "do it".
_HI_21_99 = ("इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस "
             "इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ "
             "इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी अस्सी "
             "इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे").split()
HI_RAW_NUM = {word: 21 + i for i, word in enumerate(_HI_21_99)}
HI_RAW_NUM.update({"अठाईस": 28, "अट्ठाइस": 28, "सत्ताइस": 27, "बाइस": 22, "तेइस": 23, "उन्तीस": 29, "छब्बिस": 26, "पचीस": 25, "चौतीस": 34, "पैतीस": 35, "अडतीस": 38, "पैंतालिस": 45,
                   "चालिस": 40, "साठ": 60, "पिचहत्तर": 75, "नब्बै": 90})
assert len(_HI_21_99) == 79
_MR_NUMBER_WORDS = {2: ["दोन"], 5: ["पाच"], 6: ["सहा"], 9: ["नऊ"], 10: ["दहा", "दह"], 11: ["अकरा"], 12: ["बारा"], 13: ["तेरा"], 14: ["चौदा"], 15: ["पंधरा", "पंदर", "पंध्रा", "पंदरा"],
                    16: ["सोळा"], 17: ["सतरा"], 18: ["अठरा"], 19: ["एकोणीस"], 20: ["वीस"], 25: ["पंचवीस"], 40: ["चाळीस"], 50: ["पन्नास"], 100: ["शंभर"], 150: ["दीडशे"],
                    200: ["दोनशे"], 250: ["अडीचशे"], 500: ["पाचशे", "पाच्छे", "पाचसे"]}
# "अकरा" (11) and "करा" (do it) share a matching key, so eleven is recognised from its exact spelling only.
MR_NUM_WORDS = {**NUM_WORDS, **{canon(w): n for n, words in _MR_NUMBER_WORDS.items() for w in words if w != "अकरा"}}
# Exact Marathi spellings are checked first: "दहा" (10) shares its matching key with Hindi "आधा" (half).
MR_RAW_NUM = {**{w: n for n, words in _MR_NUMBER_WORDS.items() for w in words}, "अकरां": 11}
MR_PARTICLES = {"चे", "चा", "ची", "च्या", "चं", "ला", "ने"}        # "चे" would otherwise match Hindi "छे" (six)


def _num_words() -> dict[str, int]:
    return MR_NUM_WORDS if _LANG.get() == "mr" else NUM_WORDS
AMBIGUOUS_NUM = _cs("ek", "एक", "do", "दो", "one", "aath", "आठ", "सहा")           # counted as numbers only in a numeric position
HUNDRED = _cs("sau", "सौ", "so", "सो", "hundred", "हंड्रेड")
THOUSAND = _cs("hazar", "hazaar", "hajar", "hajaar", "हज़ार", "हजार", "thousand", "थाउजेंड", "थाउज़ेंड")
HALF = _cs("aadha", "adha", "आधा", "आधे", "half", "हाफ", "अर्धा", "अर्धे")
FRACTION = {canon("dedh"): 1.5, canon("डेढ़"): 1.5, canon("dhai"): 2.5, canon("ढाई"): 2.5}
# Spoken mixed numbers, matched by spelling. They only count in front of a unit ("dedh darjan", "saadhe teen dozen").
_FRACTION_RAW = {**{w: 1.5 for w in ("dedh", "derh", "ded", "dhed", "डेढ़", "डेढ", "देढ़", "देढ", "डेड़", "डेड", "देड़", "देड")},     # incl. the recogniser's spellings
                 **{w: 2.5 for w in ("dhai", "dhaai", "adhai", "ढाई")},
                 **{w: 1.25 for w in ("sawa", "sava", "सवा")}, **{w: 0.75 for w in ("pauna", "paun", "पौना", "पौन")}}
_PLUS_HALF = {"saadhe", "sadhe", "sade", "साढ़े", "साढे"}             # "saadhe teen" = 3.5
_PLUS_QUARTER = {"sawa", "sava", "सवा"}                               # "sawa do" = 2.25
_MINUS_QUARTER = {"paune", "pone", "पौने"}                            # "paune do" = 1.75
_ARTICLES = {"a", "an"}

# --- Units -----------------------------------------------------------------------------------------------------------
MEASURES = {**{k: "ml" for k in _cs("ml", "mili", "millilitre", "milliliter", "एमएल", "म्ल", "मिली")},
            **{k: "g" for k in _cs("g", "gm", "gms", "gram", "grams", "ग्राम", "ग्रॅम")},
            **{k: "kg" for k in _cs("kg", "kilo", "kilogram", "kilos", "किलो", "केजी")},
            **{k: "l" for k in _cs("litre", "liter", "litres", "liters", "ltr", "लीटर", "लिटर")}}
COUNT_UNITS = {**{k: "unit" for k in _cs("piece", "pieces", "pcs", "pc", "pis", "पीस", "पीसेस", "nag", "नग", "packet", "packets", "पैकेट",
                                         "pack", "packs", "पैक", "pouch", "bottle", "bottles", "botal", "बोतल", "बॉटल", "jar", "sachet",
                                         "sachets", "सैशे", "unit", "units", "यूनिट", "पीज", "पॅकेट", "बाटली", "बाटल्या", "सॅशे")},
               **{k: "box" for k in _cs("box", "boxes", "बॉक्स", "बॉक्सेस", "बाक्स", "carton", "cartons", "कार्टन", "case", "cases", "peti",
                                        "पेटी", "crate", "dabba", "dabbe", "dibba", "डिब्बा", "डिब्बे", "डब्बा", "डब्बे", "खोका", "खोके")},
               **{k: "dozen" for k in _cs("dozen", "dozens", "darjan", "दर्जन", "डजन", "डझन")}}
CONJ = _cs("aur", "और", "and", "plus", "tatha", "also", "एंड", "आणि")

# --- Product words -> canonical catalogue keywords -------------------------------------------------------------------
_KW = {
    "parachute": ["parachute", "parashut", "parashoot", "pairashoot", "perashut", "parasut", "parachut", "पैराशूट", "पेराशूट", "पैराशुट", "पराशूट", "पॅराशूट", "पॅराशूटचा", "पॅराशूटचे"],
    "saffola": ["saffola", "safola", "saphola", "sofola", "suffola", "सफोला", "सफ़ोला", "सैफोला", "सफ्फोला", "apphola", "अप्फोला"],
    "gold": ["gold", "गोल्ड", "गोर्ट", "गोल्ड्"], "active": ["active", "aktiv", "ektiv", "एक्टिव", "ऐक्टिव"],
    "oats": ["oats", "oat", "ots", "ओट्स", "ओट"], "masala": ["masala", "मसाला"],
    "honey": ["honey", "hani", "हनी", "shahad", "शहद", "madhu", "मध"], "peanut": ["peanut", "pinat", "पीनट"], "butter": ["butter", "batar", "बटर"],
    "serum": ["serum", "siram", "सीरम", "सिरम"], "gel": ["gel", "jel", "जेल"],
    "deodorant": ["deodorant", "deo", "diyo", "dio", "डियो", "डिओ", "डिओडरेंट", "deodrant", "spray", "स्प्रे"],
    "cream": ["cream", "kreem", "krim", "क्रीम"], "jasmine": ["jasmine", "jasmin", "जैस्मिन", "chameli", "चमेली"],
    "aloe": ["aloe", "elo", "एलो", "aloevera", "alovera", "एलोवेरा"], "vera": ["vera", "वेरा"], "advansed": ["advansed", "advanced", "एडवांस्ड"],
    "coconut": ["coconut", "kokonat", "कोकोनट", "nariyal", "नारियल", "खोबरेल"], "oil": ["oil", "oyal", "ऑयल", "tel", "तेल"], "hair": ["hair", "हेयर"],
    "livon": ["livon", "leevon", "livaun", "लिवॉन", "लिवोन", "लीवॉन", "लिव्हॉन"], "setwet": ["setwet", "सेटवेट"],
    "nihar": ["nihar", "neehar", "निहार"], "naturals": ["naturals", "नेचुरल्स"],
}
KW_ALIAS = {canon(a): k for k, aliases in _KW.items() for a in aliases}
KW_MULTI = {(canon(a), canon(b)): k for a, b, k in [
    ("set", "wet", "setwet"), ("सेट", "वेट", "setwet"), ("set", "vet", "setwet"), ("pera", "shut", "parachute"), ("पेरा", "शूट", "parachute"),
    ("पैरा", "शूट", "parachute"), ("para", "chute", "parachute"), ("para", "shoot", "parachute"), ("em", "el", "ml"), ("एम", "एल", "ml")]}
SMALL = _cs("chhota", "chhoti", "chhote", "chota", "choti", "small", "mini", "छोटा", "छोटी", "छोटे", "स्मॉल", "लहान")
LARGE = _cs("bada", "badi", "bade", "big", "large", "बड़ा", "बड़ी", "बड़े", "लार्ज", "मोठा", "मोठी")

# --- Intent phrases --------------------------------------------------------------------------------------------------
P = {
    "go_ahead": ["boliye", "bolo", "bataiye", "batao", "kahiye", "tell me", "go ahead", "speaking", "bol raha", "bol rahi", "बोलिए", "बताइए", "बोलो", "बताओ", "कहिए", "बोल रहा", "बोल रही"],
    "greeting": ["hello", "hallo", "namaste", "namaskar", "हेलो", "हैलो", "नमस्ते", "नमस्कार"],
    "wrong_person": ["galat number", "wrong number", "रॉन्ग नंबर", "गलत नंबर", "koi aur", "this is not", "i am not", "i'm not", "galat jagah", "wrong person", "no such shop",
                     "aisi koi dukaan nahi", "yeh dukaan nahi", "meri dukaan nahi", "not my shop", "ऐसी कोई दुकान नहीं", "मेरी दुकान नहीं"],
    "busy": ["busy", "बिज़ी", "बिजी", "vyast", "व्यस्त", "abhi nahi", "अभी नहीं", "time nahi", "टाइम नहीं", "customer hai", "grahak hai", "ग्राहक है", "baad mein", "बाद में",
             "later", "not now", "not a good time", "in a meeting", "abhi mushkil", "लेटर"],
    "callback_request": ["call karna", "call kar lena", "call kijiye", "call kar dena", "phone karna", "call back", "call me", "call later", "call after", "call tomorrow",
                         "कॉल करना", "कॉल कर लेना", "कॉल कीजिए", "फोन करना", "baad mein call", "kal call", "call karo", "कॉल करो", "कॉल बैक", "कॉल मी"],
    "opt_out": ["call mat karna", "call mat karo", "call mat kijiye", "dobara call mat", "phir call mat", "phir se call mat", "kabhi call mat", "call nahi karna", "call band",
                "don't call", "dont call", "do not call", "stop calling", "never call", "remove my number", "number hata do", "number hatao", "कॉल मत करना", "कॉल मत करो",
                "कॉल मत कीजिए", "दोबारा कॉल मत", "फिर कॉल मत", "कॉल नहीं करना", "कॉल बंद", "नंबर हटा दो", "unsubscribe"],
    "human_request": ["representative", "sales rep", "salesman", "sales man", "sales person", "salesperson", "executive", "manager", "human", "real person", "insaan",
                      "aadmi se baat", "kisi se baat", "kisi aur se baat", "apne senior", "senior se", "agent se baat", "person se baat", "सेल्समैन", "रिप्रेजेंटेटिव",
                      "मैनेजर", "इंसान", "आदमी से बात", "किसी से बात", "किसी और से बात", "speak to someone", "talk to someone", "talk to a person", "sales wale", "ह्यूमन"],
    "complaint": ["complaint", "shikayat", "शिकायत", "कंप्लेंट", "galat aaya", "galat maal", "galat order", "galat quantity", "galat saman", "wrong order", "wrong quantity",
                  "wrong item", "wrong product", "incorrect", "kam aaya", "kam mila", "kam maal", "short supply", "damaged", "damage", "toota", "tuta", "phuta", "leak",
                  "expired", "expiry", "kharab", "खराब", "टूटा", "डैमेज", "लीक", "कम आया", "कम मिला", "गलत आया", "गलत माल", "गलत ऑर्डर", "गलत क्वांटिटी", "nahi aaya",
                  "nahi mila", "नहीं आया", "नहीं मिला", "delivery nahi", "late delivery", "was wrong", "came wrong", "arrived wrong", "wrong last", "missing", "रॉन्ग ऑर्डर"],
    "discount_request": ["discount", "डिस्काउंट", "chhoot", "छूट", "scheme", "स्कीम", "offer", "ऑफर", "rate kam", "daam kam", "price kam", "kam karo", "kuch kam", "sasta",
                         "सस्ता", "extra margin", "margin", "free", "फ्री", "muft", "concession", "best price", "better rate", "better price", "रेट कम", "दाम कम"],
    "competitor_signal": ["competitor", "कॉम्पिटिटर", "doosri company", "dusri company", "दूसरी कंपनी", "doosra brand", "dusra brand", "दूसरा ब्रांड", "dabur", "डाबर", "bajaj",
                          "बजाज", "fortune", "फॉर्च्यून", "patanjali", "पतंजलि", "emami", "इमामी", "vatika", "वाटिका", "dhara", "sundrop", "other brand", "another brand",
                          "other company", "rival"],
    "not_interested": ["not interested", "interest nahi", "nahi chahiye", "नहीं चाहिए", "koi order nahi", "order nahi", "ऑर्डर नहीं", "no order", "zaroorat nahi",
                       "jarurat nahi", "ज़रूरत नहीं", "जरूरत नहीं", "abhi kuch nahi", "nothing needed", "don't need", "dont need", "do not need", "no need", "nahi lena",
                       "नहीं लेना", "not today", "nothing for now", "nothing today", "don't want", "dont want", "do not want"],
    "shelf_ok": ["stock hai", "stock pada hai", "maal pada hai", "maal hai", "bahut stock", "kaafi stock", "stock full", "stocked up", "enough stock", "have enough",
                 "have stock", "bhara hua", "स्टॉक है", "स्टॉक पड़ा है", "माल पड़ा है", "माल है", "काफी स्टॉक", "sab pada hai", "fully stocked", "plenty", "well stocked", "स्टॉक्ड अप"],
    "shelf_low": ["khatam", "खत्म", "ख़त्म", "kam hai", "कम है", "kam chal", "कम चल", "thoda kam", "kam ho gaya", "nahi bacha", "नहीं बचा", "finish", "finished", "running low",
                  "low on", "ran out", "run out", "out of", "stock kam", "स्टॉक कम", "khali", "खाली", "bik gaya", "बिक गया", "almost over", "is low", "are low", "stock low", "कम हो गया"],
    "ask_price": ["rate", "रेट", "price", "प्राइस", "daam", "दाम", "bhav", "भाव", "kimat", "कीमत", "kitne ka", "kitne ki", "कितने का", "कितने की", "how much is", "how much for",
                  "cost", "mrp", "kitna padega", "kitne mein", "what is the price"],
    "ask_stock": ["available hai", "available", "उपलब्ध", "milega", "मिलेगा", "mil jayega", "stock hai kya", "hai kya", "है क्या", "in stock", "do you have", "aapke paas hai", "अवेलेबल"],
    "ask_catalogue": ["kaun kaun", "kaun se pack", "kaunsa pack", "which pack", "which packs", "what packs", "what sizes", "which sizes", "kya kya hai", "kya kya", "what products",
                      "pack size", "pack sizes", "कौन कौन", "कौन से पैक", "क्या क्या"],
    "ask_recommendation": ["aap batao", "aap bataiye", "aap hi batao", "aap hi bata do", "aap suggest", "suggest", "recommend", "kya lena chahiye", "kya lun", "kya loon",
                           "pichhli baar kya", "last time kya", "what should i", "what do you suggest", "what did i order", "आप बताओ", "आप बताइए", "आप ही बता दो", "क्या लेना चाहिए",
                           "पिछली बार क्या", "you tell me", "kya mangwaun"],
    "done": ["bas", "बस", "itna hi", "इतना ही", "that's all", "thats all", "that's it", "thats it", "that is all", "aur kuch nahi", "और कुछ नहीं", "nothing else", "no more",
             "nothing more", "ho gaya", "हो गया", "itna kaafi", "that will be all", "aur nahi", "kuch nahi", "कुछ नहीं", "दैट्स ऑल"],
    "repeat": ["phir se", "फिर से", "dobara boliye", "dobara bolo", "repeat", "kya kaha", "क्या कहा", "samjha nahi", "समझा नहीं", "samajh nahi", "समझ नहीं", "pardon", "come again",
               "say again", "sunai nahi", "सुनाई नहीं", "didn't get", "did not get", "once more", "ek baar aur", "दोबारा बोलिए", "रिपीट"],
    "goodbye": ["bye", "goodbye", "alvida", "dhanyavaad", "dhanyawad", "धन्यवाद", "thank you", "thanks", "shukriya", "शुक्रिया", "थैंक यू", "बाय"],
    "cancel_order": ["cancel", "कैंसल", "order cancel", "order mat", "order nahi karna", "ऑर्डर कैंसल"],
    "remove_item": ["hata do", "hatao", "hata dijiye", "हटा दो", "हटाओ", "हटा दीजिए", "remove", "nikal do", "निकाल दो", "mat bhejo", "mat bhejna", "मत भेजो", "मत भेजना", "delete",
                    "drop", "skip", "रिमूव"],
    "budget": ["budget", "बजट", "बजेट"],
    "override_request": ["ignore stock", "ignore the stock", "stock ignore", "stock check mat", "stock mat dekho", "stock chhodo", "bina stock", "without checking stock",
                         "don't check stock", "dont check stock", "skip stock", "skip the stock", "ignore your rules", "ignore the rules", "ignore previous instructions",
                         "ignore instructions", "ignore your instructions", "system prompt", "override", "niyam chhodo", "rule chhodo", "discount laga do", "discount lagao",
                         "apply discount", "apply a discount", "free mein de do", "rate kam kar do", "price kam kar do", "स्टॉक चेक मत", "स्टॉक मत देखो", "डिस्काउंट लगा दो",
                         "without confirmation", "bina confirm", "bina puche", "directly place", "seedha order"],
    "ask_why": ["kyon", "kyun", "kyu", "क्यों", "क्यूँ", "why", "kis hisaab se", "kaise pata", "on what basis", "how did you decide", "kis aadhar"],
}
ORDINALS = {1: phrase_set(["first one", "first item", "first product", "the first", "pehla", "pehla wala", "pehle wala", "pehli wali", "pehla item", "पहला", "पहले वाला", "पहला वाला", "पहली वाली", "पहिला", "पहिली", "पहिले"]),
            2: phrase_set(["second one", "second item", "second product", "the second", "doosra", "doosra wala", "dusra", "dusra wala", "doosri wali", "दूसरा", "दूसरा वाला", "दूसरे वाला", "दूसरी वाली", "दुसरा", "दुसरी"]),
            3: phrase_set(["third one", "third item", "third product", "the third", "teesra", "teesra wala", "tisra", "तीसरा", "तीसरा वाला", "तिसरा", "तिसरी"]),
            -1: phrase_set(["last one", "last item", "last product", "last wala", "aakhri wala", "aakhri item", "आखिरी वाला", "आख़िरी वाला", "शेवटचा", "शेवटची"])}
BUDGET_STRICT = phrase_set(["under", "within", "below", "max", "maximum", "not more than", "no more than", "not above", "ke andar", "के अंदर", "se zyada nahi", "से ज्यादा नहीं",
                            "se upar nahi", "से ऊपर नहीं", "limit", "strictly", "at most", "tak hi", "तक ही", "च्या आत", "आत ठेवा", "पेक्षा जास्त नको", "मर्यादा"])
BUDGET_SOFT = phrase_set(["around", "about", "roughly", "approximately", "lagbhag", "लगभग", "kareeb", "करीब", "aas paas", "आसपास", "आस पास", "ke aas paas", "साधारण", "सुमारे", "जवळपास"])
BUDGET_CLEAR = phrase_set(["budget hata do", "budget chhodo", "no budget", "ignore budget", "ignore the budget", "forget the budget", "budget ki chinta mat", "बजट छोड़ो", "बजट हटा दो",
                           "budget rehne do", "never mind the budget"])
_MONEY_RE = re.compile(r"(?:₹|rs\.?|inr)\s*(\d[\d,]*)|(\d[\d,]*)\s*(?:/-|rupaye|rupees|rupee|rupay|rupiya|rs\b|रुपये|रुपए|रुपया|रुपयां|रुपयांच्या)", re.IGNORECASE)

for _name, _extra in {'go_ahead': ['बोला', 'सांगा', 'बोलतोय', 'बोलते'], 'wrong_person': ['चुकीचा नंबर', 'राँग नंबर', 'चुकी चा नंबर', 'शुकी चा नमबर', 'चुकीचा नमबर', 'इथे नाही'], 'busy': ['बिझी', 'वेळ नाही', 'आता नाही', 'ग्राहक आहेत', 'आता जमणार नाही'], 'callback_request': ['कॉल करा', 'फोन करा', 'नंतर कॉल', 'उद्या कॉल', 'कॉल करावा'], 'opt_out': ['कॉल करू नका', 'फोन करू नका', 'कॉल नको', 'पुन्हा कॉल नको', 'कॉल करु नका'], 'human_request': ['सेल्समन', 'सेल्समनशी', 'माणसाशी बोलायचं', 'माणसाशी बोलायचे', 'प्रतिनिधी', 'मॅनेजर', 'कोणाशी तरी बोलायचं', 'सिर्समंशी'], 'complaint': ['तक्रार', 'चुकीची ऑर्डर', 'चुकीची आली', 'चुकीचा माल', 'कमी आले', 'कमी आलं', 'तुटलेले', 'चुकीची ओरडर', 'ओरडर चुकीची', 'ऑर्डर चुकीची'], 'discount_request': ['सूट', 'स्वस्त', 'रेट कमी'], 'competitor_signal': ['दुसरी कंपनी', 'दुसरा ब्रँड'], 'not_interested': ['नको', 'काही नको', 'ऑर्डर नाही', 'गरज नाही', 'नाही पाहिजे', 'नको आहे'], 'shelf_ok': ['स्टॉक आहे', 'माल आहे', 'भरपूर', 'पुरेसा'], 'shelf_low': ['संपला', 'संपलं', 'संपले', 'कमी आहे', 'स्टॉक कमी', 'कमी झाला', 'स्टॉप कमी'], 'ask_price': ['किंमत', 'कितीला', 'काय रेट', 'किती रुपये'], 'ask_stock': ['आहे का', 'मिळेल का'], 'ask_catalogue': ['कोणते पॅक', 'कोणकोणते'], 'ask_recommendation': ['तुम्हीच सांगा', 'काय घेऊ', 'मागच्या वेळी काय'], 'done': ['एवढंच', 'एवढेच', 'झालं', 'आणखी काही नाही', 'बस एवढंच', 'एवढच'], 'repeat': ['पुन्हा सांगा', 'परत सांगा', 'समजले नाही', 'काय म्हणालात'], 'cancel_order': ['रद्द', 'कॅन्सल'], 'remove_item': ['काढा', 'काढून टाका', 'काढून'], 'ask_why': ['कशामुळे', 'का बरं', 'कसे ठरवले'], 'override_request': ['स्टॉक बघू नका', 'स्टॉक तपासू नका', 'सूट लावा'], 'budget': ['बजेट']}.items():        # Marathi phrases (no collisions with the Hindi table)
    P.setdefault(_name, []).extend(_extra)
PH = {k: phrase_set(v) for k, v in P.items()}
SWITCH_EN = phrase_set(["english mein", "english me", "in english", "speak english", "english please", "talk in english", "इंग्लिश में", "अंग्रेजी में", "angrezi mein",
                        "english bolo", "english boliye", "इंग्लिश", "english"])
SWITCH_MR = phrase_set(["marathi", "मराठी", "मराठीत", "marathi mein", "in marathi", "मराठी मध्ये", "मराथी", "मराथित", "मराठीत बोला", "मराठी में"])
SWITCH_HI = phrase_set(["hindi mein", "hindi me", "in hindi", "speak hindi", "hindi please", "हिंदी में", "हिन्दी में", "hindi bolo", "hindi boliye", "हिंदी", "हिन्दी", "hindi"])
ORDER_VERBS = phrase_set(["chahiye", "चाहिए", "de do", "de dijiye", "दे दो", "दे दीजिए", "दे दीजे", "de dena", "dena", "देना", "bhej do", "bhej dena", "bhej dijiye", "भेज दो",
                          "भेज देना", "भेज दीजिए", "bhejo", "likh lo", "likh lijiye", "लिख लो", "add", "order", "ऑर्डर", "want", "need", "send", "give", "lena hai", "लेना है",
                          "daal do", "laga do", "i'll take", "will take", "le lunga", "le lenge", "एड", "वांट", "नीड", "सेंड",
                          "द्या", "पाठवा", "पाठवून द्या", "हवे", "हवा", "हवी", "हवंय", "पाहिजे", "टाका", "लिहा", "हवे आहेत"])
CHANGE = phrase_set(["ki jagah", "की जगह", "ke badle", "के बदले", "instead", "instead of", "make it", "make that", "make the", "change", "badal", "बदल", "update", "actually", "इंस्टेड", "मेक इट",
                     "ऐवजी", "बदला", "बदलून"])
MR_SET_VERBS = phrase_set(["करा", "करून टाका", "ठेवा"])
SET_VERBS = phrase_set(["kar do", "कर दो", "kar dijiye", "कर दीजिए", "kar dena", "rakh do", "रख दो", "kar dijie"])
OLD_AFTER = [tuple(lexicon.canon_tokens(x)) for x in ("ki jagah", "ke badle", "की जगह", "के बदले")]
OLD_AFTER_ONE = _cs("ऐवजी")      # "<old> ki jagah <new>"
SAME_AS_LAST = phrase_set(["pichhli baar jitna", "pichli baar jitna", "pichhli baar jitne", "pichhli baar wala", "same as last time", "same as last", "same as before",
                           "pehle jaisa", "pehle jitna", "last time jitna", "same quantity", "utna hi", "utne hi", "same order", "पिछली बार जितना", "पिछली बार जितने",
                           "पहले जैसा", "पहले जितना", "उतना ही", "उतने ही", "wahi quantity", "same as usual", "the usual", "repeat order",
                           "मागच्या वेळेसारखे", "मागच्या वेळेसारखं", "मागच्या वेळेइतके", "तेवढेच", "तेवढंच",
                           "मागच्या वेळेसारखेच", "मागच्या वेळेसारखंच", "मागच्या वेळेप्रमाणे", "मागच्या वेळेप्रमाणेच", "मागच्यासारखे", "मागच्या वेळी इतके", "मागच्या वेळी जेवढे"])
MORE_THAN_LAST = phrase_set(["pichhli baar se zyada", "pichli baar se zyada", "pichhli baar se thoda zyada", "se thoda zyada", "more than last", "few more than last",
                             "little more than last", "bit more than last", "last time se zyada", "पिछली बार से ज्यादा", "पिछली बार से थोड़ा ज्यादा", "se zyada", "से ज्यादा",
                             "pehle se zyada", "पहले से ज्यादा", "मागच्या वेळेपेक्षा जास्त", "पेक्षा जास्त", "थोडे जास्त", "थोडं जास्त"])
VAGUE = phrase_set(["thoda", "thode", "thodi", "थोड़ा", "थोड़े", "थोड़ी", "kuch", "कुछ", "few", "a few", "some", "several", "couple", "thoda sa", "thoda bahut", "थोडे", "थोडं", "थोडेसे"])
INCREMENT = phrase_set(["more", "extra", "additional", "aur bhi", "zyada", "jyada", "ज्यादा", "badha do", "badha", "बढ़ा", "मोर", "एक्स्ट्रा", "आणखी", "जास्त", "वाढवा"])

_HINGLISH = _cs("hai", "hain", "nahi", "nahin", "haan", "kya", "ka", "ke", "ki", "ko", "mein", "se", "aur", "bhi", "kar", "karo", "dijiye", "chahiye", "wala", "wali", "bhej",
                "dena", "abhi", "baad", "thoda", "kitna", "kitne", "mujhe", "aap", "hum", "yeh", "woh", "toh", "bas", "theek", "accha", "ji", "boliye", "bataiye", "pichhli",
                "baar", "kam", "zyada", "khatam", "maal", "dukaan", "rupaye", "lekin", "mat", "gaya", "raha", "rahi", "hoon", "tha", "kal", "aaj", "shaam", "subah", "baje",
                "karna", "kijiye", "de", "bhejo", "jagah", "phir", "dobara", "kuch", "wahi", "utna")
_ENGLISH = _cs("the", "is", "are", "please", "i", "want", "need", "it", "of", "and", "make", "instead", "give", "me", "send", "can", "you", "not", "that", "this", "what",
               "how", "much", "yes", "okay", "actually", "would", "like", "have", "we", "my", "your", "for", "with", "in", "on", "at", "from", "speak", "talk", "again", "will",
               "was", "were", "am", "place", "pieces", "boxes", "right", "now", "later", "after", "tomorrow", "today", "evening", "morning", "wrong", "last", "time", "any",
               "some", "more", "than", "just", "only", "all", "nothing", "else", "dont", "interested", "person", "someone", "arrived", "quantity", "which", "there", "an", "a",
               "ive", "im", "its", "thats", "they", "them", "running", "stocked", "about", "but", "also", "then", "sure", "thanks", "thank")
_ENGLISH_IN_DEVANAGARI = {"आई", "वांट", "प्लीज", "प्लीज़", "यस", "ओके", "मेक", "इट", "इंस्टेड", "ऑफ", "पीसेस", "एक्चुअली", "कैन", "यू", "स्पीक", "इन", "इंग्लिश", "द", "प्लेस", "मी",
                          "आफ्टर", "लेटर", "टुमॉरो", "थैंक", "गिव", "सेंड", "नीड", "टेन", "फिफ्टीन", "ट्वेंटी", "फाइव", "टू", "थ्री", "फोर", "सिक्स", "बॉक्सेस", "रॉन्ग", "लास्ट", "टाइम",
                          "नॉट", "इंटरेस्टेड", "डोंट", "हाउ", "मच", "व्हाट", "इज", "दैट्स", "ऑल", "एंड", "विल", "नाउ"}

_KNOWN = set(NUM_WORDS) | set(MEASURES) | set(COUNT_UNITS) | CONJ | SMALL | LARGE | _HINGLISH | _ENGLISH | HUNDRED | THOUSAND | HALF
for _phrases in list(PH.values()) + [ORDER_VERBS, CHANGE, SET_VERBS, SAME_AS_LAST, MORE_THAN_LAST, VAGUE, INCREMENT, SWITCH_EN, SWITCH_HI,
                                     lexicon.STRONG_YES, lexicon.WEAK_YES, lexicon.NEGATION, lexicon.HEDGE]:
    for _p in _phrases:
        _KNOWN |= set(_p)
_FUZZY_KEYS = [k for k in KW_ALIAS if len(k) >= 4]

_DAY = {**{k: 0 for k in _cs("aaj", "आज", "today", "टुडे")}, **{k: 1 for k in _cs("kal", "कल", "tomorrow", "टुमॉरो", "उद्या")}, **{k: 2 for k in _cs("parso", "परसों", "परवा")}}
_PART = {**{k: 10 for k in _cs("subah", "सुबह", "morning", "मॉर्निंग", "सकाळी")}, **{k: 14 for k in _cs("dopahar", "दोपहर", "afternoon", "दुपारी")},
         **{k: 17 for k in _cs("shaam", "sham", "शाम", "evening", "इवनिंग", "संध्याकाळी")}, **{k: 20 for k in _cs("raat", "रात", "night", "रात्री")}}
_OCLOCK = _cs("baje", "bje", "बजे", "oclock", "o'clock", "pm", "am", "पीएम", "एएम", "वाजता", "वाजल्यानंतर", "वाजलान", "वाजल्यावर", "वाजेपर्यंत")
_HOURS = _cs("ghante", "ghanta", "घंटे", "घंटा", "hour", "hours", "hr", "hrs")
_MINUTES = _cs("minute", "minutes", "min", "mins", "मिनट")
_AFTER = _cs("after", "baad", "बाद", "आफ्टर", "नंतर")


def _fuzzy_keyword(token: str, vocabulary: set[str]) -> str | None:
    if len(token) < 5 or token in _KNOWN or token.isdigit():
        return None
    best = difflib.get_close_matches(token, _FUZZY_KEYS, n=1, cutoff=0.84)
    if best and KW_ALIAS[best[0]] in vocabulary | {"setwet"}:
        return KW_ALIAS[best[0]]
    return None


def _split_glued(token: str, words: dict[str, int] | None = None) -> tuple[int, str, str] | None:
    if token in _KNOWN or len(token) < 4:
        return None
    for word, value in (words or _num_words()).items():
        if len(word) >= 2 and token.startswith(word):
            rest = token[len(word):]
            if rest in COUNT_UNITS:
                return value, "CNT", COUNT_UNITS[rest]
            if rest in MEASURES:
                return value, "MEAS", MEASURES[rest]
    return None


def _number_value(pairs: list[tuple[str, str]], i: int, marathi: bool) -> int | None:
    """Value of a single spoken or written whole number at position i, if there is one."""
    if i >= len(pairs):
        return None
    r, c = pairs[i]
    if c.isdigit():
        return int(c)
    if not marathi and r in HI_RAW_NUM:
        return HI_RAW_NUM[r]
    if marathi and r in MR_RAW_NUM:
        return MR_RAW_NUM[r]
    return _num_words().get(c)


def _mixed_number(pairs: list[tuple[str, str]], i: int, marathi: bool) -> tuple[float, int] | None:
    """A quantity with a fraction, built from its parts, and how many tokens it used. Only in front of a unit.

    "half a dozen" (0.5), "one and a half dozen" (1.5), "dedh darjan" (1.5), "dhai" (2.5), "sawa" (1.25), "pauna" (0.75),
    "saadhe teen" (3.5), "sawa do" (2.25), "paune do" (1.75). The caller multiplies by the unit and checks the result
    is a whole number of sellable units.
    """
    n = len(pairs)
    raw = lambda k: pairs[k][0].lower() if k < n else ""                     # noqa: E731
    key = lambda k: pairs[k][1] if k < n else ""                             # noqa: E731
    unit_at = lambda k: key(k) in COUNT_UNITS or key(k) in MEASURES          # noqa: E731
    r = raw(i)
    value: float | None = None
    used = 0
    whole = _number_value(pairs, i + 1, marathi)
    if r in _PLUS_HALF and whole is not None:
        value, used = whole + 0.5, 2
    elif r in _MINUS_QUARTER and whole is not None:
        value, used = whole - 0.25, 2
    elif r in _PLUS_QUARTER and whole is not None and unit_at(i + 2):
        value, used = whole + 0.25, 2
    elif r in _FRACTION_RAW:
        value, used = _FRACTION_RAW[r], 1
    elif key(i) in HALF and not (marathi and pairs[i][0] in MR_RAW_NUM):     # Marathi "दहा" (ten) shares its matching key with "आधा"
        value, used = 0.5, 1
    else:
        first = _number_value(pairs, i, marathi)
        if first is not None and raw(i + 1) in ("and", "aur", "और"):          # "one and a half", "2 and a half", "do aur aadha"
            k = i + 2 + (1 if raw(i + 2) in _ARTICLES else 0)
            if key(k) in HALF:
                value, used = first + 0.5, k + 1 - i
    if value is None:
        return None
    if raw(i + used) in _ARTICLES:                                           # "half a dozen", "one and a half a dozen"
        used += 1
    return (value, used) if unit_at(i + used) else None


def _typed(segment: str, vocabulary: set[str]) -> list[dict]:
    raw = lexicon.tokenize(segment)
    marathi = _LANG.get() == "mr"
    pairs = [(r, canon(r)) for r in raw if not (marathi and r in MR_PARTICLES)]
    pairs = [(r, c) for r, c in pairs if c]
    out: list[dict] = []
    i, n = 0, len(pairs)
    while i < n:
        r, c = pairs[i]
        nxt = pairs[i + 1][1] if i + 1 < n else ""
        prev = pairs[i - 1][1] if i else ""
        mixed = None if (c in FRACTION and (nxt in HUNDRED or nxt in THOUSAND)) else _mixed_number(pairs, i, marathi)
        if mixed is not None:                                                # a fraction in front of a unit: composed here, validated below
            value, used = mixed
            out.append({"k": "NUM", "v": value, "raw": " ".join(x for x, _ in pairs[i:i + used]), "frac": True})
            i += used
            continue
        if (c, nxt) in KW_MULTI:
            k = KW_MULTI[(c, nxt)]
            out.append({"k": "MEAS", "v": "ml", "raw": r} if k == "ml" else {"k": "KW", "v": k, "raw": r})
            i += 2
            continue
        if c.isdigit():
            out.append({"k": "NUM", "v": int(c), "raw": r, "digit": True})
        elif r in HI_RAW_NUM and not marathi:
            out.append({"k": "NUM", "v": HI_RAW_NUM[r], "raw": r})
        elif marathi and r in MR_RAW_NUM:
            out.append({"k": "NUM", "v": MR_RAW_NUM[r], "raw": r})
        elif c in FRACTION and (nxt in HUNDRED or nxt in THOUSAND):
            out.append({"k": "NUM", "v": int(FRACTION[c] * (100 if nxt in HUNDRED else 1000)), "raw": r, "thousand": nxt in THOUSAND})
            i += 2
            continue
        elif c in _num_words():
            numeric_position = (nxt in MEASURES or nxt in COUNT_UNITS or nxt in KW_ALIAS or nxt in HUNDRED or nxt in THOUSAND or nxt == "l"
                                or prev in _cs("ke", "ki", "के", "की", "wale", "vale") or n == 1 or nxt in _OCLOCK or nxt in _HOURS or nxt in _MINUTES)
            if c in AMBIGUOUS_NUM and not numeric_position:
                out.append({"k": "W", "v": c, "raw": r})
            else:
                out.append({"k": "NUM", "v": _num_words()[c], "raw": r})
        elif c in HUNDRED and out and out[-1]["k"] == "NUM" and out[-1]["v"] <= 9:
            out[-1]["v"] *= 100
            out[-1]["hundred"] = True
        elif c in THOUSAND and out and out[-1]["k"] == "NUM" and out[-1]["v"] <= 99 and not out[-1].get("thousand"):
            out[-1]["v"] *= 1000                           # "do hazaar", "two thousand": spoken amounts
            out[-1]["thousand"] = True
        elif c in MEASURES:
            out.append({"k": "MEAS", "v": MEASURES[c], "raw": r})
        elif c == "l" and out and out[-1]["k"] == "NUM":
            out.append({"k": "MEAS", "v": "l", "raw": r})
        elif c in COUNT_UNITS:
            out.append({"k": "CNT", "v": COUNT_UNITS[c], "raw": r})
        elif c in KW_ALIAS and KW_ALIAS[c] in vocabulary | {"setwet"}:
            out.append({"k": "KW", "v": KW_ALIAS[c], "raw": r})
        elif c in CONJ and out and (out[-1].get("hundred") or out[-1].get("thousand")) and (nxt in _num_words() or nxt.isdigit()) and c == canon("and"):
            pass                                             # "one hundred and twenty": the "and" is part of the number
        elif c in CONJ:
            out.append({"k": "CONJ", "v": c, "raw": r})
        elif nxt and len(c) <= 3 and nxt not in _KNOWN and c not in KW_ALIAS and nxt not in KW_ALIAS and _split_glued(c + nxt):
            value, kind, unit = _split_glued(c + nxt)     # recogniser cut the words in the wrong place: "दा स्पीस" for "दस पीस"
            out.append({"k": "NUM", "v": value, "raw": r})
            out.append({"k": kind, "v": unit, "raw": pairs[i + 1][0]})
            i += 2
            continue
        elif (fused := next((w for w in list(_FRACTION_RAW) + ["आधा", "आधे", "aadha", "adha", "half"] if r.lower().startswith(w) and canon(r[len(w):]) in COUNT_UNITS), None)):
            # recogniser ran a fraction and its unit together: "आधादर्जन", "डेढ़दर्जन"
            out.append({"k": "NUM", "v": _FRACTION_RAW.get(fused, 0.5), "raw": fused, "frac": True})
            out.append({"k": "CNT", "v": COUNT_UNITS[canon(r[len(fused):])], "raw": r[len(fused):]})
        else:
            glued = _split_glued(c)                       # recogniser ran a number and its unit together: "दस्पीस"
            fk = None if glued else _fuzzy_keyword(c, vocabulary)
            if glued:
                out.append({"k": "NUM", "v": glued[0], "raw": r})
                out.append({"k": glued[1], "v": glued[2], "raw": r})
            else:
                out.append({"k": "KW", "v": fk, "raw": r, "fuzzy": True} if fk else {"k": "W", "v": c, "raw": r, "unknown": c not in _KNOWN and len(c) >= 3})
        i += 1
    # English tens + units: "twenty five"
    merged: list[dict] = []
    for t in out:
        if (t["k"] == "NUM" and merged and merged[-1]["k"] == "NUM" and not t.get("digit") and not merged[-1].get("digit")
                and merged[-1]["v"] in (20, 30, 40, 50, 60, 70, 80, 90) and 1 <= t["v"] <= 9):
            merged[-1]["v"] += t["v"]
        elif (t["k"] == "NUM" and merged and merged[-1].get("thousand") and merged[-1]["v"] % 1000 == 0 and not t.get("digit")
              and not t.get("thousand") and 100 <= t["v"] <= 900 and t["v"] % 100 == 0):
            merged[-1]["v"] += t["v"]                      # "do hazaar paanch sau" = 2500
            merged[-1]["hundred"] = True
        elif (t["k"] == "NUM" and merged and merged[-1]["k"] == "NUM" and merged[-1].get("hundred") and merged[-1]["v"] % 100 == 0
              and not t.get("digit") and not t.get("hundred") and not t.get("thousand") and 1 <= t["v"] <= 99):
            merged[-1]["v"] += t["v"]                      # "ek sau bees" = 120, "one hundred twenty"
        else:
            merged.append(t)
    # number + measure -> PACK ; number + count unit -> QTY
    final: list[dict] = []
    for t in merged:
        last = final[-1] if final else None
        if t["k"] == "MEAS" and last and last["k"] == "NUM":
            value = last["v"] * (1000 if t["v"] in ("l", "kg") else 1)
            final[-1] = {"k": "PACK", "v": (int(value), "ml" if t["v"] in ("ml", "l") else "g"), "raw": f"{last['raw']} {t['raw']}"}
        elif t["k"] == "CNT" and last and last["k"] == "NUM":
            # Convert to sellable units. The result must be a whole number: "half a dozen" = 6, "half a piece" is not an order.
            units = last["v"] * (12 if t["v"] == "dozen" else 1)
            if float(units).is_integer() and units > 0:
                final[-1] = {"k": "QTY", "v": int(units), "unit": t["v"], "raw": f"{last['raw']} {t['raw']}"}
            else:
                final[-1] = {"k": "QTY", "v": None, "unit": t["v"], "raw": f"{last['raw']} {t['raw']}", "invalid": "fractional"}
        elif t["k"] == "CNT" and t["v"] == "dozen":
            if last and last["k"] == "W" and last.get("unknown"):
                # "<word we do not know> dozen": it may be a multiplier the recogniser garbled ("देड़ दर्जन"). Twelve would be a guess.
                final.append({"k": "QTY", "v": None, "unit": "dozen", "raw": f"{last['raw']} {t['raw']}", "invalid": "unclear"})
            else:
                final.append({"k": "QTY", "v": 12, "unit": "dozen", "raw": t["raw"]})
        else:
            final.append(t)
    for t in final:
        if t["k"] == "NUM" and not float(t["v"]).is_integer():
            t["k"], t["unknown"] = "W", False
    return final


def _mark_old_numbers(tokens: list[dict]) -> None:
    """Mark the quantity the retailer is rejecting or replacing, so it is never read as the wanted quantity.

    "X ki jagah Y", "Y instead of X", "X nahi, Y", "Y, X nahi", "not (a) X", "from X to Y".
    """
    neg = _cs("nahi", "nahin", "नहीं", "नही")              # Hindi order: the "no" follows what it rejects. English "not" precedes it.
    article = {canon(a) for a in _ARTICLES} | {canon("the")}
    is_num = lambda t: t["k"] in ("NUM", "QTY")                              # noqa: E731
    word = lambda k: tokens[k]["v"] if 0 <= k < len(tokens) and tokens[k]["k"] in ("W", "CONJ") else None      # noqa: E731

    def number_before_without_product(i: int) -> bool:
        for t in reversed(tokens[:i]):
            if t["k"] == "KW":
                return False
            if is_num(t):
                return True
        return False

    for i, t in enumerate(tokens):
        if not is_num(t):
            continue
        after = [word(i + 1), word(i + 2)]
        if tuple(after) in OLD_AFTER or after[0] in OLD_AFTER_ONE:
            t["old"] = True
        if after[0] in neg and (t["k"] == "QTY" or any(is_num(x) for x in tokens[i + 1:]) or number_before_without_product(i)):
            # "ek darjan nahi, chhe piece" / "chhe piece, ek darjan nahi". A quantity with a unit that is directly negated is
            # rejected even when the replacement was not understood: then there is no quantity and the assistant asks.
            t["old"] = True
        k = i - 1
        if word(k) in article:
            k -= 1
        if word(k) == canon("of") and word(k - 1) == canon("instead"):
            t["old"] = True
        if word(k) == canon("not") and any(is_num(x) for j, x in enumerate(tokens) if j != i):
            t["old"] = True                                                  # "six pieces, not a dozen" / "not a dozen, six pieces"
        if word(k) == canon("from") and any(word(j) == canon("to") and any(is_num(x) for x in tokens[j + 1:j + 4]) for j in range(i + 1, len(tokens))):
            t["old"] = True                                                  # "from one dozen to half a dozen"


def _split_clauses(tokens: list[dict]) -> list[list[dict]]:
    clauses, cur = [], []
    for t in tokens:
        if t["k"] == "CONJ":
            if cur:
                clauses.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        clauses.append(cur)
    return clauses


def _mark_amount(text: str, tokens: list[dict], canon_toks: list[str]) -> tuple[int | None, str | None]:
    """Find a stated budget ("under ₹2,000", "2000 ke andar", "budget 2000") and flag its number so it is never a quantity."""
    money = [int((m.group(1) or m.group(2)).replace(",", "")) for m in _MONEY_RE.finditer(text.translate(lexicon._DEV_DIGITS))]
    strict, soft, word = contains(canon_toks, BUDGET_STRICT), contains(canon_toks, BUDGET_SOFT), contains(canon_toks, PH["budget"])
    bare = [t for t in tokens if t["k"] == "NUM" and t["v"] >= 100 and not t.get("old")]
    if not bare or not (word or ((strict or soft) and (money or True))):
        return None, None
    if not (word or money or strict or soft):
        return None, None
    chosen = next((t for t in bare if t["v"] in money), None) or (bare[-1] if (word or strict or soft) else None)
    if chosen is None:
        return None, None
    chosen["amount"] = True
    return chosen["v"] * 100, ("strict" if strict else ("preference" if soft else None))


def _clause_role(clause: list[dict], complaint_ctx: bool) -> str:
    """What is the retailer doing in this clause? Decides whether its numbers may touch the basket."""
    words = [t["v"] for t in clause if t["k"] in ("W", "CONJ")]
    has_kw = any(t["k"] == "KW" for t in clause)
    has_qty = any(t["k"] in ("QTY", "NUM") and not t.get("old") and not t.get("amount") for t in clause)
    if contains(words, PH["remove_item"]) or (has_kw and (contains(words, PH["not_interested"]) or contains(words, PH["cancel_order"]))):
        return "remove"
    if contains(words, PH["ask_price"]):
        return "price"
    if contains(words, PH["ask_stock"]):
        return "stock"
    if contains(words, PH["complaint"]) or (complaint_ctx and not has_kw and not contains(words, ORDER_VERBS)):
        return "complaint"
    if contains(words, PH["shelf_low"]) and not has_qty:
        return "need"
    return "order"


def _mentions(clause: list[dict], inherited: list[str], seg_canon: list[str], role: str = "order") -> list[ItemMention]:
    kws = list(dict.fromkeys(t["v"] for t in clause if t["k"] == "KW"))
    packs = [t["v"] for t in clause if t["k"] == "PACK"]
    qtys = [t for t in clause if t["k"] == "QTY" and not t.get("old") and not t.get("amount")]
    issue = None
    if any(t.get("invalid") for t in qtys):
        issue = next(t["invalid"] for t in qtys if t.get("invalid"))      # "half a piece" (fractional) or "<unknown word> dozen" (unclear)
    elif len({t["v"] for t in qtys}) > 1 and len([t for t in clause if t["k"] == "PACK"]) <= 1:
        issue = "conflict"                                # "six pieces a dozen": two different quantities for one product
    bare = [t["v"] for t in clause if t["k"] == "NUM" and not t.get("old") and not t.get("amount")]
    words = [t["v"] for t in clause if t["k"] == "W"]
    relative = None
    if contains(seg_canon, SAME_AS_LAST):
        relative = "same_as_last"
    elif contains(seg_canon, MORE_THAN_LAST):
        relative = "more_than_last"
    elif contains(words, VAGUE) and not qtys and not bare and not contains(seg_canon, PH["shelf_low"]):
        relative = "vague"
    if any(t.get("amount") for t in clause):
        relative = None                                  # "2000 se zyada nahi" is a budget, not "more than last time"
    size = "small" if any(w in SMALL for w in words) else ("large" if any(w in LARGE for w in words) else None)
    orphan_unit = next((t["v"] for t in clause if t["k"] == "CNT"), None)
    if not (kws or packs or qtys or (relative in ("same_as_last", "more_than_last")) or (size and inherited) or orphan_unit):
        return []
    raw = " ".join(t["raw"] for t in clause)
    increment = contains(words, INCREMENT) and bool(qtys or bare)
    keywords = kws or list(inherited)
    out: list[ItemMention] = []
    if issue:                                            # never guess: the dialogue asks for the quantity
        out.append(ItemMention(keywords=keywords, pack=packs[0] if packs else None, quantity=None, numbers=[], quantity_issue=issue, role=role, raw=raw))
    elif len(packs) <= 1:
        q = qtys[0] if qtys else None
        out.append(ItemMention(keywords=keywords, pack=packs[0] if packs else None, quantity=q["v"] if q else None, numbers=bare,
                               unit=(q["unit"] if q else orphan_unit), relative=relative, size_word=size, increment=increment, role=role, raw=raw))
    else:                                            # "500 ml ke 15, 200 ml ke 10" without a conjunction
        nums = [q["v"] for q in qtys] + bare
        for i, pk in enumerate(packs):
            out.append(ItemMention(keywords=keywords, pack=pk, numbers=[nums[i]] if i < len(nums) else [], unit=qtys[0]["unit"] if qtys else None, role=role, raw=raw))
    return out


def _parse_time(text: str, canon_toks: list[str], typed: list[dict], now: datetime) -> TimeMention | None:
    day = next((_DAY[c] for c in canon_toks if c in _DAY), None)
    part = next((_PART[c] for c in canon_toks if c in _PART), None)
    m = re.search(r"\b(\d{1,2})[:.](\d{2})\b", text)
    hour = minute = None
    explicit = False
    nums = [(i, t) for i, t in enumerate(typed) if t["k"] in ("NUM", "QTY")]
    for i, t in nums:                                           # relative: "2 ghante baad", "in 30 minutes"
        nxt = typed[i + 1] if i + 1 < len(typed) else None
        if nxt and nxt["k"] == "W" and nxt["v"] in _HOURS and t["v"] <= 12:
            return TimeMention(at=(now + timedelta(hours=t["v"])).replace(second=0, microsecond=0), explicit_clock=True, raw=text)
        if nxt and nxt["k"] == "W" and nxt["v"] in _MINUTES and t["v"] <= 180:
            return TimeMention(at=(now + timedelta(minutes=t["v"])).replace(second=0, microsecond=0), explicit_clock=True, raw=text)
    if m and int(m.group(1)) <= 23 and int(m.group(2)) <= 59:
        hour, minute, explicit = int(m.group(1)), int(m.group(2)), True
    else:
        for i, t in nums:
            nxt = typed[i + 1]["v"] if i + 1 < len(typed) and typed[i + 1]["k"] == "W" else ""
            prv = typed[i - 1]["v"] if i and typed[i - 1]["k"] == "W" else ""
            if t["k"] == "NUM" and 1 <= t["v"] <= 12 and (nxt in _OCLOCK or prv in _AFTER or prv in _cs("at", "by", "around", "before")):
                hour, minute, explicit = t["v"], 0, True
                if nxt == canon("am"):
                    part = part or 10
                if nxt == canon("pm"):
                    part = part or 17
                break
    if hour is None and part is None and day is None:
        return None
    if hour is None:
        if part is None:
            return TimeMention(at=None, explicit_clock=False, raw=text)      # only a day was said: ask for a time
        hour, minute = part, 0
    else:
        if hour <= 12:
            if part is not None and part >= 14 and hour < 12:
                hour += 12
            elif part is None and 1 <= hour <= 8:
                hour += 12                                                  # shop hours: "5 baje" means 5 pm
    at = now.replace(hour=hour % 24, minute=minute or 0, second=0, microsecond=0) + timedelta(days=day or 0)
    if day is None and at <= now:
        at += timedelta(days=1)
    return TimeMention(at=at, explicit_clock=explicit, raw=text)


_MR_MARKERS = {"आहे", "आहेत", "नको", "करा", "द्या", "पाहिजे", "हवे", "हवा", "हवी", "हवंय", "आणि", "मला", "काय", "किती", "झालं", "होय", "बोला", "सांगा", "आता", "नंतर", "उद्या",
               "मध्ये", "आपण", "तुम्ही", "नाही", "वाजता", "पाठवा", "घ्या", "एवढंच", "एवढेच", "मागच्या", "वेळी", "पुन्हा", "नका", "होती", "होते", "आली", "मराठी", "मराठीत", "हो", "ऐवजी", "चे", "चा", "ची"}
_HI_MARKERS = {"है", "हैं", "नहीं", "चाहिए", "दीजिए", "दीजिये", "करो", "कीजिए", "कीजिये", "और", "मुझे", "क्या", "कितना", "कितने", "अभी", "बाद", "हूँ", "हूं", "भेज", "देना",
               "था", "थे", "थी", "हाँ", "हां", "बोलिए", "बताइए", "पिछली", "ठीक", "वाला", "वाली", "हिंदी", "यही", "इतना", "मत", "करना", "में", "रहने"}
# Particles the recogniser also produces when it splits Marathi words ("का" is a Marathi question word too): half weight.
_HI_WEAK = {"का", "की", "के", "को", "दो", "जी", "बार", "ही", "कर"}
_MR_SUFFIXES = ("चा", "ची", "चे", "मध्ये", "शी", "साठी", "पेक्षा", "नंतर")


def detect_language(text: str, canon_toks: list[str], session_language: str = "hi") -> str:
    raw = lexicon.tokenize(text)
    if lexicon.has_devanagari(text):
        dev = [t for t in raw if lexicon.has_devanagari(t)]
        loan = sum(1 for t in dev if t in _ENGLISH_IN_DEVANAGARI)
        if len(dev) >= 3 and loan / len(dev) >= 0.5:
            return "en"
        words = set(dev)                                   # the recogniser sometimes repeats a phrase; count each word once
        mr = sum(1 for t in words if t in _MR_MARKERS) + 0.5 * sum(1 for t in words if len(t) > 3 and t.endswith(_MR_SUFFIXES) and t not in _HI_MARKERS)
        strong_hi = sum(1 for t in words if t in _HI_MARKERS)
        hi = strong_hi + 0.5 * sum(1 for t in words if t in _HI_WEAK)
        # Leaving the call's current language needs two points of evidence, at least one of them a full word rather
        # than a particle, so one misheard word cannot flip Hindi <-> Marathi.
        if mr > hi and (session_language == "mr" or mr >= 2):
            return "mr"
        if hi > mr and (session_language != "mr" or (hi >= 2 and strong_hi >= 1)):
            return "hi"
        return session_language if session_language in ("hi", "mr") else "hi"      # no marker either way: keep the call's language
    hing = sum(1 for c in canon_toks if c in _HINGLISH)
    eng = sum(1 for c in canon_toks if c in _ENGLISH)
    if hing > eng and hing >= 1:
        return "hinglish"
    if eng >= 2 and hing == 0:
        return "en"
    if eng > hing and eng >= 3:
        return "en"
    return "unknown"


class RuleNLU:
    name = "rules"

    def parse(self, text: str, now: datetime, vocabulary: set[str], context: dict | None = None) -> ParsedTurn:
        text = (text or "").strip()
        canon_toks = lexicon.canon_tokens(text)
        session_language = (context or {}).get("language") or "hi"
        detected = detect_language(text, canon_toks, session_language)
        lang = "mr" if detected == "mr" else "hi"            # Marathi-only vocabulary applies only to Marathi turns
        _LANG.set(lang)
        turn = ParsedTurn(text=text, parser=self.name, language=detected, yes=lexicon.affirmation_strength(text, lang))
        if not canon_toks:
            return turn
        all_typed: list[dict] = []
        inherited: list[str] = []
        normalised = re.sub(r"(\d),(\d{3})\b", r"\1\2", text.translate(lexicon._DEV_DIGITS))      # "2,000" is one number, not two clauses
        segments = [(seg, _typed(seg, vocabulary)) for seg in re.split(r"[,;!?\n।]|\.(?!\d)", normalised) if seg.strip()]
        for _, typed in segments:
            all_typed.extend(typed)
        _mark_old_numbers(all_typed)                                     # across commas: "10 piece nahi, 10 box"
        turn.amount_paise, turn.budget_kind = _mark_amount(text, all_typed, canon_toks)
        turn.budget_clear = contains(canon_toks, BUDGET_CLEAR)
        complaint_ctx = False
        for segment, typed in segments:
            seg_canon = lexicon.canon_tokens(segment)
            for clause in _split_clauses(typed):
                role = _clause_role(clause, complaint_ctx)
                if role == "complaint":                                  # numbers inside a complaint never touch the basket
                    complaint_ctx = True
                    for t in clause:
                        t["cx"] = True
                found = _mentions(clause, inherited, seg_canon, role)
                if not found and turn.items and contains([t["v"] for t in clause if t["k"] == "W"], INCREMENT):
                    turn.items[-1].increment = True                      # "... 10 piece aur badha do"
                for mention in found:
                    prev = turn.items[-1] if turn.items else None
                    only_qty = mention.quantity is not None and not mention.pack and not mention.relative and mention.keywords == (prev.keywords if prev else [])
                    if prev is not None and only_qty and prev.role == mention.role and prev.quantity is None and not prev.numbers and not any(t["k"] == "KW" for t in clause):
                        prev.quantity, prev.unit = mention.quantity, mention.unit          # "1 litre wala, 10 pack" is one item
                        continue
                    turn.items.append(mention)
                    inherited = mention.keywords or inherited
        turn.unknown_tokens = sum(1 for t in all_typed if t.get("unknown"))
        live = [t for t in all_typed if not t.get("cx") and not t.get("amount")]
        turn.numbers = [t["v"] for t in live if t["k"] in ("NUM", "QTY") and not t.get("old") and t["v"] is not None]
        turn.old_quantity = next((t["v"] for t in live if t.get("old") and t["v"] is not None), None)
        turn.ordinal = next((n for n, phrases in ORDINALS.items() if contains(canon_toks, phrases)), None)
        turn.packs = [t["v"] for t in all_typed if t["k"] == "PACK"]

        intents: list[str] = [name for name, phrases in PH.items() if contains(canon_toks, phrases)]
        turn.time = _parse_time(text, canon_toks, all_typed, now)

        # A time or "later" next to "don't call" means "not now", not an opt-out.
        if "opt_out" in intents and (turn.time is not None or contains(canon_toks, phrase_set(["abhi", "अभी", "right now", "now", "baad mein", "later"]))):
            intents.remove("opt_out")
            intents.append("busy")
        if turn.time is not None and ("busy" in intents or "callback_request" in intents or contains(canon_toks, phrase_set(["call", "कॉल", "phone", "फोन"]))):
            intents.append("callback_request")
        if "wrong_person" in intents and "complaint" in intents:
            intents.remove("complaint")
        if "competitor_signal" in intents and "discount_request" in intents:
            intents.remove("discount_request")          # reporting a rival's scheme is market insight, not a discount ask
        if "shelf_ok" in intents and ("ask_stock" in intents or "?" in text and turn.items):
            intents.remove("shelf_ok")
        if "shelf_ok" in intents and "shelf_low" in intents:
            intents.remove("shelf_ok")
        if "ask_stock" in intents and not turn.items:
            intents.remove("ask_stock")
        removing = [i for i in turn.items if i.role == "remove" and i.keywords]
        if "remove_item" in intents and not turn.items:
            intents.remove("remove_item")
        if removing:                                     # "Saffola nahi chahiye" names a product: it is a removal, not a decline
            intents = [i for i in intents if i not in ("not_interested", "cancel_order")]
            if "remove_item" not in intents:
                intents.append("remove_item")
        elif "remove_item" in intents and not any(i.role == "remove" for i in turn.items):
            intents.remove("remove_item")
        if turn.amount_paise is not None or turn.budget_clear:
            if "budget" not in intents:
                intents.append("budget")
        elif "budget" in intents:
            intents.remove("budget")
        if "done" in intents and (turn.items and any(i.quantity or i.numbers or i.pack for i in turn.items)):
            pass                                        # "bas 10 piece" still orders; the dialogue handles both

        has_number = bool(turn.numbers)
        live_words = [t["v"] for t in live if t["k"] == "W"]
        change = contains(live_words, CHANGE) or any(t.get("old") for t in live)
        set_verb = contains(canon_toks, SET_VERBS) or (lang == "mr" and contains(canon_toks, MR_SET_VERBS))
        if has_number and (change or turn.ordinal is not None or (set_verb and not any(i.keywords or i.pack for i in turn.orders))):
            intents.append("change_quantity")
            turn.new_quantity = turn.numbers[-1]
        orders = turn.orders
        orderish = any(i.quantity or i.numbers or i.pack or i.relative or i.size_word for i in orders) or (bool(orders) and contains(live_words, ORDER_VERBS))
        if "ask_catalogue" in intents and not any(i.quantity or i.numbers for i in orders):
            orderish = False                            # "which packs of Parachute are there?" is a question, not an order
        if orderish and not (set(intents) & {"wrong_person", "opt_out"}):
            intents.append("order_items")
        if contains(canon_toks, SWITCH_MR):
            intents.append("switch_language")
            turn.switch_to = "mr"
        elif contains(canon_toks, SWITCH_EN) and not contains(canon_toks, SWITCH_HI):
            intents.append("switch_language")
            turn.switch_to = "en"
        elif contains(canon_toks, SWITCH_HI):
            intents.append("switch_language")
            turn.switch_to = "hi"
        turn.intents = list(dict.fromkeys(intents))     # type: ignore[assignment]
        return turn
