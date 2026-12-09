"""Shared text normalisation and the deterministic affirmation check used by the order-confirmation gate.

The confirmation gate lives here (not in a parser) on purpose: whichever NLU is plugged in, the backend re-reads the
retailer's persisted words and decides for itself whether they were a clear "yes".
"""
from __future__ import annotations

import difflib
import re
import unicodedata

_CONS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
         "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
         "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
         "ष": "sh", "स": "s", "ह": "h", "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "d", "ढ़": "dh", "फ़": "f", "ळ": "l"}
_VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
           "ऋ": "ri", "ऑ": "o", "ऍ": "e", "ॲ": "e"}
_MATRAS = {"ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ृ": "ri",
           "ॉ": "o", "ॅ": "e"}
_NUKTA = {"क": "q", "ख": "kh", "ग": "g", "ज": "z", "ड": "d", "ढ": "dh", "फ": "f"}
_DEV_DIGITS = {ord(c): str(i) for i, c in enumerate("०१२३४५६७८९")}
DEVANAGARI_RE = re.compile(r"[ऀ-ॿ]")


def has_devanagari(text: str) -> bool:
    return bool(DEVANAGARI_RE.search(text))


def transliterate(word: str) -> str:
    """Rough Devanagari -> Latin. Good enough for keyword matching after `canon`; not a display transliteration."""
    word = unicodedata.normalize("NFC", word)
    out: list[str] = []
    i, n = 0, len(word)
    while i < n:
        ch = word[i]
        nxt = word[i + 1] if i + 1 < n else ""
        if ch in _CONS:
            base = _CONS[ch]
            if nxt == "़":
                base = _NUKTA.get(ch, base)
                i += 1
                nxt = word[i + 1] if i + 1 < n else ""
            out.append(base)
            if nxt in _MATRAS:
                out.append(_MATRAS[nxt])
                i += 1
            elif nxt == "्":
                i += 1
            else:
                out.append("a")
        elif ch in _VOWELS:
            out.append(_VOWELS[ch])
        elif ch in ("ं", "ँ"):
            out.append("n")
        elif ch == "ः":
            out.append("h")
        elif ch in _MATRAS:
            out.append(_MATRAS[ch])
        elif ch.isascii():
            out.append(ch.lower())
        i += 1
    return "".join(out)


def canon(token: str) -> str:
    """Canonical matching key shared by Devanagari and romanised spellings (schwa- and spelling-insensitive)."""
    t = transliterate(token) if has_devanagari(token) else token.lower()
    t = re.sub(r"[^a-z0-9]", "", t)
    if not t or t.isdigit():
        return t
    t = t.replace("x", "ks").replace("chh", "ch").replace("ph", "f").replace("w", "v").replace("z", "j").replace("q", "k").replace("ck", "k")
    t = t.replace("ee", "i").replace("oo", "u").replace("ai", "e").replace("ou", "au")
    t = re.sub(r"(.)\1+", r"\1", t)
    stripped = t.replace("a", "")
    return stripped or t


def tokenize(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text).translate(_DEV_DIGITS)
    text = re.sub(r"(\d)[,](\d{3})", r"\1\2", text)
    text = re.sub(r"(\d)\s*(ml|ML|Ml|gm|g|kg|KG|l|L|ltr|litre|liter)\b", r"\1 \2", text)
    text = re.sub(r"([a-zA-Zऀ-ॿ])(\d)", r"\1 \2", text)
    text = re.sub(r"(\d)([a-zA-Zऀ-ॿ])", r"\1 \2", text)
    return re.findall(r"[ऀ-ॿ]+|[a-zA-Z']+|\d+", text)


def canon_tokens(text: str) -> list[str]:
    return [c for c in (canon(t) for t in tokenize(text)) if c]


def phrase_set(phrases: list[str]) -> set[tuple[str, ...]]:
    return {tuple(canon_tokens(p)) for p in phrases if canon_tokens(p)}


def find_phrases(tokens: list[str], phrases: set[tuple[str, ...]]) -> list[tuple[int, int]]:
    """Return (start, end) spans of any phrase occurrence in the canonical token list."""
    hits = []
    for phrase in phrases:
        k = len(phrase)
        for i in range(len(tokens) - k + 1):
            if tuple(tokens[i:i + k]) == phrase:
                hits.append((i, i + k))
    return hits


