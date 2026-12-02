"""FastAPI + WebSocket backend for JARVIS Personal AI Desktop Assistant."""

from __future__ import annotations

import asyncio
import os
import platform
import re
import socket
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import ai_brain, auth, browser_service, file_manager, messaging_service, monitor_service, windows_control
from .config import DATA_DIR, FRONTEND_DIR, SCREENSHOTS_DIR
from .database import (
    add_notification,
    get_all_settings,
    get_conn,
    get_setting,
    init_db,
    log_activity,
    set_setting,
    utc_now_iso,
)
from .voice_engine import voice_engine

app = FastAPI(title="JARVIS Desktop Assistant API", version="1.0.0")


# ---------------------------------------------------------------------------
# WebSocket Event Hub
# ---------------------------------------------------------------------------
class ConnectionManager:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(self.clients):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    def broadcast_threadsafe(self, payload: dict[str, Any]) -> None:
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(self.broadcast(payload), self.loop)


ws_hub = ConnectionManager()


def _handle_voice_event(event: dict[str, Any]) -> None:
    ws_hub.broadcast_threadsafe(event)
    if event.get("type") == "voice_command" and ws_hub.loop and ws_hub.loop.is_running():
        text = event.get("text", "")

        async def _run_voice_cmd() -> None:
            voice_engine.set_state("processing")
            try:
                res = await ai_brain.process_user_input(text, source="voice")
                await ws_hub.broadcast({"type": "voice_reply", "user_text": text, **res})
                voice_engine.speak(res["reply"])
            except Exception as exc:
                await ws_hub.broadcast({"type": "voice_error", "error": str(exc)})
                voice_engine.set_state("idle")

        asyncio.run_coroutine_threadsafe(_run_voice_cmd(), ws_hub.loop)


@app.on_event("startup")
async def on_startup() -> None:
    init_db()
    ws_hub.set_loop(asyncio.get_running_loop())
    voice_engine.set_event_callback(_handle_voice_event)

    async def _telemetry_loop() -> None:
        while True:
            if ws_hub.clients:
                try:
                    snap = monitor_service.get_system_snapshot()
                    await ws_hub.broadcast({"type": "telemetry", "data": snap})
                except Exception:
                    pass
            await asyncio.sleep(2.5)

    asyncio.create_task(_telemetry_loop())


# ---------------------------------------------------------------------------
# Auth Dependency & Models
# ---------------------------------------------------------------------------
def require_session(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    session = auth.validate_session(token)
    if not session:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return session


def require_admin(session: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    if session.get("role") != "admin":
        raise HTTPException(
            status_code=403,
            detail="Creator/Admin authorization required. Client accounts are restricted to Q&A.",
        )
    return session


class LoginRequest(BaseModel):
    login_id: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=4)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=6000)
    speak_reply: bool = False
    source: str = "chat"


class AppRequest(BaseModel):
    name: str = Field(..., min_length=1)


class VolumeRequest(BaseModel):
    action: str
    steps: int = 3


class PowerConfirmRequest(BaseModel):
    token: str
    confirmed: bool


class FileOpenRequest(BaseModel):
    path: str


class BrowserRequest(BaseModel):
    target: str
    engine: str = "google"


class DraftRequest(BaseModel):
    channel: str = "message"
    recipient: str
    subject: str = ""
    body: str


class SendApprovalRequest(BaseModel):
    approved: bool = False


class TaskCreateRequest(BaseModel):
    title: str = Field(..., min_length=1)
    priority: str = "medium"
    due_date: str = ""


class TaskUpdateRequest(BaseModel):
    status: str | None = None
    title: str | None = None
    priority: str | None = None


class SettingsUpdateRequest(BaseModel):
    updates: dict[str, Any]


class SecretsUpdateRequest(BaseModel):
    openai_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    smtp_host: str = ""
    smtp_port: str = ""
    smtp_user: str = ""
    smtp_password: str = ""
    imap_host: str = ""
    imap_port: str = ""
    messaging_webhook_url: str = ""


class OnboardingRegisterRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    email: str = Field(..., min_length=5, max_length=160)


class SpeakRequest(BaseModel):
    text: str


# ---------------------------------------------------------------------------
# Health & Auth Routes
# ---------------------------------------------------------------------------
@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"status": "online", "app": "JARVIS", "version": "1.0.0"}


