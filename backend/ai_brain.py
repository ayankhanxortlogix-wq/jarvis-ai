"""JARVIS AI Brain: Bilingual (English + Roman Urdu) Intent Router + Configurable LLM Backend."""

from __future__ import annotations

import ast
import operator
import os
import re
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx

from . import browser_service, file_manager, messaging_service, monitor_service, windows_control
from .database import get_conn, get_setting, log_activity, set_setting, utc_now_iso


def _save_turn(role: str, content: str, source: str = "chat", intent: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO conversations (role, content, source, intent, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (role, content, source, intent, utc_now_iso()),
        )


def get_conversation_history(limit: int = 40) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, role, content, source, intent, created_at FROM conversations ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


def clear_conversation_history() -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM conversations")
    log_activity("ai_brain", "clear_history", "Cleared conversation history", "ok")


def _remember_preference(note: str) -> str:
    prefs = get_setting("user_preferences", {"preferred_name": "Ayan Khan", "tone": "concise", "remembered_notes": []})
    if not isinstance(prefs, dict):
        prefs = {"preferred_name": "Ayan Khan", "tone": "concise", "remembered_notes": []}
    notes = list(prefs.get("remembered_notes") or [])
    if note not in notes:
        notes.append(note)
    prefs["remembered_notes"] = notes[-20:]
    set_setting("user_preferences", prefs)
    log_activity("ai_brain", "remember_preference", note, "ok")
    return f"Saved to your preferences: \"{note}\""


def _add_task_from_text(title: str) -> dict[str, Any]:
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO tasks (title, status, priority, due_date, created_at) VALUES (?, 'pending', 'medium', '', ?)",
            (title.strip(), utc_now_iso()),
        )
        tid = int(cur.lastrowid)
    log_activity("tasks", "create_task", title.strip(), "ok")
    return {"id": tid, "title": title.strip()}


def _strip_wake_prefix(text: str) -> str:
    return re.sub(r"^(?:hey\s+jarvis|jarvis)[,\s:]+", "", text.strip(), flags=re.IGNORECASE).strip()


def _detect_roman_urdu(text: str) -> bool:
    markers = ("kya", "karo", "kholo", "band", "batao", "waqt", "mera", "meri", "dhundo", "bhejo", "likho", "bhai", "kaise", "hai", "hain", "krdo", "chalu")
    words = set(re.findall(r"[a-z]+", text.lower()))
    return len(words.intersection(markers)) >= 1