def contains(tokens: list[str], phrases: set[tuple[str, ...]]) -> bool:
    return bool(find_phrases(tokens, phrases))


# --- Confirmation vocabulary ---------------------------------------------------------------------------------------
STRONG_YES = phrase_set([
    "haan", "han", "ha", "haa", "haanji", "haji", "ji haan", "हाँ", "हां", "हाजी", "हांजी", "हाँजी", "जी हाँ", "जी हां", "yes", "yeah", "yep", "yup", "sure", "bilkul", "बिल्कुल",
    "zaroor", "confirm", "confirmed", "कन्फर्म", "कंफर्म", "kar do", "kar dijiye", "kar dijie", "kar dena", "kardo", "कर दो", "कर दीजिए",
    "कर दीजे", "place it", "place the order", "book kar do", "sahi hai", "सही है", "correct",
    "go ahead", "please do", "do it", "bhej do", "bhej dijiye", "भेज दो", "भेज दीजिए", "done",
])
WEAK_YES = phrase_set([
    "ok", "okay", "ओके", "theek hai", "thik hai", "ठीक है", "achha", "accha", "acha", "अच्छा", "hmm", "hm", "hmmm", "हम्म",
    "dekhte hain", "dekhta hoon", "shayad", "शायद", "maybe", "perhaps", "let me think", "sochta hoon", "soch ke batata", "pata nahi",
    "i guess", "chalo", "chalega",
])
NEGATION = phrase_set([
    "nahi", "nahin", "nhi", "nai", "nahee", "नहीं", "नही", "na", "ना", "no", "nope", "not", "mat", "मत", "don't", "dont", "do not",
    "cancel", "कैंसल", "rehne do", "rahne do", "रहने दो", "ruko", "रुको", "ek minute", "hold on", "abhi nahi",
])
HEDGE = phrase_set(["lekin", "लेकिन", "par", "magar", "but", "pehle", "पहले", "first", "badal", "change", "instead", "ki jagah", "की जगह", "jagah"])
# Words that signal an edit or a new request rather than a plain yes.
EDIT_MARKERS = phrase_set(["zyada", "jyada", "ज्यादा", "kam", "कम", "thoda", "थोड़ा", "aur", "और", "more", "less", "extra", "add", "hata", "हटा", "remove", "piece", "pieces",
                           "पीस", "box", "boxes", "बॉक्स", "litre", "liter", "लीटर", "ml", "pack", "पैक", "dozen", "दर्जन", "pichhli", "पिछली", "last time", "same", "also", "bhi", "भी"])


# Marathi vocabulary is applied only when the session language is Marathi ("हो" is a common Hindi verb form).
MR_STRONG_YES = phrase_set(["हो", "होय", "होए", "होई", "हो हो", "होय करा", "करा", "करून टाका", "कन्फर्म करा", "कंफर्म करा", "पाठवा", "पाठवून द्या", "नक्की", "बरोबर आहे", "टाका"])
MR_WEAK_YES = phrase_set(["ठीक आहे", "चालेल", "बरं", "बरे", "बघतो", "बघते", "कदाचित", "हं", "विचार करतो"])
MR_NEGATION = phrase_set(["नाही", "नको", "नका", "थांबा", "रद्द", "राहू द्या", "आता नाही"])
MR_HEDGE = phrase_set(["पण", "आधी", "ऐवजी", "बदला", "बदल"])
MR_EDIT = phrase_set(["जास्त", "कमी", "थोडं", "थोडे", "आणि", "आणखी", "पीस", "पॅक", "लिटर", "बॉक्स", "काढा", "मागच्या"])


def _has_number_word(tokens: list[str], mr: bool = False) -> bool:
    from .nlu.rules import AMBIGUOUS_NUM, MR_NUM_WORDS, NUM_WORDS, _split_glued      # local import: rules imports this module
    words = MR_NUM_WORDS if mr else NUM_WORDS
    return any((t in words and t not in AMBIGUOUS_NUM) or _split_glued(t, words) for t in tokens)


def _has_spelled_number(text: str) -> bool:
    from .nlu.rules import HI_RAW_NUM                    # local import: rules imports this module
    return any(t in HI_RAW_NUM for t in tokenize(text))


