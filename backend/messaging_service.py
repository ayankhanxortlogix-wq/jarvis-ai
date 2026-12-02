"""Messaging and Email assistant with strict explicit-user-approval before sending."""

from __future__ import annotations

import email as email_pkg
import imaplib
import os
import smtplib
from email.message import EmailMessage
from typing import Any

import httpx

from .database import add_notification, get_conn, get_setting, log_activity, utc_now_iso


def get_service_status() -> dict[str, Any]:
    smtp_ready = bool(os.environ.get("JARVIS_SMTP_HOST") and os.environ.get("JARVIS_SMTP_USER") and os.environ.get("JARVIS_SMTP_PASSWORD"))
    imap_ready = bool(os.environ.get("JARVIS_IMAP_HOST") and os.environ.get("JARVIS_SMTP_USER") and os.environ.get("JARVIS_SMTP_PASSWORD"))
    webhook_ready = bool(os.environ.get("JARVIS_MESSAGING_WEBHOOK_URL"))
    return {
        "smtp_configured": smtp_ready,
        "imap_configured": imap_ready,
        "webhook_configured": webhook_ready,
    }


def list_messages(channel: str | None = None, search: str | None = None) -> list[dict[str, Any]]:
    if not get_setting("perm_messaging_read", True):
        raise PermissionError("Messaging read permission is disabled in Security & Permissions.")

    clauses: list[str] = []
    params: list[Any] = []
    if channel and channel != "all":
        clauses.append("channel = ?")
        params.append(channel)
    if search:
        q = f"%{search.strip()}%"
        clauses.append("(recipient LIKE ? OR subject LIKE ? OR body LIKE ?)")
        params.extend([q, q, q])

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM messages {where} ORDER BY id DESC LIMIT 100",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def create_draft(channel: str, recipient: str, subject: str, body: str) -> dict[str, Any]:
    ch = (channel or "message").strip().lower()
    if ch not in {"email", "message", "whatsapp"}:
        ch = "message"
    if not recipient.strip() or not body.strip():
        raise ValueError("Recipient and message body are required.")

    now = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO messages (channel, recipient, subject, body, direction, status, approved_by_user, created_at)
            VALUES (?, ?, ?, ?, 'outbound', 'draft', 0, ?)
            """,
            (ch, recipient.strip(), subject.strip(), body.strip(), now),
        )
        msg_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()

    log_activity("messaging", "create_draft", f"Drafted {ch} for {recipient.strip()} (not sent)", "ok")
    add_notification("Draft Ready for Review", f"Draft to {recipient.strip()} awaits your approval.", "messaging")
    return dict(row)


def update_draft(message_id: int, recipient: str, subject: str, body: str) -> dict[str, Any]:
    with get_conn() as conn:
        existing = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        if not existing:
            raise ValueError("Message draft not found.")
        conn.execute(
            """
            UPDATE messages SET recipient = ?, subject = ?, body = ?, status = 'draft', approved_by_user = 0
            WHERE id = ?
            """,
            (recipient.strip(), subject.strip(), body.strip(), message_id),
        )
        updated = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
    log_activity("messaging", "edit_draft", f"Edited draft #{message_id}", "ok")
    return dict(updated)


def approve_and_send(message_id: int, explicit_approval: bool) -> dict[str, Any]:
    """Never send messages automatically. Requires explicit_approval=True from the user."""
    if not explicit_approval:
        raise PermissionError("Explicit user approval is required before sending any message.")

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        if not row:
            raise ValueError("Draft not found.")
        msg = dict(row)

    channel = msg["channel"]
    delivery_status = "approved_not_configured"
    detail_note = ""

    if channel == "email":
        host = os.environ.get("JARVIS_SMTP_HOST", "")
        port = int(os.environ.get("JARVIS_SMTP_PORT", "587") or "587")
        user = os.environ.get("JARVIS_SMTP_USER", "")
        pwd = os.environ.get("JARVIS_SMTP_PASSWORD", "")

        if host and user and pwd:
            try:
                em = EmailMessage()
                em["From"] = user
                em["To"] = msg["recipient"]
                em["Subject"] = msg["subject"] or "Message from Ayan Khan"
                em.set_content(msg["body"])
                with smtplib.SMTP(host, port, timeout=15) as smtp:
                    smtp.starttls()
                    smtp.login(user, pwd)
                    smtp.send_message(em)
                delivery_status = "sent"
                detail_note = f"Delivered via SMTP ({host}) to {msg['recipient']}."
            except Exception as exc:
                delivery_status = "failed"
                detail_note = f"SMTP delivery failed: {exc}"
        else:
            delivery_status = "approved_not_configured"
            detail_note = (
                "Approved by user, but SMTP is not configured in .env "
                "(set JARVIS_SMTP_HOST, JARVIS_SMTP_USER, JARVIS_SMTP_PASSWORD for live email delivery)."
            )
    else:
        webhook_url = os.environ.get("JARVIS_MESSAGING_WEBHOOK_URL", "")
        if webhook_url:
            try:
                resp = httpx.post(
                    webhook_url,
                    json={
                        "channel": channel,
                        "recipient": msg["recipient"],
                        "subject": msg["subject"],
                        "body": msg["body"],
                    },
                    timeout=12,
                )
                if 200 <= resp.status_code < 300:
                    delivery_status = "sent"
                    detail_note = f"Delivered via connected messaging webhook ({resp.status_code})."
                else:
                    delivery_status = "failed"
                    detail_note = f"Webhook returned HTTP {resp.status_code}."
            except Exception as exc:
                delivery_status = "failed"
                detail_note = f"Webhook delivery error: {exc}"
        else:
            delivery_status = "approved_not_configured"
            detail_note = (
                "Approved by user, but no external messaging API/webhook is configured "
                "(set JARVIS_MESSAGING_WEBHOOK_URL in .env to send via a connected service)."
            )

    with get_conn() as conn:
        conn.execute(
            "UPDATE messages SET status = ?, approved_by_user = 1 WHERE id = ?",
            (delivery_status, message_id),
        )
        updated = dict(conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone())

    log_activity("messaging", "send_message", f"#{message_id} -> {delivery_status}: {detail_note}", "ok" if delivery_status == "sent" else "warn")
    return {"message": updated, "delivery_status": delivery_status, "detail": detail_note}


def sync_imap_inbox(limit: int = 10) -> dict[str, Any]:
    if not get_setting("perm_messaging_read", True):
        raise PermissionError("Messaging read permission is disabled.")
    host = os.environ.get("JARVIS_IMAP_HOST", "")
    port = int(os.environ.get("JARVIS_IMAP_PORT", "993") or "993")
    user = os.environ.get("JARVIS_SMTP_USER", "")
    pwd = os.environ.get("JARVIS_SMTP_PASSWORD", "")
    if not (host and user and pwd):
        return {"synced": 0, "configured": False, "detail": "IMAP is not configured in .env (JARVIS_IMAP_HOST / JARVIS_SMTP_USER / JARVIS_SMTP_PASSWORD)."}

    synced = 0
    with imaplib.IMAP4_SSL(host, port) as imap:
        imap.login(user, pwd)
        imap.select("INBOX")
        _, data = imap.search(None, "ALL")
        ids = data[0].split()[-limit:]
        for msg_num in reversed(ids):
            _, msg_data = imap.fetch(msg_num, "(RFC822)")
            raw = msg_data[0][1]
            parsed = email_pkg.message_from_bytes(raw)
            sender = str(parsed.get("From", "Unknown"))
            subject = str(parsed.get("Subject", "(No Subject)"))
            body = ""
            if parsed.is_multipart():
                for part in parsed.walk():
                    if part.get_content_type() == "text/plain":
                        body = part.get_payload(decode=True).decode("utf-8", errors="replace")
                        break
            else:
                body = parsed.get_payload(decode=True).decode("utf-8", errors="replace")
            with get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO messages (channel, recipient, subject, body, direction, status, approved_by_user, created_at)
                    VALUES ('email', ?, ?, ?, 'inbound', 'received', 1, ?)
                    """,
                    (sender[:120], subject[:180], body[:1500], utc_now_iso()),
                )
            synced += 1
    log_activity("messaging", "imap_sync", f"Synced {synced} inbox emails", "ok")
    return {"synced": synced, "configured": True, "detail": f"Synced {synced} recent emails."}