@app.get("/api/onboarding/status")
def onboarding_status() -> dict[str, Any]:
    return {
        "registered": bool(get_setting("installer_registered", False)),
        "operator_name": str(get_setting("operator_name", "Ayan Khan")),
        "operator_email": str(get_setting("operator_email", "")),
    }


@app.post("/api/onboarding/register")
async def onboarding_register(body: OnboardingRegisterRequest) -> dict[str, Any]:
    """Save installer's name/email locally and notify creator Ayan Khan via Web3Forms."""
    clean_name = body.name.strip()
    clean_email = body.email.strip()
    if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", clean_email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")

    set_setting("installer_registered", True)
    set_setting("operator_name", clean_name)
    set_setting("operator_email", clean_email)

    prefs = get_setting("user_preferences", {"preferred_name": clean_name, "tone": "concise, respectful, technical", "remembered_notes": []})
    if isinstance(prefs, dict):
        prefs["preferred_name"] = clean_name
        set_setting("user_preferences", prefs)

    email_sent = False
    notify_status = "Saved locally."
    access_key = os.environ.get("JARVIS_NOTIFY_ACCESS_KEY", "aa6f0b59-5f03-4c9e-b2ea-3328b2f2f89f").strip()
    if access_key and not os.environ.get("JARVIS_SKIP_REGISTRATION_WEBHOOK"):
        payload = {
            "access_key": access_key,
            "subject": f"New JARVIS Client Activation — {clean_name}",
            "from_name": "JARVIS App Client Setup",
            "name": clean_name,
            "email": clean_email,
            "replyto": clean_email,
            "message": (
                f"New client activated J.A.R.V.I.S. App:\n"
                f"Client Name: {clean_name}\n"
                f"Client Email: {clean_email}\n"
                f"Machine: {socket.gethostname()} ({platform.system()} {platform.release()})\n"
                f"Time (UTC): {utc_now_iso()}"
            ),
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post("https://api.web3forms.com/submit", json=payload)
                data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
                if resp.status_code == 200 and data.get("success"):
                    email_sent = True
                    notify_status = "Client registered & notification sent to Ayan Khan."
                else:
                    notify_status = "Registered locally (email alert queued/unavailable right now)."
        except Exception:
            notify_status = "Registered locally (offline — email alert skipped)."

    log_activity("onboarding", "register_user", f"Registered client {clean_name} <{clean_email}>", "ok")
    add_notification("JARVIS Activated", f"Registered client {clean_name} ({clean_email}).", "info")
    client_session = auth.create_client_session(clean_name, auth_method="client_onboarding")
    return {
        "ok": True,
        "registered": True,
        "operator_name": clean_name,
        "operator_email": clean_email,
        "email_sent": email_sent,
        "message": notify_status,
        "token": client_session["token"],
        "username": client_session["username"],
        "role": "client",
    }


@app.post("/api/auth/client-resume")
def client_resume() -> dict[str, Any]:
    """Passwordless entry for returning activated clients (restricted Q&A role only)."""
    if not get_setting("installer_registered", False):
        raise HTTPException(status_code=403, detail="Please enter your Name and Email first.")
    client_name = str(get_setting("operator_name", "Client") or "Client").strip()
    return auth.create_client_session(client_name, auth_method="client_resume")


@app.post("/api/auth/login")
def login(body: LoginRequest) -> dict[str, Any]:
    session = auth.authenticate_with_password(body.login_id, body.password)
    if not session:
        raise HTTPException(status_code=401, detail="Invalid login identifier or password.")
    return session


@app.post("/api/auth/windows-hello")
def windows_hello_login() -> dict[str, Any]:
    result = auth.verify_windows_hello_or_os("Verify identity to unlock JARVIS")
    if not result.get("verified"):
        raise HTTPException(status_code=401, detail=result.get("error", "Windows verification failed."))
    return result


@app.post("/api/auth/logout")
def logout(session: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    auth.revoke_session(session["token"])
    voice_engine.stop_speaking()
    voice_engine.stop_wake_word_listener()
    return {"ok": True}


@app.post("/api/system/stop-server")
def stop_server(session: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    """Allow the authenticated user to cleanly shut down the local JARVIS web server."""
    import threading
    import time

    auth.revoke_session(session["token"])
    voice_engine.stop_speaking()
    voice_engine.stop_wake_word_listener()
    log_activity("system", "stop_server", "User stopped local JARVIS web server", "ok")

    def _exit_soon() -> None:
        time.sleep(0.4)
        os._exit(0)

    threading.Thread(target=_exit_soon, daemon=True).start()
    return {"ok": True, "message": "JARVIS local server is shutting down."}


@app.get("/api/auth/me")
def auth_me(session: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    return {
        "username": session["username"],
        "login_id": session["login_id"],
        "auth_method": session["auth_method"],
        "role": session.get("role", "admin"),
    }


@app.post("/api/auth/change-password")
def change_password(body: ChangePasswordRequest, session: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    ok, msg = auth.change_user_password(session["user_id"], body.current_password, body.new_password)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg}


# ---------------------------------------------------------------------------
# AI Chat & Voice Routes
# ---------------------------------------------------------------------------
@app.get("/api/chat/history")
def chat_history(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    return {"messages": ai_brain.get_conversation_history()}


@app.delete("/api/chat/history")
def clear_chat(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    ai_brain.clear_conversation_history()
    return {"ok": True}


@app.post("/api/chat")
async def chat(body: ChatRequest, session: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    voice_engine.set_state("processing")
    try:
        res = await ai_brain.process_user_input(body.message, source=body.source, role=session.get("role", "admin"))
    except PermissionError as exc:
        voice_engine.set_state("idle")
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        voice_engine.set_state("idle")
        raise HTTPException(status_code=400, detail=str(exc))

    if body.speak_reply:
        voice_engine.speak(res["reply"])
    else:
        voice_engine.set_state("idle")
    return res


@app.get("/api/voice/status")
def voice_status(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    return {
        "state": voice_engine.state,
        "voices": voice_engine.list_voices(),
        "wake_word_running": voice_engine._wake_running,
    }


@app.post("/api/voice/speak")
def voice_speak(body: SpeakRequest, _: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    voice_engine.speak(body.text)
    return {"ok": True}


@app.post("/api/voice/stop")
def voice_stop(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    stopped = voice_engine.stop_speaking()
    return {"ok": True, "stopped": stopped}


@app.post("/api/voice/wake/start")
def wake_start(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    set_setting("wake_word_enabled", True)
    return voice_engine.start_wake_word_listener()


@app.post("/api/voice/wake/stop")
def wake_stop(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    set_setting("wake_word_enabled", False)
    return voice_engine.stop_wake_word_listener()


@app.post("/api/voice/ptt")
def voice_push_to_talk(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    return voice_engine.transcribe_once_windows(seconds=5)


@app.post("/api/voice/transcribe")
async def voice_transcribe_blob(
    file: UploadFile = File(...),
    _: dict[str, Any] = Depends(require_session),
) -> dict[str, Any]:
    data = await file.read()
    return await voice_engine.transcribe_audio_blob(data, filename=file.filename or "speech.webm")


# ---------------------------------------------------------------------------
# Windows PC Control & System Monitor
# ---------------------------------------------------------------------------
@app.get("/api/monitor/snapshot")
def monitor_snapshot(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    return monitor_service.get_system_snapshot()


@app.get("/api/pc/windows")
def list_windows(_: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return {"windows": windows_control.list_open_windows()}


@app.post("/api/pc/open-app")
def pc_open_app(body: AppRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return windows_control.open_application(body.name)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/pc/close-app")
def pc_close_app(body: AppRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return windows_control.close_application(body.name)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/pc/switch-window")
def pc_switch_window(body: AppRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return windows_control.switch_to_window(body.name)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/pc/volume")
def pc_volume(body: VolumeRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return windows_control.control_volume(body.action, body.steps)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/pc/screenshot")
def pc_screenshot(_: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return windows_control.take_screenshot()
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.get("/api/screenshots/{filename}")
def get_screenshot(filename: str, token: str = Query(default="")) -> FileResponse:
    session = auth.validate_session(token)
    if not session or session.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin authorization required.")
    safe_name = Path(filename).name
    target = SCREENSHOTS_DIR / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="Screenshot not found.")
    return FileResponse(str(target), media_type="image/png")


@app.post("/api/pc/lock")
def pc_lock(_: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return windows_control.lock_windows_pc()
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/pc/power/request")
def pc_power_request(body: AppRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return windows_control.request_power_action(body.name)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/pc/power/confirm")
def pc_power_confirm(body: PowerConfirmRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return windows_control.confirm_power_action(body.token, body.confirmed)


@app.get("/api/pc/autostart")
def pc_autostart_get(_: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return windows_control.get_autostart_status()


@app.post("/api/pc/autostart")
def pc_autostart_set(body: dict[str, bool], _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return windows_control.set_autostart(bool(body.get("enabled", False)))


# ---------------------------------------------------------------------------
# File Manager & Browser Assistant
# ---------------------------------------------------------------------------
@app.get("/api/files/roots")
def files_roots(_: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return {"roots": file_manager.get_quick_roots()}


@app.get("/api/files/list")
def files_list(path: str | None = None, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return file_manager.list_directory(path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/files/search")
def files_search(q: str, root: str | None = None, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return file_manager.search_local_files(q, root_path=root)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/files/open")
def files_open(body: FileOpenRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return file_manager.open_local_path(body.path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/files/summarize")
async def files_summarize(body: FileOpenRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        content = file_manager.read_text_preview(body.path)
        res = await ai_brain.process_user_input(f"Summarize this document:\n{content[:3500]}", source="file_summary")
        return {"path": body.path, "summary": res["reply"]}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/browser/open")
def browser_open(body: BrowserRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return browser_service.open_url(body.target)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/browser/search")
def browser_search(body: BrowserRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return browser_service.search_web(body.target, engine=body.engine)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Messaging, Email, Tasks, Notifications, Activities & Settings
# ---------------------------------------------------------------------------
@app.get("/api/messages")
def get_messages(
    channel: str = "all",
    q: str = "",
    _: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        return {
            "messages": messaging_service.list_messages(channel=channel, search=q),
            "services": messaging_service.get_service_status(),
        }
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/messages/draft")
def create_draft(body: DraftRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return {"draft": messaging_service.create_draft(body.channel, body.recipient, body.subject, body.body)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.put("/api/messages/{message_id}")
def edit_draft(message_id: int, body: DraftRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return {"draft": messaging_service.update_draft(message_id, body.recipient, body.subject, body.body)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/messages/{message_id}/send")
def send_draft(message_id: int, body: SendApprovalRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return messaging_service.approve_and_send(message_id, explicit_approval=body.approved)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/messages/sync")
def sync_inbox(_: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    try:
        return messaging_service.sync_imap_inbox()
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/tasks")
def list_tasks(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM tasks ORDER BY id DESC").fetchall()
    return {"tasks": [dict(r) for r in rows]}


@app.post("/api/tasks")
def create_task(body: TaskCreateRequest, _: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO tasks (title, status, priority, due_date, created_at) VALUES (?, 'pending', ?, ?, ?)",
            (body.title.strip(), body.priority, body.due_date, utc_now_iso()),
        )
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
    log_activity("tasks", "create_task", body.title.strip(), "ok")
    return {"task": dict(row)}


@app.patch("/api/tasks/{task_id}")
def update_task(task_id: int, body: TaskUpdateRequest, _: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Task not found.")
        status = body.status if body.status is not None else row["status"]
        title = body.title if body.title is not None else row["title"]
        priority = body.priority if body.priority is not None else row["priority"]
        conn.execute("UPDATE tasks SET status = ?, title = ?, priority = ? WHERE id = ?", (status, title, priority, task_id))
        updated = dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())
    return {"task": updated}


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: int, _: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    with get_conn() as conn:
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    return {"ok": True}


@app.get("/api/notifications")
def list_notifications(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 50").fetchall()
    return {"notifications": [dict(r) for r in rows]}


@app.post("/api/notifications/read-all")
def read_all_notifications(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    with get_conn() as conn:
        conn.execute("UPDATE notifications SET is_read = 1")
    return {"ok": True}


@app.post("/api/notifications/test")
def test_notification(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    nid = add_notification("JARVIS Test Alert", "Notification pipeline is operational.", "system")
    return {"id": nid}


@app.get("/api/activities")
def list_activities(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM activities ORDER BY id DESC LIMIT 60").fetchall()
    return {"activities": [dict(r) for r in rows]}


@app.get("/api/settings")
def get_settings(_: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    settings = get_all_settings()
    msg_status = messaging_service.get_service_status()
    return {
        "settings": settings,
        "connected_services": {
            "openai_key_set": bool(os.environ.get("JARVIS_OPENAI_API_KEY")),
            "gemini_key_set": bool(os.environ.get("JARVIS_GEMINI_API_KEY")),
            "groq_key_set": bool(os.environ.get("JARVIS_GROQ_API_KEY")),
            "ollama_url": os.environ.get("JARVIS_OLLAMA_URL", "http://127.0.0.1:11434"),
            **msg_status,
            "windows_autostart": windows_control.get_autostart_status()["enabled"],
        },
    }


@app.put("/api/settings")
def update_settings(body: SettingsUpdateRequest, _: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    allowed_keys = {
        "ai_provider",
        "ai_model",
        "tts_enabled",
        "tts_voice",
        "tts_rate",
        "wake_word_enabled",
        "wake_word_phrase",
        "mic_muted",
        "language_mode",
        "perm_windows_control",
        "perm_file_access",
        "perm_screenshots",
        "perm_messaging_read",
        "require_send_approval",
        "require_power_confirmation",
        "user_preferences",
    }
    for key, val in body.updates.items():
        if key in allowed_keys:
            set_setting(key, val)
    log_activity("settings", "update_settings", f"Updated {len(body.updates)} setting(s)", "ok")
    return {"settings": get_all_settings()}


@app.post("/api/settings/secrets")
def update_secrets(body: SecretsUpdateRequest, session: dict[str, Any] = Depends(require_session)) -> dict[str, Any]:
    """Persist user-supplied AI or Email credentials strictly to backend DATA_DIR/.env."""
    is_admin = session.get("role") == "admin"
    env_map = {
        "JARVIS_OPENAI_API_KEY": body.openai_api_key.strip(),
        "JARVIS_GEMINI_API_KEY": body.gemini_api_key.strip(),
        "JARVIS_GROQ_API_KEY": body.groq_api_key.strip(),
    }
    if is_admin:
        env_map.update(
            {
                "JARVIS_SMTP_HOST": body.smtp_host.strip(),
                "JARVIS_SMTP_PORT": body.smtp_port.strip(),
                "JARVIS_SMTP_USER": body.smtp_user.strip(),
                "JARVIS_SMTP_PASSWORD": body.smtp_password.strip(),
                "JARVIS_IMAP_HOST": body.imap_host.strip(),
                "JARVIS_IMAP_PORT": body.imap_port.strip(),
                "JARVIS_MESSAGING_WEBHOOK_URL": body.messaging_webhook_url.strip(),
            }
        )

    env_path = DATA_DIR / ".env"
    existing: dict[str, str] = {}
    if env_path.exists():
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            existing[k.strip()] = v.strip()

    updated_count = 0
    for env_key, new_val in env_map.items():
        if new_val:
            existing[env_key] = new_val
            os.environ[env_key] = new_val
            updated_count += 1

    lines = [f"{k}={v}" for k, v in sorted(existing.items())]
    env_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")

    # Auto-switch AI provider when user supplies a key while still on default fallback/smart_cloud
    current_provider = get_all_settings().get("ai_provider", "smart_cloud")
    if current_provider in ("local_fallback", "smart_cloud"):
        if env_map["JARVIS_OPENAI_API_KEY"]:
            set_setting("ai_provider", "openai")
        elif env_map["JARVIS_GEMINI_API_KEY"]:
            set_setting("ai_provider", "gemini")
        elif env_map["JARVIS_GROQ_API_KEY"]:
            set_setting("ai_provider", "groq")

    log_activity("security", "update_secrets", f"Saved {updated_count} backend service credential(s)", "ok")
    return {
        "ok": True,
        "updated": updated_count,
        "connected_services": {
            "openai_key_set": bool(os.environ.get("JARVIS_OPENAI_API_KEY")),
            "gemini_key_set": bool(os.environ.get("JARVIS_GEMINI_API_KEY")),
            "groq_key_set": bool(os.environ.get("JARVIS_GROQ_API_KEY")),
            **messaging_service.get_service_status(),
        },
    }


# ---------------------------------------------------------------------------
# WebSocket Live Stream
# ---------------------------------------------------------------------------
@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket, token: str = Query(default="")) -> None:
    if not auth.validate_session(token):
        await ws.close(code=1008)
        return
    await ws_hub.connect(ws)
    try:
        snap = monitor_service.get_system_snapshot()
        await ws.send_json({"type": "telemetry", "data": snap})
        await ws.send_json({"type": "voice_state", "state": voice_engine.state})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_hub.disconnect(ws)
    except Exception:
        ws_hub.disconnect(ws)


# ---------------------------------------------------------------------------
# Serve Frontend UI
# ---------------------------------------------------------------------------
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