def affirmation_strength(text: str, lang: str = "hi") -> str:
    """'strong' | 'weak' | 'negative' | 'none' for a retailer utterance, by fixed vocabulary only.

    General yes/no reading used for offers and small questions. It is NOT the order-confirmation test: that is
    `confirmation_decision`, which also resolves deferral, conditions and time. A yes that defers or carries a
    condition is never reported as 'strong' here either.
    """
    tokens = canon_tokens(text)
    if not tokens:
        return "none"
    mr = lang == "mr"
    if contains(tokens, NEGATION) or (mr and contains(tokens, MR_NEGATION)):
        return "negative"
    strong = contains(tokens, STRONG_YES) or (mr and contains(tokens, MR_STRONG_YES))
    weak = contains(tokens, WEAK_YES) or (mr and contains(tokens, MR_WEAK_YES))
    hedged = contains(tokens, HEDGE) or contains(tokens, EDIT_MARKERS) or (mr and (contains(tokens, MR_HEDGE) or contains(tokens, MR_EDIT)))
    if hedged or _has_number_word(tokens, mr) or _has_spelled_number(text) or "?" in text:
        return "weak" if (strong or weak) else "none"
    if strong:
        verdict = confirmation_decision(text, lang).verdict
        if verdict == "decline":
            return "negative"
        return "strong" if verdict == "confirm" else "weak"          # a yes with anything attached is never a strong yes
    return "weak" if weak else "none"


# --- Order confirmation: meaning before keywords ---------------------------------------------------------------------
# A positive word alone never confirms an order. The utterance is read clause by clause for negation, doubt,
# conditions, deferral (future tense, "later", any time that is not now), delivery requests and edits. Only when none
# of these is present, at least one clause is an explicit yes, and every remaining word is a known empty word
# ("please", "ji", "the order") is the verdict "confirm". Anything unrecognised fails closed.
def _raw_set(words: str) -> set[str]:
    return set(words.split())


_PRESENT = _raw_set("now abhi abhee अभी ab अब turant तुरंत immediately today aaj आज फ़ौरन fauran आत्ता आता लगेच")
_ALSO = _raw_set("bhi bhee भी too also")                       # "abhi" and "bhi" share a matching key; told apart here by spelling
_DEFER_TIME = _raw_set(
    "tomorrow tmrw tomorow kal कल parso parson परसों later baad bad बाद tonight evening shaam sham शाम morning subah सुबह afternoon dopahar दोपहर raat रात night "
    "next agle agla agli अगले अगला अगली week weeks hafte hafta हफ्ते हफ्ता month mahine महीने weekend monday tuesday wednesday thursday friday saturday sunday "
    "somvar somwar सोमवार mangalvar mangalwar मंगलवार budhvar budhwar बुधवार guruvar guruwar गुरुवार shukravar shukrawar शुक्रवार shanivar shaniwar शनिवार "
    "ravivar raviwar रविवार itvaar itwar इतवार baje बजे o'clock oclock pm hour hours ghante ghanta घंटे घंटा minute minutes mins der देर sometime soon "
    "day days din दिन उद्या परवा नंतर संध्याकाळी सकाळी दुपारी रात्री वाजता वेळाने")
_FUTURE = _raw_set(
    "will i'll ill we'll shall gonna going would karunga karoonga karungi karoongi karenge karega karegi करूँगा करूंगा करूँगी करूंगी करेंगे करेगा करेगी "
    "dunga doonga dungi doongi denge दूँगा दूंगा दूँगी दूंगी देंगे bataunga bataungi batata batati batate bataenge batayenge बताऊँगा बताऊंगा बताता बताती बताएँगे "
    "karna करना karni dena देना करेन सांगतो सांगते सांगेन कळवतो कळवते")
_THINK = _raw_set(
    "check think soch sochta sochti sochna sochenge sochunga सोच सोचता सोचती सोचना dekhta dekhti dekhte dekhna dekhenge dekhunga देखता देखते देखना देखेंगे "
    "puch pooch poochh poochna puchna puchta poochta पूछ पूछना पूछता ask discuss consult partner owner malik मालिक boss seth सेठ wife husband papa बघतो बघते विचार")
