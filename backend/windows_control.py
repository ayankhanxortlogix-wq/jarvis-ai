"""Legitimate Windows OS controls with permission checks and power-action confirmation."""

from __future__ import annotations

import ctypes
import os
import secrets
import shutil
import subprocess
import time
import winreg
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil
from PIL import ImageGrab

from .config import BUNDLE_ROOT, SCREENSHOTS_DIR
from .database import add_notification, get_setting, log_activity, set_setting

# Curated safe launch targets (no arbitrary command execution)
SAFE_APPS: dict[str, list[str]] = {
    "chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ],
    "edge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "files": ["explorer.exe"],
    "paint": ["mspaint.exe"],
    "cmd": ["cmd.exe"],
    "terminal": ["wt.exe", "powershell.exe"],
    "powershell": ["powershell.exe"],
    "vscode": [
        str(Path.home() / r"AppData\Local\Programs\Microsoft VS Code\Code.exe"),
        r"C:\Program Files\Microsoft VS Code\Code.exe",
    ],
    "code": [
        str(Path.home() / r"AppData\Local\Programs\Microsoft VS Code\Code.exe"),
        r"C:\Program Files\Microsoft VS Code\Code.exe",
    ],
    "task manager": ["taskmgr.exe"],
    "taskmgr": ["taskmgr.exe"],
    "settings": ["ms-settings:"],
}

PROTECTED_PROCESSES = {
    "system",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "winlogon.exe",
    "svchost.exe",
    "dwm.exe",
    "explorer.exe",
}

_PENDING_POWER_TOKENS: dict[str, dict[str, Any]] = {}


def _check_control_permission() -> None:
    if not get_setting("perm_windows_control", True):
        raise PermissionError("Windows PC control is currently disabled in Security & Permissions.")


def open_application(app_name: str) -> dict[str, Any]:
    _check_control_permission()
    key = (app_name or "").strip().lower()
    candidates = SAFE_APPS.get(key)

    if not candidates:
        # Try matching partial safe key
        for known_key, paths in SAFE_APPS.items():
            if known_key in key or key in known_key:
                candidates = paths
                key = known_key
                break

    if not candidates:
        raise ValueError(
            f"'{app_name}' is not in the authorized application launch list. "
            f"Supported: {', '.join(sorted(SAFE_APPS.keys()))}"
        )

    for target in candidates:
        if target.startswith("ms-"):
            os.startfile(target)  # type: ignore[attr-defined]
            log_activity("pc_control", "open_app", f"Opened Windows {key}", "ok")
            return {"ok": True, "app": key, "message": f"Opening {key}."}

        if Path(target).exists() or shutil.which(target):
            subprocess.Popen([target], close_fds=True)
            log_activity("pc_control", "open_app", f"Launched {key} ({target})", "ok")
            return {"ok": True, "app": key, "message": f"Opening {key.title()}."}

    raise FileNotFoundError(f"Could not locate installed executable for '{key}'.")


def close_application(app_name: str) -> dict[str, Any]:
    _check_control_permission()
    target = (app_name or "").strip().lower()
    if not target:
        raise ValueError("Please specify an application name to close.")
    if not target.endswith(".exe"):
        aliases = {"chrome": "chrome.exe", "edge": "msedge.exe", "notepad": "notepad.exe", "vscode": "code.exe", "code": "code.exe", "calculator": "calculatorapp.exe", "calc": "calculatorapp.exe"}
        target = aliases.get(target, f"{target}.exe")

    if target in PROTECTED_PROCESSES:
        raise PermissionError(f"Cannot terminate protected Windows system process '{target}'.")

    closed_count = 0
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pname = (proc.info.get("name") or "").lower()
            if pname == target:
                proc.terminate()
                closed_count += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    if closed_count == 0:
        return {"ok": False, "message": f"No running '{target}' windows were found."}
    log_activity("pc_control", "close_app", f"Terminated {closed_count} instance(s) of {target}", "ok")
    return {"ok": True, "closed": closed_count, "message": f"Closed {target} ({closed_count} process)."}