def _try_execute_action(raw_text: str, allow_actions: bool = True) -> dict[str, Any] | None:
    """
    Match natural English and Roman Urdu operational commands before falling back to general LLM.
    Returns a structured action result dict or None for conversational AI handling.
    """
    text = _strip_wake_prefix(raw_text)
    lower = text.lower().strip()
    urdu = _detect_roman_urdu(lower)

    # 0. Creator / Identity query (always available)
    if re.search(
        r"\b(who\s+(?:built|build|made|created|developed)\s+(?:you|jarvis)|who\s+is\s+your\s+(?:creator|developer|maker|owner)|(?:tumhe|aapko|jarvis\s+ko)\s+kis\s*ne\s+banaya|kisne\s+banaya)\b",
        lower,
    ):
        reply = (
            "Mujhe Ayan Khan ne banaya hai — GoHighLevel Expert aur Front-End Developer."
            if urdu
            else "I was built by Ayan Khan — GoHighLevel Expert & Front-End Developer."
        )
        return {
            "intent": "creator_info",
            "reply": reply,
            "action_result": {
                "creator_name": "Ayan Khan",
                "creator_title": "GoHighLevel Expert & Front-End Developer",
                "creator_image": "/assets/ayan-khan.webp",
            },
        }

    # 1. Date & Time (English + Roman Urdu — safe read-only query)
    if re.search(r"\b(what\s+time|current\s+time|tell\s+me\s+the\s+time|waqt\s+kya|time\s+kya|time\s+batao|what\s+date|today'?s\s+date|aaj\s+kya\s+date)\b", lower):
        now = datetime.now()
        reply = (
            f"Abhi waqt {now.strftime('%I:%M %p')} hai aur aaj {now.strftime('%A, %B %d, %Y')} hai."
            if urdu
            else f"The current time is {now.strftime('%I:%M %p')} on {now.strftime('%A, %B %d, %Y')}."
        )
        return {"intent": "datetime", "reply": reply}

    # Client mode stays strictly Q&A-only: never executes PC/settings mutations
    if not allow_actions:
        return None

    # 2. Lock Windows PC (immediate when explicitly commanded)
    if re.search(r"\b(lock\s+(?:my\s+|the\s+)?(?:pc|computer|laptop|windows|screen)|(?:pc|computer|screen)\s+lock\s*(?:karo|krdo|kardo))\b", lower):
        res = windows_control.lock_windows_pc()
        return {"intent": "lock_pc", "reply": res["message"], "action_result": res}

    # 3. Shutdown / Restart (ALWAYS requires explicit confirmation)
    if re.search(r"\b(shut\s*down|shutdown|power\s*off|band\s+karo\s+(?:pc|computer))\b", lower):
        req = windows_control.request_power_action("shutdown")
        return {"intent": "power_confirm", "reply": req["prompt"], "action_result": req}

    if re.search(r"\b(restart|reboot)\b", lower):
        req = windows_control.request_power_action("restart")
        return {"intent": "power_confirm", "reply": req["prompt"], "action_result": req}

    # 4. System status (CPU / RAM)
    if re.search(r"\b(cpu|ram|memory|system\s+status|battery|pc\s+status|system\s+health)\b", lower) and not re.search(r"\bexplain|what\s+is\b", lower):
        snap = monitor_service.get_system_snapshot()
        bat = f", Battery {snap['battery_percent']}%" if snap["battery_percent"] is not None else ""
        reply = (
            f"CPU load is {snap['cpu_percent']}%, RAM usage is {snap['ram_percent']}% "
            f"({snap['ram_used_gb']} / {snap['ram_total_gb']} GB), Disk {snap['disk_percent']}%{bat}."
        )
        return {"intent": "system_status", "reply": reply, "action_result": snap}

    # 5. Screenshot (permission gated)
    if re.search(r"\b(take\s+(?:a\s+)?screenshot|screenshot\s+(?:lo|lelo|capture)|capture\s+screen)\b", lower):
        try:
            res = windows_control.take_screenshot()
            return {"intent": "screenshot", "reply": res["message"], "action_result": res}
        except PermissionError as exc:
            return {"intent": "permission_denied", "reply": str(exc)}

    # 6. Volume control
    if re.search(r"\b(mute|unmute|volume\s+up|increase\s+volume|louder|volume\s+down|decrease\s+volume|lower\s+volume|awaz\s+(?:kam|zyada|band))\b", lower):
        if any(k in lower for k in ("mute", "unmute", "band")):
            act = "mute"
        elif any(k in lower for k in ("up", "increase", "louder", "zyada")):
            act = "up"
        else:
            act = "down"
        res = windows_control.control_volume(act)
        return {"intent": "volume", "reply": res["message"], "action_result": res}

    # 7. Switch window
    m_sw = re.search(r"(?:switch(?:\s+window)?\s+to|focus\s+on)\s+(.+)", lower)
    if m_sw:
        res = windows_control.switch_to_window(m_sw.group(1))
        return {"intent": "switch_window", "reply": res["message"], "action_result": res}

    # 8. Open application / website / folder
    m_open = re.search(r"^(?:open|launch|start)\s+(.+)$", lower) or re.search(r"^(.+?)\s+(?:kholo|open\s+karo|chalao)$", lower)
    if m_open:
        target = m_open.group(1).strip().strip(".")
        if target in {"downloads", "documents", "desktop", "pictures"}:
            from pathlib import Path

            folder = Path.home() / target.title()
            res = file_manager.open_local_path(str(folder))
            return {"intent": "open_folder", "reply": res["message"], "action_result": res}
        if "." in target and " " not in target:
            res = browser_service.open_url(target)
            return {"intent": "open_url", "reply": res["message"], "action_result": res}
        try:
            res = windows_control.open_application(target)
            return {"intent": "open_app", "reply": res["message"], "action_result": res}
        except (ValueError, FileNotFoundError) as exc:
            return {"intent": "open_app_error", "reply": str(exc)}

    # 9. Close application
    m_close = re.search(r"^(?:close|quit|exit)\s+(.+)$", lower) or re.search(r"^(.+?)\s+(?:band\s+karo|close\s+karo)$", lower)
    if m_close:
        res = windows_control.close_application(m_close.group(1).strip())
        return {"intent": "close_app", "reply": res["message"], "action_result": res}

    # 10. Search local files
    m_search_files = re.search(
        r"(?:search(?:\s+for)?(?:\s+my)?|find)\s+(?:local\s+)?(?:(.+?)\s+)?files?(?:\s+(?:named|for|called)\s+(.+))?",
        lower,
    ) or re.search(r"(.+?)\s+files?\s+(?:dhundo|search\s+karo)", lower)
    if m_search_files and "web" not in lower and "google" not in lower:
        query = (m_search_files.group(2) if m_search_files.lastindex and m_search_files.lastindex >= 2 and m_search_files.group(2) else m_search_files.group(1)) or "project"
        query = query.replace("my ", "").strip()
        res = file_manager.search_local_files(query)
        if res["count"] == 0:
            reply = f"No matching files found for '{query}' in Desktop, Documents, Downloads, or Pictures."
        else:
            top = ", ".join(item["name"] for item in res["results"][:5])
            reply = f"Found {res['count']} match(es) for '{query}': {top}. Check the File Manager module to open them."
        return {"intent": "file_search", "reply": reply, "action_result": res}

    # 11. Web search
    m_web = re.search(r"(?:search\s+(?:google|web|youtube|github)\s+for|google\s+search)\s+(.+)", lower)
    if m_web:
        engine = "youtube" if "youtube" in lower else ("github" if "github" in lower else "google")
        res = browser_service.search_web(m_web.group(1), engine=engine)
        return {"intent": "web_search", "reply": res["message"], "action_result": res}

    # 12. Draft message (NEVER auto-sends)
    m_draft = re.search(
        r"(?:draft|write|compose)\s+(?:an?\s+)?(?:(email|message|whatsapp)\s+)?(?:for|to)\s+([^:]+?)(?:\s+(?:saying|about|that)\s+(.+))?$",
        lower,
    ) or re.search(r"(.+?)\s+ko\s+(?:message|email)\s+(?:draft|likho)\s*(.*)", lower)
    if m_draft:
        if "ko" in lower and m_draft.lastindex == 2:
            recipient = m_draft.group(1).strip().title()
            body = m_draft.group(2).strip() or "Assalam-o-Alaikum, sharing a quick project update with you."
            channel = "email" if "email" in lower else "message"
        else:
            channel = (m_draft.group(1) or "message").strip()
            recipient = m_draft.group(2).strip().title()
            body = (m_draft.group(3) or "").strip() or (
                f"Hi {recipient}, sharing a quick update regarding our current tasks. Let me know when you'd like to review."
            )
        draft = messaging_service.create_draft(
            channel=channel,
            recipient=recipient,
            subject=f"Update for {recipient}",
            body=body,
        )
        reply = (
            f"I've created a {draft['channel']} draft for {draft['recipient']}: \"{draft['body']}\". "
            "Open the Messaging module to edit or explicitly approve before sending."
        )
        return {"intent": "draft_message", "reply": reply, "action_result": draft}

    # 13. Add Task
    m_task = re.search(r"^(?:add|create)\s+(?:a\s+)?task[:\s]+(.+)$", lower)
    if m_task:
        task = _add_task_from_text(m_task.group(1))
        return {"intent": "add_task", "reply": f"Added task: '{task['title']}'.", "action_result": task}

    # 14. Remember user preference
    m_rem = re.search(r"^remember\s+(?:that\s+)?(.+)$", lower)
    if m_rem:
        reply = _remember_preference(m_rem.group(1).strip())
        return {"intent": "remember_preference", "reply": reply}

    return None