_WAIT = _raw_set("wait hold ruk ruko रुको thehro ठहरो let need pehle pahle पहले first before after phir फिर then once until till when jab जब आधी थांबा")
_CONDITION = _raw_set("if agar अगर only provided unless tabhi तभी tab तब but lekin लेकिन par पर magar मगर however though although जर तर पण")
_DOUBT = _raw_set("maybe perhaps shayad शायद guess probably possibly pata पता sure? कदाचित")
_NOT_YET = _raw_set("yet abhi अभी now still filhaal फिलहाल आत्ता आता")        # with a negation: "not yet", "abhi nahi", "not now"
_EXTRA_NEGATION = _raw_set("can't cant cannot won't wont never isn't didn't nako नको नाही नका")
_DELIVERY = _raw_set(
    "delivery deliver delivered delivering dispatch despatch ship shipment send sent sending bhej bhejo bhejna bhejiye bhijwa bhijwana bhijwao भेज भेजो भेजना "
    "भेजिए भिजवा भिजवाना pahuncha pahunchana pahunchao पहुँचा पहुंचा पहुँचाना maal माल supply डिलीवरी डिलिवरी डिलेवरी पाठवा पाठवून डिलिव्हरी")
_CONFIRM_WORDS = _raw_set("confirm confirmed कन्फर्म कंफर्म कन्फ़र्म place प्लेस book बुक final फाइनल")
_FILLER = _raw_set(
    "ji जी bhai भाई bhaiya bhaisahab sir madam maam ma'am please plz pls kripya कृपया the this that it its order ऑर्डर ordar आर्डर is isko ise yeh ye yahi yehi यही यह ये "
    "wahi वही exactly i we main mai mein मैं hum हम to toh तो hai है hain हैं h kar कर karo करो kijiye kijie कीजिए कीजिये do दो de दे dijiye dijie दीजिए दीजिये दीजे "
    "karta karti karte करता करती करते hoon hun hu हूँ हूं raha rahi रहा रही ahead go with so well alright fine good great perfect thanks thank you dhanyavaad धन्यवाद "
    "shukriya bas बस all sab सब place प्लेस book बुक final फाइनल absolutely definitely of course right away sahi सही theek thik ठीक ok okay ओके achha accha acha अच्छा "
    "hmm for me my our mera hamara ही हीच आहे करा टाका uh um umm er ah aah अ आ अं हं")
# Words whose recogniser misspellings are tolerated beside an explicit yes: "confirm", "order", "place" and the polite
# imperative ending ("दिजी" for "दीजिए"). Everything meaningful (negation, time, future, conditions) is checked before this.
_FUZZY_OK = [canon(w) for w in ("confirm", "कन्फर्म", "order", "ऑर्डर", "place", "प्लेस", "dijiye", "दीजिए", "दीजिये", "kijiye", "कीजिए")]


class ConfirmationDecision:
    """Why an utterance does or does not confirm the order that was just read back."""
    __slots__ = ("verdict", "reason", "delivery_request")

    def __init__(self, verdict: str, reason: str, delivery_request: str | None = None):
        self.verdict, self.reason, self.delivery_request = verdict, reason, delivery_request

    def __repr__(self) -> str:
        return f"ConfirmationDecision({self.verdict!r}, {self.reason!r}, delivery_request={self.delivery_request!r})"


def _in(raw: str, key: str, words: set[str], canon_words: dict) -> bool:
    """Exact spelling, or the spelling-insensitive key when it is long enough not to collide with another word."""
    if raw in words:
        return True
    return len(key) >= 4 and key in canon_words.setdefault(id(words), {canon(w) for w in words if len(canon(w)) >= 4})


_CANON_CACHE: dict = {}


def _clauses(text: str) -> list[list[tuple[str, str]]]:
    out = []
    for part in re.split(r"[,;:!\.\n।?]+|\s[-–—]\s", unicodedata.normalize("NFC", text)):
        pairs = [(t.lower(), canon(t)) for t in tokenize(part)]
        pairs = [(r, c) for r, c in pairs if c]
        if pairs:
            out.append(pairs)
    return out


