"""JARVIS — Personal AI Desktop Assistant Launcher."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from backend.config import DATA_DIR

# PyInstaller --windowed builds set sys.stdout/sys.stderr to None, which breaks
# uvicorn/logging TTY checks unless redirected to a valid stream.
if sys.stdout is None or sys.stderr is None:
    _log_file = open(DATA_DIR / "jarvis.log", "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = _log_file
    if sys.stderr is None:
        sys.stderr = _log_file

import uvicorn

from backend.app import app
from backend.database import init_db

DEFAULT_PORT = 8765


def _find_free_port(preferred: int = DEFAULT_PORT) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])


def _is_jarvis_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=0.8) as r:
            data = json.loads(r.read().decode("utf-8"))
            return data.get("app") == "JARVIS"
    except Exception:
        return False


def _wait_for_server(port: int, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                return
        except OSError:
            time.sleep(0.1)


def _find_chromium_app_browser() -> str | None:
    """Locate Edge or Chrome to open JARVIS in frameless standalone App mode."""
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    for path in candidates:
        if str(path) and path.is_file():
            return str(path)
    for exe in ("msedge.exe", "chrome.exe"):
        found = shutil.which(exe)
        if found:
            return found
    return None


def _launch_app_window(url: str) -> None:
    """Open JARVIS in standalone Chromium --app window, falling back to browser tab."""
    browser = _find_chromium_app_browser()
    if browser:
        try:
            subprocess.Popen(
                [browser, f"--app={url}", "--new-window", "--window-size=1360,860"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except Exception:
            pass
    webbrowser.open(url, new=2)


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch JARVIS Personal AI Desktop Assistant")
    parser.add_argument("--headless", action="store_true", help="Run API server only without opening UI")
    parser.add_argument("--window", action="store_true", help="Open inside an embedded PyWebView window")
    parser.add_argument("--site", action="store_true", help="Open inside a standard browser tab")
    parser.add_argument("--port", type=int, default=0, help="Bind port (default: 8765 or next free port)")
    args = parser.parse_args()

    target_port = args.port or DEFAULT_PORT
    if not args.headless and not args.window and _is_jarvis_running(target_port):
        url = f"http://127.0.0.1:{target_port}"
        if args.site:
            webbrowser.open(url, new=2)
        else:
            _launch_app_window(url)
        return

    init_db()
    port = args.port or _find_free_port(DEFAULT_PORT)

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", log_config=None)
    server = uvicorn.Server(config)

    if args.headless:
        print(f"JARVIS server running at http://127.0.0.1:{port}")
        server.run()
        return

    if args.window:
        server_thread = threading.Thread(target=server.run, daemon=True)
        server_thread.start()
        _wait_for_server(port)

        import webview

        webview.create_window(
            title="JARVIS — Personal AI Desktop Assistant",
            url=f"http://127.0.0.1:{port}",
            width=1360,
            height=860,
            min_size=(960, 640),
            background_color="#06080D",
        )
        webview.start()
        server.should_exit = True
        return

    # Default: Standalone App Mode (or --site for normal browser tab)
    def _open_ui_when_ready() -> None:
        _wait_for_server(port)
        url = f"http://127.0.0.1:{port}"
        if args.site:
            webbrowser.open(url, new=2)
        else:
            _launch_app_window(url)

    threading.Thread(target=_open_ui_when_ready, daemon=True).start()
    print(f"JARVIS app running at http://127.0.0.1:{port}")
    server.run()


if __name__ == "__main__":
    main()