def list_open_windows() -> list[dict[str, Any]]:
    """Enumerate visible top-level desktop windows using Win32 EnumWindows."""
    user32 = ctypes.windll.user32
    windows: list[dict[str, Any]] = []

    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def callback(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip()
                if title and title not in {"Program Manager", "Settings"}:
                    windows.append({"hwnd": int(hwnd), "title": title})
        return True

    user32.EnumWindows(EnumWindowsProc(callback), 0)
    return windows[:25]


def switch_to_window(query: str) -> dict[str, Any]:
    _check_control_permission()
    q = (query or "").strip().lower()
    if not q:
        raise ValueError("Specify a window title or handle to switch to.")

    windows = list_open_windows()
    match = None
    for win in windows:
        if str(win["hwnd"]) == q or q in win["title"].lower():
            match = win
            break

    if not match:
        return {"ok": False, "message": f"No visible window matching '{query}' was found."}

    user32 = ctypes.windll.user32
    hwnd = match["hwnd"]
    SW_RESTORE = 9
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    log_activity("pc_control", "switch_window", f"Switched focus to '{match['title']}'", "ok")
    return {"ok": True, "title": match["title"], "message": f"Switched to {match['title']}."}


def control_volume(action: str, steps: int = 3) -> dict[str, Any]:
    """Control Windows master audio using legitimate Win32 virtual media key events."""
    _check_control_permission()
    act = (action or "").strip().lower()
    VK_VOLUME_MUTE = 0xAD
    VK_VOLUME_DOWN = 0xAE
    VK_VOLUME_UP = 0xAF
    KEYEVENTF_KEYUP = 0x0002
    user32 = ctypes.windll.user32

    def tap(vk: int, count: int = 1) -> None:
        for _ in range(max(1, min(count, 15))):
            user32.keybd_event(vk, 0, 0, 0)
            user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
            time.sleep(0.02)

    if act in {"mute", "unmute", "toggle_mute"}:
        tap(VK_VOLUME_MUTE, 1)
        msg = "Toggled system audio mute."
    elif act in {"up", "increase", "louder"}:
        tap(VK_VOLUME_UP, steps)
        msg = f"Increased system volume ({steps} steps)."
    elif act in {"down", "decrease", "quieter", "lower"}:
        tap(VK_VOLUME_DOWN, steps)
        msg = f"Decreased system volume ({steps} steps)."
    else:
        raise ValueError("Volume action must be 'up', 'down', or 'mute'.")

    log_activity("pc_control", "volume", msg, "ok")
    return {"ok": True, "message": msg}


def take_screenshot() -> dict[str, Any]:
    """Capture desktop screenshot only when screenshot permission is explicitly enabled."""
    _check_control_permission()
    if not get_setting("perm_screenshots", False):
        raise PermissionError(
            "Screenshot permission is disabled. Enable 'Allow Screenshots' in Security & Permissions first."
        )
    filename = f"jarvis_shot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    target = SCREENSHOTS_DIR / filename
    img = ImageGrab.grab(all_screens=True)
    img.save(str(target), format="PNG")
    log_activity("pc_control", "screenshot", f"Saved screenshot {filename}", "ok")
    add_notification("Screenshot Captured", f"Saved to {filename}", "pc_control")
    return {
        "ok": True,
        "filename": filename,
        "path": str(target),
        "url": f"/api/screenshots/{filename}",
        "message": f"Screenshot captured and saved as {filename}.",
    }


def lock_windows_pc() -> dict[str, Any]:
    """Immediately lock the Windows workstation via legitimate user32.LockWorkStation."""
    _check_control_permission()
    log_activity("security", "lock_pc", "Executing Windows LockWorkStation", "ok")
    res = ctypes.windll.user32.LockWorkStation()
    if not res:
        raise OSError("Windows LockWorkStation returned failure.")
    return {"ok": True, "message": "Locking your computer now."}


def request_power_action(action: str) -> dict[str, Any]:
    """Create a short-lived confirmation token; never shut down or restart without explicit confirmation."""
    _check_control_permission()
    act = (action or "").strip().lower()
    if act not in {"shutdown", "restart"}:
        raise ValueError("Power action must be 'shutdown' or 'restart'.")
    token = secrets.token_urlsafe(12)
    _PENDING_POWER_TOKENS[token] = {"action": act, "expires": time.time() + 60}
    prompt = (
        "Are you sure you want to shut down?"
        if act == "shutdown"
        else "Are you sure you want to restart your PC?"
    )
    log_activity("pc_control", f"request_{act}", "Awaiting explicit user confirmation", "warn")
    return {"requires_confirmation": True, "token": token, "action": act, "prompt": prompt}


def confirm_power_action(token: str, confirmed: bool) -> dict[str, Any]:
    pending = _PENDING_POWER_TOKENS.pop(token, None)
    if not pending or time.time() > pending["expires"]:
        return {"ok": False, "message": "Power confirmation expired or invalid. No action taken."}
    if not confirmed:
        log_activity("pc_control", f"cancel_{pending['action']}", "User cancelled power action", "ok")
        return {"ok": False, "cancelled": True, "message": f"{pending['action'].title()} cancelled."}

    act = pending["action"]
    flag = "/s" if act == "shutdown" else "/r"
    log_activity("pc_control", f"execute_{act}", "Confirmed by user; scheduling 5s Windows power command", "warn")
    subprocess.Popen(["shutdown", flag, "/t", "5"], close_fds=True)
    return {
        "ok": True,
        "action": act,
        "message": f"Confirmed. Windows will {act} in 5 seconds (run 'shutdown /a' to abort).",
    }


RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "JARVIS_Assistant"


def get_autostart_status() -> dict[str, Any]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, RUN_VALUE_NAME)
            return {"enabled": True, "command": val}
    except FileNotFoundError:
        return {"enabled": False, "command": ""}


def set_autostart(enabled: bool) -> dict[str, Any]:
    """Register or remove HKCU Run entry strictly when user explicitly toggles auto-start."""
    if enabled:
        import sys

        if getattr(sys, "frozen", False):
            cmd = f'"{sys.executable}"'
        else:
            cmd = f'"{sys.executable}" "{BUNDLE_ROOT / "jarvis.py"}"'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
        set_setting("autostart_windows", True)
        log_activity("settings", "autostart_enabled", "Added JARVIS to HKCU Windows Startup", "ok")
        return {"enabled": True, "command": cmd, "message": "JARVIS will start with Windows."}
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, RUN_VALUE_NAME)
        except FileNotFoundError:
            pass
        set_setting("autostart_windows", False)
        log_activity("settings", "autostart_disabled", "Removed JARVIS from Windows Startup", "ok")
        return {"enabled": False, "command": "", "message": "Removed JARVIS from Windows Startup."}
