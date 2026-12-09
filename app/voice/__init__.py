"""Replaceable voice providers. The server only needs `transcribe(wav_bytes, lang)` and `synthesize(text, lang)`."""
from __future__ import annotations

from typing import Protocol

from .. import config


class VoiceProvider(Protocol):
    name: str

    def status(self) -> dict: ...
    def transcribe(self, wav_bytes: bytes, session_language: str) -> dict: ...
    def synthesize(self, text: str, language: str) -> bytes: ...


_provider = None


def get_provider():
    """Returns the local provider if its packages and model files are present, else None (browser speech is then used)."""
    global _provider
    if config.VOICE_PROVIDER == "none":
        return None
    if _provider is None:
        from .local import LocalVoice
        candidate = LocalVoice()
        if candidate.status()["available"]:
            _provider = candidate
        else:
            return None
    return _provider


def provider_status() -> dict:
    """Never just "unavailable": always the reason and the command that fixes it."""
    try:
        from .local import LocalVoice
        return LocalVoice().status()
    except Exception as exc:  # noqa: BLE001  (for example numpy itself is missing, so the provider module cannot be imported)
        import sys
        return {"available": False, "reason": f"the voice provider could not be loaded: {type(exc).__name__}: {exc}",
                "fix": f'"{sys.executable}" -m pip install -r requirements-voice.txt', "fix_steps": [], "python": sys.executable, "models_dir": str(config.MODELS_DIR)}
