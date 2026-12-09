"""Download the local voice models (one-time; about 0.7 GB to download and 1.2 GB on disk with turbo).

Sources are the public sherpa-onnx GitHub release assets. Nothing is downloaded at run time.
Usage:  python scripts/download_models.py            # Whisper turbo + Hindi and English Piper voices
        python scripts/download_models.py --small    # lighter Whisper small instead of turbo
        python scripts/download_models.py --test-voices   # extra voices used only by scripts/voice_smoke.py
"""
from __future__ import annotations

import sys
import tarfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config  # noqa: E402

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
STT = {"turbo": "asr-models/sherpa-onnx-whisper-turbo.tar.bz2", "small": "asr-models/sherpa-onnx-whisper-small.tar.bz2"}
TTS = ["tts-models/vits-piper-hi_IN-priyamvada-medium.tar.bz2", "tts-models/vits-piper-en_GB-alba-medium.tar.bz2"]
TEST_VOICES = ["tts-models/vits-piper-hi_IN-rohan-medium.tar.bz2", "tts-models/vits-piper-en_US-amy-low.tar.bz2"]


def fetch(asset: str, dest: Path) -> None:
    name = asset.split("/")[-1].replace(".tar.bz2", "")
    if (dest / name).exists():
        print(f"ok       {name}")
        return
    archive = dest / (name + ".tar.bz2")
    print(f"download {name} ...", flush=True)
    urllib.request.urlretrieve(f"{BASE}/{asset}", archive)
    with tarfile.open(archive, "r:bz2") as tar:
        tar.extractall(dest, filter="data")
    archive.unlink()
    print(f"done     {name}")


def main() -> None:
    dest = config.MODELS_DIR
    dest.mkdir(parents=True, exist_ok=True)
    assets = [STT["small" if "--small" in sys.argv else "turbo"]] + TTS + (TEST_VOICES if "--test-voices" in sys.argv else [])
    for asset in assets:
        fetch(asset, dest)
    from app import voice
    print(voice.provider_status())


if __name__ == "__main__":
    main()