def confirmation_decision(text: str, lang: str = "hi") -> ConfirmationDecision:
    """Decide whether `text` is a present, unconditional, explicit confirmation of the order just read back.

    Verdicts: 'confirm' | 'defer' | 'decline' | 'conditional' | 'delivery_unclear' | 'edit' | 'unclear' | 'none'.
    Only 'confirm' may lead to an order. 'confirm' can carry a `delivery_request` (a separate clause such as
    "delivery tomorrow"): the order is confirmed now, and the caller must not promise that date.
    """
    clauses = _clauses(text)
    if not clauses:
        return ConfirmationDecision("none", "nothing was said")
    mr = lang == "mr"
    is_ = lambda raw, key, words: _in(raw, key, words, _CANON_CACHE)       # noqa: E731
    strong_sets = [STRONG_YES] + ([MR_STRONG_YES] if mr else [])
    negation_sets = [NEGATION] + ([MR_NEGATION] if mr else [])
    flat = [pair for clause in clauses for pair in clause]
    flat_keys = [c for _, c in flat]
    word = lambda words: next((r for r, c in flat if is_(r, c, words)), None)   # noqa: E731

    doubt = word(_DOUBT)
    if doubt:
        return ConfirmationDecision("unclear", f"doubt expressed ({doubt!r})")
    negated = any(contains(flat_keys, ns) for ns in negation_sets) or word(_EXTRA_NEGATION)
    when, later, thinking, waiting = word(_DEFER_TIME), word(_FUTURE), word(_THINK), word(_WAIT)
    if negated:
        if when or later or thinking or waiting or word(_NOT_YET):
            return ConfirmationDecision("defer", f"not confirming now ({(when or later or thinking or waiting or word(_NOT_YET))!r} with a negation)")
        return ConfirmationDecision("decline", "negation present")
    condition = word(_CONDITION)
    if condition:
        return ConfirmationDecision("conditional", f"a condition or reservation is attached ({condition!r})")

    clean_yes = False
    delivery_request: str | None = None
    for clause in clauses:
        keys = [c for _, c in clause]
        yes_spans = [span for ys in strong_sets for span in find_phrases(keys, ys)]
        yes_idx = {i for a, b in yes_spans for i in range(a, b)}
        delivery_idx = {i for i, (r, c) in enumerate(clause) if is_(r, c, _DELIVERY)}
        time_idx = {i for i, (r, c) in enumerate(clause) if is_(r, c, _DEFER_TIME)}
        future = next((r for r, c in clause if is_(r, c, _FUTURE) or is_(r, c, _THINK) or is_(r, c, _WAIT)), None)
        digits = any(c.isdigit() for c in keys)
        if delivery_idx and (time_idx or digits):
            # Delivery timing. A request on its own ("kal bhej dena") is noted; mixed into the confirming clause it is unclear.
            confirming = {i for i in yes_idx if i not in delivery_idx and not any(a <= j < b for a, b in yes_spans if a <= i < b for j in delivery_idx)}
            says_confirm = any(is_(r, c, _CONFIRM_WORDS) for r, c in clause)
            pondering = any(is_(r, c, _THINK) or is_(r, c, _WAIT) for r, c in clause)
            if confirming or says_confirm or pondering:
                return ConfirmationDecision("delivery_unclear", "confirmation and a delivery time are mixed in one phrase")
            delivery_request = " ".join(r for r, _ in clause)
            continue
        if future:
            return ConfirmationDecision("defer", f"future or pending action ({future!r}): the retailer has not confirmed yet")
        if time_idx:
            return ConfirmationDecision("defer", f"time reference {clause[min(time_idx)][0]!r} is attached to the confirmation, not to now")
        if digits or _has_number_word(keys, mr) or _has_spelled_number(" ".join(r for r, _ in clause)):
            return ConfirmationDecision("edit", "a number was said: treated as a change, not a confirmation")
        edit = next((r for i, (r, c) in enumerate(clause) if r in _ALSO or ((c,) in EDIT_MARKERS and r not in _PRESENT) or (mr and (c,) in MR_EDIT)), None)
        if edit:
            return ConfirmationDecision("edit", f"sounds like a change or addition ({edit!r})")
        residual = [(r, c) for i, (r, c) in enumerate(clause)
                    if i not in yes_idx and not is_(r, c, _FILLER) and r not in _PRESENT and not is_(r, c, _CONFIRM_WORDS) and (c,) not in WEAK_YES
                    and not (mr and (c,) in MR_WEAK_YES)]
        # The recogniser's misspellings of "confirm"/"order" ("कंसर्म", "कन सर्म", "ओडर") are tolerated; nothing else is.
        leftover, i = [], 0
        while i < len(residual):
            one = residual[i][1]
            two = one + residual[i + 1][1] if i + 1 < len(residual) else None
            near = lambda k: len(k) >= 3 and any(difflib.SequenceMatcher(None, k, t).ratio() >= 0.72 for t in _FUZZY_OK)      # noqa: E731
            if two and near(two) and not near(one):
                i += 2
            elif near(one):
                i += 1
            else:
                leftover.append(residual[i][0])
                i += 1
        if leftover:
            return ConfirmationDecision("unclear", f"words that are not part of a plain yes: {', '.join(leftover[:4])}")
        clean_yes = clean_yes or bool(yes_idx)
    if "?" in text:
        return ConfirmationDecision("unclear", "it is a question")
    if delivery_request and not clean_yes:
        return ConfirmationDecision("delivery_unclear", "a delivery time was mentioned without a clear confirmation")
    if not clean_yes:
        return ConfirmationDecision("unclear", "no explicit yes")
    if delivery_request:
        return ConfirmationDecision("confirm", "explicit present confirmation; a separate delivery request was noted, no date promised", delivery_request)
    return ConfirmationDecision("confirm", "explicit, present, unconditional yes")


