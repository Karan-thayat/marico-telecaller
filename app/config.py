"""Central configuration. Every business threshold lives here so it can be reviewed in one place."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Minimal .env loader (no dependency). Existing environment variables win."""
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

DB_PATH = Path(os.environ.get("MARICO_DB", ROOT / "data" / "demo.sqlite"))
WORKBOOK_PATH = Path(os.environ.get("MARICO_WORKBOOK", ROOT / "data" / "source" / "Marico_Synthetic_Data.xlsx"))
OMS_OUTBOX = Path(os.environ.get("MARICO_OMS_OUTBOX", ROOT / "data" / "oms_outbox"))
MODELS_DIR = Path(os.environ.get("MARICO_MODELS_DIR", ROOT / "models"))

TIMEZONE = "Asia/Kolkata"
DEFAULT_DEMO_NOW = os.environ.get("MARICO_DEMO_NOW", "2026-11-20T11:00:00")  # workbook reference date, inside R064's window
CURRENCY = "INR"

# --- Calling rules -------------------------------------------------------------------------
GLOBAL_CALL_START = "09:00"      # never call before this local time
GLOBAL_CALL_END = "21:00"        # never call at or after this local time
MAX_ATTEMPTS_PER_DAY = 2
MIN_GAP_BETWEEN_ATTEMPTS_HOURS = 2
MAX_ATTEMPTS_ROLLING_7_DAYS = 4
CALLBACK_GRACE_MINUTES = 60      # a consented callback may be placed up to this long after its agreed time
CADENCE_DUE_RATIO = 1.0          # SKU is due when days_since_last_order >= ratio * purchase_frequency_days

# --- Recommendation rules ------------------------------------------------------------------
MAX_RECOMMENDATIONS_PER_TURN = 2
CROSS_SELL_MAX_PER_CALL = 1
CROSS_SELL_MIN_DUE_RATIO = 0.8

# --- Conversation rules --------------------------------------------------------------------
MAX_CLARIFICATION_RETRIES = 2    # after this many failed clarifications on one slot, offer human follow-up
SUPPORTED_LANGUAGES = ("hi", "en", "mr")     # Hindi (incl. Hinglish input), English, Marathi (see docs capability table)
LANGUAGE_NAME_TO_CODE = {"Hindi": "hi", "English": "en", "Marathi": "mr"}

# --- Providers -----------------------------------------------------------------------------
NLU_PROVIDER = os.environ.get("NLU_PROVIDER", "rules")        # rules | anthropic | gemini | openai
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5")      # must support forced tool choice
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4.1-mini")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
LLM_TIMEOUT_SECONDS = float(os.environ.get("LLM_TIMEOUT_SECONDS", "8"))
LLM_REPLY_MODE = os.environ.get("LLM_REPLY_MODE", "template")               # template | naturalise (LLM rewording behind a validator)
VOICE_PROVIDER = os.environ.get("VOICE_PROVIDER", "auto")      # auto | local | none
LOCAL_STT_MODEL = os.environ.get("LOCAL_STT_MODEL", "auto")           # auto = turbo if downloaded, else small
