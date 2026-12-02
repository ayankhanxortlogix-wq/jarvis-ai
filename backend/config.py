"""Configuration and path management for JARVIS."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def get_bundle_root() -> Path:
    """Return the root folder containing frontend and backend resources."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    """Return writable per-user application data directory for JARVIS."""
    custom = os.environ.get("JARVIS_DATA_DIR")
    if custom:
        path = Path(custom)
    elif getattr(sys, "frozen", False):
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home())
        path = Path(local_app) / "JARVIS" / "data"
    else:
        path = get_bundle_root() / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_dotenv(env_path: Path) -> None:
    """Load key=value pairs from .env without overriding existing process env vars."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


BUNDLE_ROOT = get_bundle_root()
FRONTEND_DIR = BUNDLE_ROOT / "frontend"
DATA_DIR = get_data_dir()
DB_PATH = DATA_DIR / "jarvis.db"
SCREENSHOTS_DIR = DATA_DIR / "screenshots"
SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)

# Load .env from project root or data dir if present
load_dotenv(BUNDLE_ROOT / ".env")
load_dotenv(DATA_DIR / ".env")
