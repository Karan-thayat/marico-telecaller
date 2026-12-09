"""Local, offline voice provider: Whisper (via sherpa-onnx) for speech-to-text, Piper for text-to-speech.

No credentials and no network at run time. Models are downloaded once by scripts/download_models.py.
Hindi, English and Marathi are the languages exercised; other languages are not claimed. Marathi has no local voice:
the Hindi voice reads Marathi text, and Marathi recognition is Whisper forced to `mr` (see the capability table).
"""
from __future__ import annotations

import io
import threading
import time
import wave
from pathlib import Path

from .. import config

STT_DIR = "sherpa-onnx-whisper-{size}"
VOICES = {"hi": ("vits-piper-hi_IN-priyamvada-medium", "hi_IN-priyamvada-medium"), "en": ("vits-piper-en_GB-alba-medium", "en_GB-alba-medium")}
TTS_PROXY = {"mr": "hi"}            # no Marathi Piper voice exists; the Hindi voice reads the Devanagari text
ACCEPTED_LANGS = ("hi", "en", "mr")


def _script_ok(text: str) -> bool:
    """False when the recogniser produced another script (Cyrillic, Greek, Kana...): it did not understand the audio."""
    letters = [ch for ch in text if ch.isalpha()]
    foreign = sum(1 for ch in letters if not (ch.isascii() or "\u0900" <= ch <= "\u097f"))
    return not letters or foreign / len(letters) <= 0.2


_ENGLISH_WORDS = set((
    "yes yeah yep ok okay hello go ahead sure no nope thanks thank right correct speak speaking call later tomorrow today order confirm place pieces piece "
    "pack packs stock price rate how much many one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty fifty hundred thousand "
    "all thats that's done nothing else more remove cancel busy now time wrong number who the is are please i want need it of and make instead give me send can "
    "you not that this what do does have has for to in on at a an my we will would like add put take get lets let's actually also only just with from your out "
    "available fine good morning english representative sales person talk someone pm am rupees budget under within around about first second last one's change").split())


def _looks_english(text: str) -> bool:
    """Whisper sometimes labels a short Hindi or Marathi reply as English and writes "H-Bola" or "Na hi na ko".

    Real English is mostly English words. Words are compared as written (not through the Hindi-oriented matching key,
    which would make "na" and "no" look alike); brand names and digits count neither way.
    """
    import re
    from .. import lexicon
    from ..nlu.rules import KW_ALIAS
    words = [w for w in re.findall(r"[a-z']+", text.lower()) if lexicon.canon(w) not in KW_ALIAS]
    return bool(words) and sum(1 for w in words if w in _ENGLISH_WORDS) / len(words) >= 0.5


