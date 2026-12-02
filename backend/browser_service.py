"""Safe browser launch and web search helpers."""

from __future__ import annotations

import urllib.parse
import webbrowser
from typing import Any

from .database import log_activity


def open_url(url: str) -> dict[str, Any]:
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("URL cannot be empty.")
    if not cleaned.startswith(("http://", "https://")):
        cleaned = "https://" + cleaned
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Only valid http/https URLs are permitted.")
    webbrowser.open(cleaned, new=2)
    log_activity("browser", "open_url", f"Opened {parsed.netloc}", "ok")
    return {"ok": True, "url": cleaned, "message": f"Opened {cleaned} in your browser."}


def search_web(query: str, engine: str = "google") -> dict[str, Any]:
    q = (query or "").strip()
    if not q:
        raise ValueError("Search query cannot be empty.")
    encoded = urllib.parse.quote_plus(q)
    engines = {
        "google": f"https://www.google.com/search?q={encoded}",
        "youtube": f"https://www.youtube.com/results?search_query={encoded}",
        "github": f"https://github.com/search?q={encoded}",
    }
    target = engines.get(engine.lower(), engines["google"])
    webbrowser.open(target, new=2)
    log_activity("browser", "web_search", f"Searched ({engine}): {q}", "ok")
    return {"ok": True, "url": target, "message": f"Searching {engine.title()} for '{q}'."}