_MATH_OPS: dict[type, Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}


def _safe_eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _safe_eval_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        val = _safe_eval_ast(node.operand)
        return val if isinstance(node.op, ast.UAdd) else -val
    if isinstance(node, ast.BinOp) and type(node.op) in _MATH_OPS:
        left = _safe_eval_ast(node.left)
        right = _safe_eval_ast(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 200:
            raise ValueError("Exponent too large.")
        return float(_MATH_OPS[type(node.op)](left, right))
    raise ValueError("Unsupported math syntax.")


def _try_solve_math(text: str) -> str | None:
    """Safely solve direct arithmetic or percentage queries offline."""
    cleaned = _strip_wake_prefix(text).strip().rstrip("?=")
    pct = re.match(r"^(?:what\s+is\s+|calculate\s+)?(\d+(?:\.\d+)?)\s*%\s*of\s*(\d+(?:\.\d+)?)$", cleaned, flags=re.IGNORECASE)
    if pct:
        rate = float(pct.group(1))
        total = float(pct.group(2))
        ans = (rate / 100.0) * total
        formatted = int(ans) if ans.is_integer() else round(ans, 4)
        return f"{rate:g}% of {total:g} is **{formatted:,}**, sir."

    expr = re.sub(r"^(?:what\s+is|calculate|solve|compute)\s+", "", cleaned, flags=re.IGNORECASE).strip()
    expr = expr.replace("^", "**").replace("×", "*").replace("÷", "/")
    if not re.fullmatch(r"[0-9\.\+\-\*\/\(\)\s%]+", expr) or not any(op in expr for op in ("+", "-", "*", "/", "%")):
        return None
    try:
        tree = ast.parse(expr, mode="eval")
        val = _safe_eval_ast(tree)
    except Exception:
        return None
    formatted = f"{int(val):,}" if float(val).is_integer() else f"{val:,.4f}".rstrip("0").rstrip(".")
    return f"The result is **{formatted}**, sir."


def _build_system_prompt() -> str:
    operator_name = str(get_setting("operator_name", "Ayan Khan") or "Ayan Khan").strip()
    prefs = get_setting("user_preferences", {})
    notes = "; ".join(prefs.get("remembered_notes", [])) if isinstance(prefs, dict) else ""
    return (
        f"You are J.A.R.V.I.S. (Just A Rather Very Intelligent System), {operator_name}'s personal Stark-inspired AI assistant, built by Ayan Khan (GoHighLevel Expert & Front-End Developer). "
        "Speak with calm British-inspired composure, crisp precision, subtle wit, and helpfulness ('At your service, sir', 'Right away'). "
        "Answer every general question clearly across science, coding, writing, math, business, and everyday help. "
        "Support English and Urdu/Roman Urdu seamlessly, and never claim to perform local system actions you did not actually execute."
        + (f" Operator preferences: {notes}." if notes else "")
    )


async def _query_smart_cloud_ai(msgs: list[dict[str, str]]) -> str | None:
    """Zero-key cloud AI engine (Pollinations OpenAI-compatible chat endpoint)."""
    if os.environ.get("JARVIS_OFFLINE_ONLY"):
        return None
    async with httpx.AsyncClient(timeout=18.0, follow_redirects=True) as client:
        resp = await client.post(
            "https://text.pollinations.ai/openai",
            headers={"Content-Type": "application/json", "User-Agent": "JARVISDesktopApp/1.0"},
            json={"model": "openai", "messages": msgs, "temperature": 0.5},
        )
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices") or []
        if choices:
            content = (choices[0].get("message", {}).get("content") or "").strip()
            if content:
                return content
    return None


async def _query_wikipedia_summary(user_message: str) -> str | None:
    """Free encyclopedic backup via Wikipedia opensearch + REST summary API."""
    if os.environ.get("JARVIS_OFFLINE_ONLY"):
        return None
    query = re.sub(
        r"^(?:hey\s+jarvis|jarvis|what\s+is|who\s+is|who\s+was|tell\s+me\s+about|explain|define|can\s+you\s+explain|kya\s+hai|kaun\s+hai)\s+",
        "",
        user_message.strip().rstrip("?."),
        flags=re.IGNORECASE,
    ).strip()
    if len(query) < 2:
        return None
    headers = {"User-Agent": "JARVISDesktopApp/1.0 (ayankhanxortlogix@gmail.com)"}
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True, headers=headers) as client:
        search = await client.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "opensearch", "search": query, "limit": 1, "format": "json"},
        )
        if search.status_code != 200:
            return None
        titles = search.json()[1] if len(search.json()) > 1 else []
        if not titles:
            return None
        title = titles[0]
        summary_resp = await client.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(title)}")
        if summary_resp.status_code != 200:
            return None
        extract = (summary_resp.json().get("extract") or "").strip()
        if extract:
            return f"{extract}\n\n— Knowledge source: {title}"
    return None


