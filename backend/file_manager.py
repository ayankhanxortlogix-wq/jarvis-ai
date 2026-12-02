"""Safe local file manager scoped to user-approved folders."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

from .database import get_setting, log_activity

HOME = Path.home()
ALLOWED_ROOTS = [
    HOME / "Desktop",
    HOME / "Documents",
    HOME / "Downloads",
    HOME / "Pictures",
]

BLOCKED_NAMES = {
    ".env",
    ".ssh",
    ".aws",
    ".gnupg",
    "id_rsa",
    "id_ed25519",
    "credentials",
    "ntuser.dat",
    "cookies",
    "login data",
}


def _check_file_permission() -> None:
    if not get_setting("perm_file_access", True):
        raise PermissionError("File manager access is disabled in Security & Permissions.")


def _is_safe_path(target: Path) -> bool:
    resolved = target.resolve()
    name_lower = resolved.name.lower()
    if name_lower in BLOCKED_NAMES or name_lower.endswith((".key", ".pem", ".pfx")):
        return False
    for part in resolved.parts:
        if part.lower() in {".ssh", ".aws", ".gnupg", "appdata"} and "jarvis" not in str(resolved).lower():
            return False
    return any(resolved == root.resolve() or root.resolve() in resolved.parents for root in ALLOWED_ROOTS if root.exists())


def get_quick_roots() -> list[dict[str, str]]:
    return [
        {"name": root.name, "path": str(root)}
        for root in ALLOWED_ROOTS
        if root.exists()
    ]


def list_directory(path_str: str | None = None) -> dict[str, Any]:
    _check_file_permission()
    target = Path(path_str) if path_str else (HOME / "Downloads")
    if not target.exists():
        target = HOME / "Documents" if (HOME / "Documents").exists() else HOME
    if not _is_safe_path(target):
        raise PermissionError("Access outside approved user folders (Desktop, Documents, Downloads, Pictures) is blocked.")
    if not target.is_dir():
        raise NotADirectoryError(f"Not a folder: {target}")

    items: list[dict[str, Any]] = []
    for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if entry.name.startswith(".") or not _is_safe_path(entry):
            continue
        try:
            stat = entry.stat()
            items.append(
                {
                    "name": entry.name,
                    "path": str(entry),
                    "is_dir": entry.is_dir(),
                    "size_kb": round(stat.st_size / 1024, 1) if entry.is_file() else None,
                    "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
                }
            )
        except OSError:
            continue
        if len(items) >= 120:
            break

    parent = str(target.parent) if _is_safe_path(target.parent) else None
    return {"current_path": str(target), "parent_path": parent, "items": items}


def search_local_files(query: str, root_path: str | None = None, limit: int = 30) -> dict[str, Any]:
    _check_file_permission()
    q = (query or "").strip().lower()
    if not q:
        raise ValueError("Please provide a search keyword.")

    roots = [Path(root_path)] if root_path else [r for r in ALLOWED_ROOTS if r.exists()]
    results: list[dict[str, Any]] = []

    for root in roots:
        if not root.exists() or not _is_safe_path(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            # Prune hidden/heavy folders
            dirnames[:] = [
                d for d in dirnames
                if not d.startswith(".") and d.lower() not in {"node_modules", ".venv", "__pycache__", "dist", "build"}
            ]
            current_dir = Path(dirpath)
            if not _is_safe_path(current_dir):
                continue

            for dname in dirnames:
                if q in dname.lower():
                    full = current_dir / dname
                    results.append({"name": dname, "path": str(full), "is_dir": True})
                    if len(results) >= limit:
                        break

            for fname in filenames:
                if q in fname.lower():
                    full = current_dir / fname
                    if _is_safe_path(full):
                        results.append({"name": fname, "path": str(full), "is_dir": False})
                        if len(results) >= limit:
                            break
            if len(results) >= limit:
                break

    log_activity("file_manager", "search", f"Searched '{query}' -> {len(results)} match(es)", "ok")
    return {"query": query, "count": len(results), "results": results}


def open_local_path(path_str: str) -> dict[str, Any]:
    _check_file_permission()
    target = Path(path_str)
    if not target.exists():
        raise FileNotFoundError(f"Path not found: {path_str}")
    if not _is_safe_path(target):
        raise PermissionError("Blocked: path is outside user-approved directories or is protected.")
    os.startfile(str(target))  # type: ignore[attr-defined]
    log_activity("file_manager", "open_path", f"Opened {target.name}", "ok")
    return {"ok": True, "path": str(target), "message": f"Opened {target.name}."}


def read_text_preview(path_str: str, max_chars: int = 8000) -> str:
    _check_file_permission()
    target = Path(path_str)
    if not target.is_file() or not _is_safe_path(target):
        raise PermissionError("Cannot read this file.")
    if target.suffix.lower() not in {".txt", ".md", ".py", ".js", ".html", ".css", ".json", ".csv", ".log"}:
        raise ValueError("Preview/summary is supported for text, markdown, code, JSON, and CSV files.")
    return target.read_text(encoding="utf-8", errors="replace")[:max_chars]
