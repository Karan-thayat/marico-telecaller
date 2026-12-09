# Round 2 browser-audio runs with a synthetic speaker (final code)

Machine-generated retailer speech was played into the page's microphone stream; capture, end-of-speech detection, Whisper, the dialogue, Piper and
browser playback all ran. **This is not a human microphone test.** Recognition varies from run to run because the capture timing varies.

## Full run, 13 scenarios, first attempt

| Scenario | Result | Spoken turns | Checks passed | Note |
|---|---|---|---|---|
| `happy_hi` — Spoken Hindi happy path (Fixture 1) | **PASS** | 8 | 8/8 |  |
| `callback_hi` — Busy retailer asks for a callback after 5 (non-order outcome) | **PASS** | 1 | 4/4 |  |
| `switch_en` — Hindi to English switch, quantity changed midway, cross-sell refused (Fixture 2 retailer) | **FAIL** | 1 | 1/8 | Recognition variance: opening heard as 'हाजी, बोली,'; the assistant asked 'is now a good time?' and the scripted retailer had no answer. No order. |
| `optout_hi` — Retailer says do not call again | **PASS** | 2 | 4/4 |  |
| `human_en` — Retailer asks for a sales representative | **PASS** | 2 | 4/4 |  |
| `disconnect_hi` — Draft built by voice, then the line drops before confirmation | **PASS** | 6 | 3/3 |  |
| `barge_correction_hi` — Retailer talks over the read-back with a correction (barge-in) | **FAIL** | 6 | 5/15 | Interruption worked; 'पंद्रह' heard as 'पंदा'; the assistant said the order was not placed and asked what to change; the scripted retailer had no further line. No order. |
| `yes_mid_readback_hi` — Retailer says yes halfway through the read-back: not confirmable until it is heard in full | **PASS** | 7 | 14/14 |  |
| `echo_leak_hi` — The assistant's own read-back leaks into the microphone and is not treated as the retailer | **PASS** | 8 | 15/15 |  |
| `playback_failure_hi` — Read-back audio fails to play: a yes is not accepted until a fresh read-back is heard | **PASS** | 7 | 14/14 |  |
| `mic_lost_hi` — Microphone disconnects after the read-back: the draft stays a draft | **PASS** | 5 | 8/8 |  |
| `reload_mid_readback_hi` — Browser reload during the read-back, then reconnect | **PASS** | 6 | 14/14 |  |
| `marathi_mr` — Marathi call end to end (Hindi voices reading Marathi on both sides) | **PASS** | 5 | 8/8 |  |

**11 of 13 passed at the first attempt.** In both failures no order was created; the assistant asked a follow-up question that the scripted retailer could not answer.
The scripted retailer was then given the missing lines (answer 'is now a good time?'; repeat a correction that was not understood). No application code changed.

## Re-runs of the two failed scenarios (same application code)

| File | Scenario | Result | What happened at the interruption |
|---|---|---|---|
| `voice_smoke_rerun1.json` | `switch_en` | **PASS** |  |
| `voice_smoke_rerun1.json` | `barge_correction_hi` | **PASS** | heard: 'नहीं, पन्रा कर दीजिये।' → 'पहरा शूट 15 पीस कर दीजिये' |
| `voice_smoke_rerun2.json` | `switch_en` | **PASS** |  |
| `voice_smoke_rerun2.json` | `barge_correction_hi` | **PASS** | heard: 'नहीं, पंदा कर दीजिये।' → 'पहरा शूट पन्रह पीस कर दीजिये।' → 'पहरा शूट पंदरः पीस कर डीजिये।' |

## Marathi scenario, repeated

| Run | Result | Recognised |
|---|---|---|
| full run | **PASS** | 'हो हो, बोला.'; 'सरफोल अ गोल्ड एक लिटर चे पाच पैक दिया'; 'नाही नको'; 'नाही नको'; 'होए ओडर कंसर्म करा' |
| voice_smoke_marathi_run2.json | **PASS** | 'कोहो, बोला.'; 'सफोला गोल्ड एक लिटर छे पाच पैक दिया'; 'नाही नको'; 'nahi nako'; 'होए order confirm करा' |
| voice_smoke_marathi_run3.json | **PASS** | 'पोहू, बॉला'; 'सफोला गॉल्ड एक लिटर चे पांच पैक दिया'; 'नही नको'; 'नाही नको'; 'होई, आडर कन सम्म करा' |
| voice_smoke_marathi_run4.json | **PASS** | 'हो हो, बॉला.'; 'सफोला गोल्ड एक लिटर चे पाच पैक दिया'; 'नाही नको'; 'नाही नको।'; 'होए और्डर कन सर्म करा' |

Marathi: 4 of 4 runs passed on the final code. On earlier code in the same session it failed twice: once when 'गोल्ड' was heard as 'गोर्ड' (the assistant asked which product), once when 'नाही नको' came back as Latin letters and flipped the call language (fixed).

## Timing (all spoken turns above, 2 CPU cores, no GPU)

- Recognition time per turn: median 1.8 s, 90th percentile 2.8 s, maximum 7.5 s over 94 turns.
- From the start of the retailer's speech to the reply text: median 4.8 s, maximum 21.8 s. This includes the utterance itself and the 0.9 s end-of-speech wait.
- Marathi turns need two recognition passes and are the slowest.