async def _query_external_llm(user_message: str, history: list[dict[str, Any]]) -> str | None:
    """Query configured LLM provider or automatic zero-key smart_cloud knowledge pipeline."""
    provider = os.environ.get("JARVIS_AI_PROVIDER") or str(get_setting("ai_provider", "smart_cloud"))
    model = os.environ.get("JARVIS_AI_MODEL") or str(get_setting("ai_model", "gpt-4o-mini"))
    system_prompt = _build_system_prompt()

    msgs = [{"role": "system", "content": system_prompt}]
    for h in history[-10:]:
        msgs.append({"role": "assistant" if h["role"] == "assistant" else "user", "content": h["content"]})
    msgs.append({"role": "user", "content": user_message})

    if provider == "openai":
        api_key = os.environ.get("JARVIS_OPENAI_API_KEY", "").strip()
        base_url = os.environ.get("JARVIS_OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        if api_key:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    f"{base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"model": model, "messages": msgs, "temperature": 0.4},
                )
                resp.raise_for_status()
                return resp.json()["choices"][0]["message"]["content"].strip()

    if provider == "groq":
        api_key = os.environ.get("JARVIS_GROQ_API_KEY", "").strip()
        if api_key:
            groq_model = model if "llama" in model or "mixtral" in model else "llama-3.3-70b-versatile"
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"model": groq_model, "messages": msgs, "temperature": 0.4},
                )
                resp.raise_for_status()
                return resp.json()["choices"][0]["message"]["content"].strip()

    if provider == "gemini":
        api_key = os.environ.get("JARVIS_GEMINI_API_KEY", "").strip()
        if api_key:
            gem_model = model if "gemini" in model else "gemini-2.5-flash"
            prompt_text = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in msgs)
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{gem_model}:generateContent",
                    params={"key": api_key},
                    json={"contents": [{"parts": [{"text": prompt_text}]}]},
                )
                resp.raise_for_status()
                return resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()

    if provider == "ollama":
        ollama_url = os.environ.get("JARVIS_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        async with httpx.AsyncClient(timeout=45) as client:
            resp = await client.post(
                f"{ollama_url}/api/chat",
                json={"model": model, "messages": msgs, "stream": False},
            )
            resp.raise_for_status()
            return resp.json()["message"]["content"].strip()

    if provider != "local_fallback":
        try:
            cloud_ans = await _query_smart_cloud_ai(msgs)
            if cloud_ans:
                return cloud_ans
        except Exception:
            pass
        try:
            wiki_ans = await _query_wikipedia_summary(user_message)
            if wiki_ans:
                return wiki_ans
        except Exception:
            pass

    return None


def _local_intelligent_fallback(user_message: str, history: list[dict[str, Any]]) -> str:
    """Built-in contextual fallback when no external LLM API key is configured."""
    lower = user_message.lower().strip()
    urdu = _detect_roman_urdu(lower)

    if any(g in lower for g in ("hello", "hi", "hey", "salam", "assalam", "good morning", "good evening")):
        return (
            "Walaikum Assalam, sir. J.A.R.V.I.S. neural core online hai — batayein Ayan, aaj kaunsa mission run karna hai?"
            if urdu
            else "At your service, sir. J.A.R.V.I.S. core systems are nominal and standing by. How may I assist you today, Ayan?"
        )

    if any(t in lower for t in ("how are you", "status report", "kaisa ho", "theek ho")):
        return (
            "Tamam neural aur Windows telemetry modules 100% nominal hain, sir. Hukam farmaiye."
            if urdu
            else "All cognitive and telemetry diagnostics are green, sir. Ready for your command."
        )

    if "thank" in lower or "shukriya" in lower:
        return (
            "Hamesha khidmat mein hazir hoon, sir."
            if urdu
            else "Always a pleasure, sir. Standing by whenever you need me."
        )

    if "summarize" in lower or "summary" in lower:
        # Summarize text pasted after colon or summarize recent conversation
        if ":" in user_message:
            body = user_message.split(":", 1)[1].strip()
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", body) if s.strip()]
            top = sentences[:3]
            return "Executive brief, sir:\n- " + "\n- ".join(top)
        return "Certainly, sir. Paste the text after 'summarize:' or select any document in File Manager for a concise brief."

    if any(k in lower for k in ("python", "javascript", "html", "css", "bug", "error", "code")):
        return (
            "I'm currently operating in offline telemetry mode, sir (no external OpenAI, Gemini, or Ollama key detected in `.env`). "
            "Configure your preferred AI key in Settings for live deep-code synthesis, or paste the exact stack trace here for diagnostics."
        )

    if history and any(f in lower for f in ("more", "explain", "follow up", "again", "aur batao")):
        last_assistant = next((h["content"] for h in reversed(history) if h["role"] == "assistant"), "")
        if last_assistant:
            return f"Continuing from my previous telemetry note, sir ({last_assistant[:120]}...): connect OpenAI, Gemini, or local Ollama in Settings for deeper multi-turn analysis."

    return (
        "Command receive ho gaya, sir. Full conversational AI ke liye Settings mein OpenAI, Gemini, ya local Ollama connect karein. "
        "Offline Windows commands jaise 'open Chrome', 'what time is it', 'search project files', ya 'draft a message for my manager' turant kaam kar rahe hain."
        if urdu
        else "Understood, sir. I am currently running in autonomous local mode (no external LLM key active in Settings). "
        "All Windows controls, file indexing, messaging drafts, task routines, and voice telemetry are live — add an OpenAI or Gemini key in Settings anytime for full cognitive reasoning."
    )


async def process_user_input(text: str, source: str = "chat", role: str = "admin") -> dict[str, Any]:
    """Process a chat or voice command, execute authorized actions, and persist history."""
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Input cannot be empty.")

    history = get_conversation_history(limit=12)
    _save_turn("user", cleaned, source=source)

    action_out = _try_execute_action(cleaned, allow_actions=(role == "admin"))
    if action_out:
        reply = action_out["reply"]
        intent = action_out["intent"]
        _save_turn("assistant", reply, source=source, intent=intent)
        return {
            "reply": reply,
            "intent": intent,
            "action_result": action_out.get("action_result"),
        }

    math_ans = _try_solve_math(cleaned)
    if math_ans:
        _save_turn("assistant", math_ans, source=source, intent="math")
        return {"reply": math_ans, "intent": "math", "action_result": None}

    # Try configured LLM or built-in smart_cloud + Wikipedia knowledge, else graceful local fallback
    llm_reply = None
    try:
        llm_reply = await _query_external_llm(cleaned, history)
    except Exception:
        try:
            llm_reply = await _query_wikipedia_summary(cleaned)
        except Exception:
            llm_reply = None

    reply = llm_reply or _local_intelligent_fallback(cleaned, history)
    _save_turn("assistant", reply, source=source, intent="ai_chat")
    return {"reply": reply, "intent": "ai_chat", "action_result": None}