def is_clear_confirmation(text: str, lang: str = "hi") -> bool:
    """True only for an explicit, present, unconditional yes (see `confirmation_decision`). Used by every order path."""
    return confirmation_decision(text, lang).verdict == "confirm"


def _echo_tokens(text: str) -> tuple[list[str], set[int]]:
    """Words (brand spellings unified) and number values of an utterance, for echo comparison."""
    from .nlu.rules import KW_ALIAS, MR_NUM_WORDS       # local import: rules imports this module
    words, numbers = [], set()
    for t in canon_tokens(text):
        if t.isdigit():
            numbers.add(int(t))
        elif t in MR_NUM_WORDS:
            numbers.add(MR_NUM_WORDS[t])
        else:
            words.append(KW_ALIAS.get(t, t))
    return words, numbers


def _echo_match(token: str, agent_words: set[str]) -> bool:
    if token in agent_words:
        return True
    if len(token) < 3:
        return False
    return any(abs(len(a) - len(token)) <= 2 and difflib.SequenceMatcher(None, token, a).ratio() >= 0.74 for a in agent_words if len(a) >= 3)


def _coverage(heard: str, agent_text: str) -> float:
    """Share of the heard letters that appear, in order, as runs of 3+ letters in the agent's sentence."""
    a = "".join(t for t in canon_tokens(heard) if not t.isdigit())
    b = "".join(t for t in canon_tokens(agent_text) if not t.isdigit())
    if len(a) < 8 or not b:
        return 0.0
    blocks = difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    return sum(m.size for m in blocks if m.size >= 3) / len(a)


def echo_like(heard: str, agent_text: str, during_playback: bool = False, lang: str = "hi") -> bool:
    """Turn attribution: is this 'retailer' audio really the agent's own sentence picked up by the microphone?

    The recogniser misspells the agent's words ("प्लिस" for "प्लेस", "order" for "ऑर्डर"), splits them and writes
    numbers its own way, so words are compared loosely, letters are also compared as one run, and numbers are
    ignored. A sentence containing a yes or a no that the agent did not say is a person answering, never echo.

    While the agent is speaking: four or more words of which 70% are the agent's, or a shorter fragment in which
    every word is the agent's; a short remark with a number the agent never said is treated as a correction. After playback has ended echo is physically unlikely, so the bar is six
    or more words and 85%.
    """
    words, numbers = _echo_tokens(heard)
    agent_list, agent_numbers = _echo_tokens(agent_text)
    agent_words = set(agent_list)
    if not words or not agent_words:
        return False
    own = set(canon_tokens(agent_text))
    answer_words = [NEGATION, STRONG_YES, WEAK_YES] + ([MR_NEGATION, MR_STRONG_YES, MR_WEAK_YES] if lang == "mr" else [])
    if any(t not in own and any((t,) in vocabulary for vocabulary in answer_words) for t in canon_tokens(heard)):
        return False
    share = sum(1 for t in words if _echo_match(t, agent_words)) / len(words)
    score = max(share, _coverage(heard, agent_text))
    if not during_playback:
        return len(words) >= 6 and score >= 0.85
    if len(words) < 8 and not numbers <= agent_numbers:
        return False                      # a short remark with a number the agent never said is a correction
    if len(words) >= 4 and score >= 0.7:
        return True
    return len(words) >= 2 and share == 1.0
