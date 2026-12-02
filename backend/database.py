"""SQLite persistence layer for JARVIS."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from .config import DB_PATH

# Precomputed PBKDF2-HMAC-SHA256 salted hash for initial local setup (never stored in plaintext)
INITIAL_SEED_HASH = (
    "pbkdf2_sha256$260000$49893063512d50885d0324d79536aee1$"
    "76c2272adeda06f9a8736fb1a9c8422ca3fbca64b44dbd81639b7e055a0d96a6"
)

_DB_LOCK = threading.RLock()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    with _DB_LOCK:
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


DEFAULT_SETTINGS: dict[str, Any] = {
    "ai_provider": "smart_cloud",
    "ai_model": "gpt-4o-mini",
    "ai_temperature": 0.4,
    "installer_registered": False,
    "operator_name": "Ayan Khan",
    "operator_email": "",
    "tts_enabled": True,
    "tts_voice": "Microsoft David Desktop",
    "tts_rate": 1,
    "wake_word_enabled": False,
    "wake_word_phrase": "hey jarvis",
    "mic_muted": False,
    "language_mode": "auto",  # auto | en | roman_ur
    "perm_windows_control": True,
    "perm_file_access": True,
    "perm_screenshots": False,
    "perm_messaging_read": True,
    "require_send_approval": True,
    "require_power_confirmation": True,
    "autostart_windows": False,
    "user_preferences": {
        "preferred_name": "Ayan Khan",
        "tone": "concise, respectful, technical",
        "remembered_notes": [],
    },
}


def init_db() -> None:
    """Create tables and seed initial user, settings, and sample operational state."""
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                login_id TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                auth_method TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'chat',
                intent TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                priority TEXT NOT NULL DEFAULT 'medium',
                due_date TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel TEXT NOT NULL,
                recipient TEXT NOT NULL,
                subject TEXT DEFAULT '',
                body TEXT NOT NULL,
                direction TEXT NOT NULL DEFAULT 'outbound',
                status TEXT NOT NULL DEFAULT 'draft',
                approved_by_user INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'system',
                is_read INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS activities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                module TEXT NOT NULL,
                action TEXT NOT NULL,
                detail TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'ok',
                created_at TEXT NOT NULL
            );
            """
        )

        now = utc_now_iso()
        existing_user = conn.execute("SELECT id FROM users LIMIT 1").fetchone()
        if not existing_user:
            conn.execute(
                """
                INSERT INTO users (username, login_id, password_hash, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("Ayan Khan", "Jarvis", INITIAL_SEED_HASH, now, now),
            )

        for key, val in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, json.dumps(val)),
            )

        # Seed an initial inbox notification & sample inbound message only if empty
        notif_count = conn.execute("SELECT COUNT(*) AS c FROM notifications").fetchone()["c"]
        if notif_count == 0:
            conn.execute(
                """
                INSERT INTO notifications (title, message, category, is_read, created_at)
                VALUES (?, ?, ?, 0, ?)
                """,
                (
                    "JARVIS Core Initialized",
                    "Local database, security module, and Windows control bridge are active.",
                    "system",
                    now,
                ),
            )

        msg_count = conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"]
        if msg_count == 0:
            conn.execute(
                """
                INSERT INTO messages (channel, recipient, subject, body, direction, status, approved_by_user, created_at)
                VALUES (?, ?, ?, ?, 'inbound', 'received', 1, ?)
                """,
                (
                    "email",
                    "Manager (Team Lead)",
                    "Project Status Check-In",
                    "Hi Ayan, please share an update on the GoHighLevel workflow and front-end tasks when ready.",
                    now,
                ),
            )


def get_all_settings() -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    result = dict(DEFAULT_SETTINGS)
    for row in rows:
        try:
            result[row["key"]] = json.loads(row["value"])
        except json.JSONDecodeError:
            result[row["key"]] = row["value"]
    return result


def get_setting(key: str, default: Any = None) -> Any:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if not row:
        return DEFAULT_SETTINGS.get(key, default)
    try:
        return json.loads(row["value"])
    except json.JSONDecodeError:
        return row["value"]


def set_setting(key: str, value: Any) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, json.dumps(value)),
        )


def log_activity(module: str, action: str, detail: str = "", status: str = "ok") -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO activities (module, action, detail, status, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (module, action, detail[:500], status, utc_now_iso()),
        )


def add_notification(title: str, message: str, category: str = "system") -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO notifications (title, message, category, is_read, created_at)
            VALUES (?, ?, ?, 0, ?)
            """,
            (title, message, category, utc_now_iso()),
        )
        return int(cur.lastrowid)
