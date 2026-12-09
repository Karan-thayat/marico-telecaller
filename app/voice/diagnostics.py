"""Why is local voice available or not, step by step, with the exact command that fixes each failed step.

Used by `GET /api/voice/diagnostics`, by the evaluator page (so "Local voice unavailable" always comes with a reason
and a fix) and by `python scripts/voice_doctor.py`. The quick form checks settings, packages and files. The deep form
also loads the models, speaks a sentence and recognises it, which is the only way to catch load errors.
"""
from __future__ import annotations

import importlib
import io
import sys
import time
import wave
from pathlib import Path

from .. import config

PACKAGES = [("numpy", "numpy", None), ("sherpa_onnx", "sherpa-onnx", (2, 0)), ("piper_tts", "piper-tts", None)]
MIN_BYTES = {"encoder": 50_000_000, "decoder": 50_000_000, "tokens": 10_000, "voice": 5_000_000}
last_runtime_error: dict | None = None           # set by the server when recognition or speech fails during a call


def note_runtime_error(stage: str, exc: Exception) -> None:
    global last_runtime_error
    last_runtime_error = {"stage": stage, "error": f"{type(exc).__name__}: {exc}", "at": time.strftime("%Y-%m-%d %H:%M:%S")}


def _python() -> str:
    return f'"{sys.executable}"'


