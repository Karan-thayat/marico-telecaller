# 11 · Language capability

Three different kinds of support are kept apart here: what a provider's documentation says, what this build tested
automatically, and what a person has tested by speaking. Nothing in the last column is filled until a person reports it.

## What this build does, per language

| Language | Understanding (typed tests) | Reply wording | Speech recognition | Spoken reply | Automated browser-audio run | Human microphone test |
|---|---|---|---|---|---|---|
| Hindi (Devanagari) | Tested: ordering, corrections, budgets, complaints, callbacks, opt-out | Hand-written templates | Local Whisper turbo, language auto-detected | Hindi Piper voice | 10 scenarios (ordering, callback, opt-out, disconnect, interruption, early yes, echo, playback failure, microphone loss, reload): 9 passed at the first attempt, 1 on re-run | **Not done** |
| Hinglish (Hindi in Latin letters) | Tested (most of the typed suite uses it) | Replies are in Hindi | Whisper writes Hindi speech in Devanagari, so Hinglish is a typing-only input form | Hindi Piper voice | Not applicable | **Not done** |
| English | Tested: ordering, corrections, references ("the first one"), budgets | Hand-written templates | Local Whisper turbo | English Piper voice | 2 scenarios (switch from Hindi with a correction; sales-representative request): 1 passed at the first attempt, 1 on re-run | **Not done** |
| Marathi | Tested: ordering, price question, correction, confirmation, callback, opt-out, out-of-stock, switching | Written for this prototype; **not reviewed by a native speaker** | Whisper turbo forced to Marathi for the utterance | **Hindi** Piper voice reading the Marathi text (no Marathi voice exists locally) | 1 scenario, with phrases chosen from ones the recogniser handles: passed 4 of 4 runs on the final code, failed twice on earlier code | **Not done** |
| Tamil, Telugu, Kannada, Malayalam, Bengali, Gujarati, Punjabi, Odia | None | None | None | None | None | None |

For the eight unsupported languages the assistant says, in English, that it can speak Hindi, English or Marathi, and
asks whether to continue or to arrange a call from a colleague. A refusal creates a `language_support` hand-off that
names the preferred language. It never continues in English without that permission
(`test_unsupported_language_still_asks_permission_or_hands_off`).

## Switching during a call

A switch keeps the basket, the open question, the budget and the verified status. At the confirmation step a switch
cancels the read-back and the whole order is read again in the new language before a yes is accepted
(`test_switching_languages_keeps_basket_question_budget_and_identity`,
`test_switching_at_confirmation_requires_a_fresh_readback_in_the_new_language`).

How a switch is detected:

| From → to | Trigger | Tested |
|---|---|---|
| Any → any | Explicit request ("English please", "हिंदी में बात कीजिए", "मराठीत बोला") | Typed; Hindi → English also by audio |
| Hindi ↔ English | Whisper's language label, checked against the words (a short Hindi reply labelled "English" is not trusted) | Typed and audio |
| Hindi → Marathi | Two or more Marathi words in one utterance | Typed only |
| Marathi → Hindi | Two points of evidence including at least one full Hindi word; particles alone never switch | Typed only |
| A plain "yes" or "no" in another language at confirmation | Never switches; it answers the question | Typed |

## Measured limits of Marathi speech recognition

Measured with the Hindi synthetic voice reading Marathi, Whisper turbo forced to Marathi, in this workspace:

| Said | Recognised | Outcome |
|---|---|---|
| सफोला गोल्ड एक लिटरचे पाच पॅक द्या | सफोला गोल्ड एक लिटर चे पाच पैक दिया | Correct order line |
| नाही नको | नाही नको | Understood |
| होय, ऑर्डर कन्फर्म करा | होई order confirm करा | Accepted as confirmation |
| दहा नाही, पंधरा करा | दहा नाही, पंधरा करा | Understood |
| हो, बोला | "hoho, bola" / "pol, bulla" (varies) | First understood, second not: the assistant asks again |
| नको | "Нако" (Cyrillic) | Discarded as unintelligible; the assistant asks again |
| हो, कन्फर्म करा | Greek-letter noise | Discarded as unintelligible; the assistant asks again |
| बस एवढंच | बस एवल्ध हन | Not understood; the assistant asks again |
| आणखी काही नको | आनखी का हिना को | Not understood; language stays Marathi (this used to flip the call to Hindi; fixed) |

Conclusion: longer Marathi sentences work, short replies often do not. A wrong recognition leads to a repeat request,
never to an order. The Marathi audio path is a demonstration, not a production-ready capability. Marathi also needs
two recognition passes per turn (about 3–6 s on two CPU cores).

## What providers document (not verified here)

These services were unreachable from the build workspace, so nothing below was run.

| Provider | Documented for Marathi | Status here |
|---|---|---|
| Sarvam AI (Saaras speech-to-text, Bulbul text-to-speech) | Lists `mr-IN` among supported languages | Documented only; not called |
| Google Gemini Live API | Lists `mr-IN` | Documented only; not called |
| Chrome Web Speech API (`mr-IN`) | The page requests `mr-IN` in "Browser speech" mode | Code path exists; not run (needs internet access to Google) |

A production Marathi path should use a recogniser trained for Indian languages and a native Marathi voice, and should
have the reply wording reviewed by a native speaker.