class LocalVoice:
    name = "local-whisper-piper"
    _lock = threading.Lock()
    _recognizers: dict = {}      # keyed by model size; one instance serves every language
    _voices: dict = {}
    _tts_cache: dict = {}

    def __init__(self, models_dir: Path | None = None, size: str | None = None):
        self.models_dir = Path(models_dir or config.MODELS_DIR)
        size = size or config.LOCAL_STT_MODEL
        if size == "auto":                                    # turbo is far more accurate on Hindi; small is the light option
            size = "turbo" if (self.models_dir / STT_DIR.format(size="turbo") / "turbo-encoder.int8.onnx").exists() else "small"
        self.size = size

    # ----------------------------------------------------------------------------------------------------------- status
    def _stt_files(self) -> dict[str, Path]:
        base = self.models_dir / STT_DIR.format(size=self.size)
        return {"encoder": base / f"{self.size}-encoder.int8.onnx", "decoder": base / f"{self.size}-decoder.int8.onnx", "tokens": base / f"{self.size}-tokens.txt"}

    def status(self) -> dict:
        """Quick availability check (settings, packages, files). The reason and the fix are always spelled out."""
        from .diagnostics import diagnose
        report = diagnose(deep=False)
        if not report["available"]:
            return {"available": False, "provider": self.name, "reason": report["summary"], "fix": report["fix"], "fix_steps": report["fix_steps"],
                    "python": report["python"], "models_dir": report["models_dir"]}
        tts = {k: v[1] for k, v in VOICES.items()}
        tts.update({k: f"{VOICES[v][1]} (Hindi voice reading {k}; no local {k} voice)" for k, v in TTS_PROXY.items()})
        return {"available": True, "provider": self.name, "stt": f"whisper-{self.size} (int8, sherpa-onnx)", "tts": tts, "languages": list(ACCEPTED_LANGS),
                "raw_audio_stored": False}

    # -------------------------------------------------------------------------------------------------------------- STT
    def _recognizer(self):
        """One model instance for every language (about 1.6 GB resident for turbo). The language is set per utterance."""
        import sherpa_onnx
        with self._lock:
            if self.size not in self._recognizers:
                files = self._stt_files()
                self._recognizers[self.size] = sherpa_onnx.OfflineRecognizer.from_whisper(
                    encoder=str(files["encoder"]), decoder=str(files["decoder"]), tokens=str(files["tokens"]),
                    language="", task="transcribe", num_threads=2)
            return self._recognizers[self.size]

    def _decode(self, language: str, sample_rate: int, samples) -> tuple[str, str]:
        """`language` "" lets Whisper identify the language; a code forces it for this utterance only."""
        recognizer = self._recognizer()
        stream = recognizer.create_stream()
        stream.set_option("max_tokens_per_second", "40")         # Devanagari needs several byte-level tokens per syllable
        if language:
            stream.set_option("language", language)
        stream.accept_waveform(sample_rate, samples)
        recognizer.decode_stream(stream)
        return stream.result.text.strip(), (getattr(stream.result, "lang", "") or "").strip("<|>")

    def transcribe(self, wav_bytes: bytes, session_language: str = "hi") -> dict:
        import numpy as np
        started = time.time()
        with wave.open(io.BytesIO(wav_bytes)) as w:
            rate, channels, width, frames = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.readframes(w.getnframes())
        if width != 2:
            raise ValueError("expected 16-bit PCM WAV")
        samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        if channels > 1:
            samples = samples.reshape(-1, channels).mean(axis=1)
        duration = len(samples) / rate if rate else 0.0
        rms = float(np.sqrt(np.mean(samples ** 2))) if len(samples) else 0.0
        if duration < 0.25 or rms < 0.003:                         # silence: do not let the model hallucinate words
            return {"text": "", "language": session_language, "audio_seconds": round(duration, 2), "stt_seconds": 0.0, "rms": round(rms, 4), "note": "silence"}
        with self._lock_decode:
            text, detected = self._decode("", rate, samples)       # auto language ID drives mid-call switching
            auto = detected
            not_english = detected == "en" and session_language in ("hi", "mr") and not _looks_english(text)
            if session_language == "mr" and (detected not in ("mr", "en") or not_english):
                # Whisper's language ID usually labels Marathi as Hindi and then writes Hindi-looking words.
                # In a Marathi call, decode as Marathi; the parser still notices clear Hindi and switches.
                text, detected = self._decode("mr", rate, samples)
                detected = "mr"
            elif detected not in ACCEPTED_LANGS or not_english:
                text, detected = self._decode(session_language if session_language in ACCEPTED_LANGS else "hi", rate, samples)
                detected = session_language
        if text and not _script_ok(text):
            # Never pass on words in a script the caller cannot have spoken; the dialogue will ask them to repeat.
            return {"text": "", "language": session_language, "auto_language": auto, "audio_seconds": round(duration, 2), "stt_seconds": round(time.time() - started, 2),
                    "rms": round(rms, 4), "note": "unintelligible: recogniser output was not in a supported script", "discarded_output": text[:60]}
        if not text:
            return {"text": "", "language": detected, "auto_language": auto, "audio_seconds": round(duration, 2), "stt_seconds": round(time.time() - started, 2), "rms": round(rms, 4), "note": "no words"}
        return {"text": text, "language": detected, "auto_language": auto, "audio_seconds": round(duration, 2), "stt_seconds": round(time.time() - started, 2), "rms": round(rms, 4)}

    _lock_decode = threading.Lock()

    # -------------------------------------------------------------------------------------------------------------- TTS
    def _voice(self, language: str):
        from piper_tts import PiperVoice
        language = TTS_PROXY.get(language, language)
        language = language if language in VOICES else "en"
        with self._lock:
            if language not in self._voices:
                directory, name = VOICES[language]
                self._voices[language] = PiperVoice.load(str(self.models_dir / directory / f"{name}.onnx"))
            return self._voices[language]

    def synthesize(self, text: str, language: str = "hi") -> bytes:
        key = (language, text)
        if key in self._tts_cache:
            return self._tts_cache[key]
        voice = self._voice(language)
        buffer = io.BytesIO()
        with self._lock_tts:
            with wave.open(buffer, "wb") as w:
                voice.synthesize_wav(text, w)
        audio = buffer.getvalue()
        if len(self._tts_cache) < 500:
            self._tts_cache[key] = audio
        return audio

    _lock_tts = threading.Lock()


def wav_duration_ms(wav_bytes: bytes) -> int:
    with wave.open(io.BytesIO(wav_bytes)) as w:
        return int(1000 * w.getnframes() / (w.getframerate() or 1))