def diagnose(deep: bool = False) -> dict:
    from .local import STT_DIR, VOICES, LocalVoice
    checks: list[dict] = []
    install = f"{_python()} -m pip install -r requirements-voice.txt"
    download = f"{_python()} scripts/download_models.py"

    def add(name: str, ok: bool, detail: str, fix: str | None = None, required: bool = True) -> bool:
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "fix": None if ok else fix, "required": required})
        return bool(ok)

    add("Voice setting", config.VOICE_PROVIDER != "none", f"VOICE_PROVIDER={config.VOICE_PROVIDER}",
        "Remove VOICE_PROVIDER=none from .env (or set VOICE_PROVIDER=auto) and restart the server.")
    add("Python running this server", True, f"{sys.version.split()[0]} at {sys.executable}", required=False)

    packages_ok = True
    for module, pip_name, minimum in PACKAGES:
        try:
            mod = importlib.import_module(module)
            version = str(getattr(mod, "__version__", "installed"))
            parts = tuple(int(x) for x in version.split(".")[:2] if x.isdigit())
            if minimum and parts and parts < minimum:
                packages_ok = add(f"Package {pip_name}", False, f"version {version} is too old (need {'.'.join(map(str, minimum))} or newer: older versions garble Hindi)", install) and packages_ok
            else:
                add(f"Package {pip_name}", True, f"version {version}")
        except Exception as exc:  # noqa: BLE001  (ImportError, or a native library that fails to load)
            packages_ok = False
            add(f"Package {pip_name}", False, f"cannot be imported by this Python: {type(exc).__name__}: {exc}",
                f"{install}   (run it with the same Python that starts the server; a different virtual environment is the usual cause)")

    models_dir = Path(config.MODELS_DIR)
    voice = LocalVoice()
    files_ok = add("Models folder", models_dir.is_dir(), f"{models_dir.resolve()}" + ("" if models_dir.is_dir() else " does not exist"), download)
    stt = voice._stt_files()
    # With LOCAL_STT_MODEL=auto and nothing downloaded, the provider falls back to the name of the small model, but the
    # download command fetches turbo. Name both folders, so the message matches what the tester will see on disk.
    nothing_downloaded = config.LOCAL_STT_MODEL == "auto" and not any(
        (models_dir / STT_DIR.format(size=s)).is_dir() for s in ("turbo", "small"))
    for role, path in stt.items():
        size = path.stat().st_size if path.exists() else 0
        ok = size >= MIN_BYTES[role]
        if nothing_downloaded:
            detail = (f"no speech recognition model has been downloaded: neither {models_dir / STT_DIR.format(size='turbo')} "
                      f"(fetched by the command below) nor {models_dir / STT_DIR.format(size='small')} exists")
        else:
            detail = f"{path.name}: {size / 1e6:.0f} MB" if path.exists() else f"{path} is missing"
        if path.exists() and not ok:
            detail += " (too small: the download was probably interrupted)"
        files_ok = add(f"Speech recognition model ({role})", ok, detail, download + ("   (delete the folder " + str(path.parent) + " first)" if path.exists() else "")) and files_ok
    for lang, (folder, name) in VOICES.items():
        path = models_dir / folder / f"{name}.onnx"
        size = path.stat().st_size if path.exists() else 0
        ok = size >= MIN_BYTES["voice"] and path.with_suffix(".onnx.json").exists()
        files_ok = add(f"Assistant voice ({lang})", ok, f"{path.name}: {size / 1e6:.0f} MB" if path.exists() else f"{path} is missing", download) and files_ok
    leftovers = [p.name for p in models_dir.glob("*.tar.bz2")] if models_dir.is_dir() else []
    interrupted = [n for n in leftovers if any(n.startswith(STT_DIR.format(size=voice.size)) or n.startswith(folder) for folder, _ in VOICES.values())]
    if interrupted and not files_ok:
        add("Unfinished downloads", False, ", ".join(interrupted), f"Delete these archives in {models_dir} and run: {download}", required=False)

    ready = config.VOICE_PROVIDER != "none" and packages_ok and files_ok
    if deep and ready:
        try:
            started = time.time()
            voice._recognizer()
            add("Load speech recognition model", True, f"loaded in {time.time() - started:.1f} s (needs about 2 GB of free memory)")
            started = time.time()
            audio = voice.synthesize("नमस्ते, यह आवाज़ की जाँच है", "hi")
            with wave.open(io.BytesIO(audio)) as w:
                seconds = w.getnframes() / (w.getframerate() or 1)
            add("Speak a test sentence", seconds > 0.5, f"{seconds:.1f} s of audio in {time.time() - started:.1f} s")
            heard = voice.transcribe(audio, "hi")
            add("Recognise that sentence", bool(heard.get("text")), f"heard: {heard.get('text')!r} in {heard.get('stt_seconds')} s",
                "The model loaded but recognised nothing. Re-download the models: delete the models folder and run " + download)
        except MemoryError as exc:
            ready = add("Load and run the models", False, f"out of memory: {exc}", "Close other programs (about 2 GB free memory is needed), or use the lighter model: "
                        f"{download} --small  and set LOCAL_STT_MODEL=small in .env")
        except Exception as exc:  # noqa: BLE001
            ready = add("Load and run the models", False, f"{type(exc).__name__}: {exc}",
                        f"Reinstall the voice packages ({install} --force-reinstall). If it still fails, delete the models folder and run {download}")
    if last_runtime_error:
        add("Last error during a call", False, f"{last_runtime_error['stage']}: {last_runtime_error['error']} at {last_runtime_error['at']}",
            "Run the full check (python scripts/voice_doctor.py) and follow the first failed step.", required=False)

    failed = [c for c in checks if not c["ok"] and c["required"]]
    available = ready and not failed
    first = failed[0] if failed else None
    return {
        "available": available, "deep": deep, "checks": checks,
        "summary": "Local voice is ready." if available else f"{first['name']}: {first['detail']}" if first else "Local voice is not ready.",
        "fix": None if available else (first["fix"] if first else "Run python scripts/voice_doctor.py"),
        "fix_steps": list(dict.fromkeys(c["fix"] for c in failed if c["fix"])),        # each command once, in the order to run them
        "python": sys.executable, "models_dir": str(models_dir.resolve()), "setting": config.VOICE_PROVIDER,
        "note": "The quick check looks at settings, packages and files. The full check also loads the models and recognises a spoken test sentence." if not deep else None,
    }
