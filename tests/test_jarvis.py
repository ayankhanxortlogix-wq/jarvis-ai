"""Automated security and functional tests for JARVIS."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Isolate test database in temp/data folder before importing backend modules
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("jarvis_test_data")
    os.environ["JARVIS_DATA_DIR"] = str(data_dir)

    from backend.app import app
    from backend.database import init_db

    init_db()
    with TestClient(app) as c:
        yield c


def test_no_hardcoded_secrets_in_frontend():
    frontend_dir = PROJECT_ROOT / "frontend"
    for fpath in frontend_dir.iterdir():
        if fpath.is_file():
            content = fpath.read_text(encoding="utf-8")
            assert "0310" not in content, f"Plaintext password found in {fpath.name}"
            assert "JARVIS_OPENAI_API_KEY" not in content or "env" in content.lower()


def test_auth_login_and_password_change(client: TestClient):
    # Unauthenticated request blocked
    assert client.get("/api/monitor/snapshot").status_code == 401

    # Wrong password rejected
    bad = client.post("/api/auth/login", json={"login_id": "Jarvis", "password": "wrong"})
    assert bad.status_code == 401

    # Valid login succeeds
    ok = client.post("/api/auth/login", json={"login_id": "Jarvis", "password": os.environ.get("JARVIS_TEST_INIT_PW", "0310")})
    assert ok.status_code == 200
    data = ok.json()
    assert data["username"] == "Ayan Khan"
    token = data["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Change password
    chg = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"current_password": "0310", "new_password": "jarvis-new-99"},
    )
    assert chg.status_code == 200

    # Old password no longer works
    old_try = client.post("/api/auth/login", json={"login_id": "Jarvis", "password": "0310"})
    assert old_try.status_code == 401

    # New password works
    new_try = client.post("/api/auth/login", json={"login_id": "Jarvis", "password": "jarvis-new-99"})
    assert new_try.status_code == 200


def test_power_confirmation_gate_and_screenshot_permission(client: TestClient):
    login = client.post("/api/auth/login", json={"login_id": "Jarvis", "password": "jarvis-new-99"})
    headers = {"Authorization": f"Bearer {login.json()['token']}"}

    # Shutdown must require confirmation
    req = client.post("/api/pc/power/request", headers=headers, json={"name": "shutdown"})
    assert req.status_code == 200
    body = req.json()
    assert body["requires_confirmation"] is True
    assert "sure" in body["prompt"].lower()

    # Cancelling confirmation does not shut down
    cancel = client.post(
        "/api/pc/power/confirm",
        headers=headers,
        json={"token": body["token"], "confirmed": False},
    )
    assert cancel.status_code == 200
    assert cancel.json()["cancelled"] is True

    # Screenshot blocked when perm_screenshots is False by default
    shot = client.post("/api/pc/screenshot", headers=headers)
    assert shot.status_code == 403


def test_messaging_approval_gate_and_tasks(client: TestClient):
    login = client.post("/api/auth/login", json={"login_id": "Jarvis", "password": "jarvis-new-99"})
    headers = {"Authorization": f"Bearer {login.json()['token']}"}

    # Draft creation
    draft_resp = client.post(
        "/api/messages/draft",
        headers=headers,
        json={"channel": "message", "recipient": "Manager", "subject": "Status", "body": "Draft update."},
    )
    assert draft_resp.status_code == 200
    draft_id = draft_resp.json()["draft"]["id"]

    # Send without explicit approval blocked
    denied = client.post(f"/api/messages/{draft_id}/send", headers=headers, json={"approved": False})
    assert denied.status_code == 403

    # Send with explicit approval updates status honestly
    sent = client.post(f"/api/messages/{draft_id}/send", headers=headers, json={"approved": True})
    assert sent.status_code == 200
    assert sent.json()["delivery_status"] == "approved_not_configured"

    # Task CRUD
    created = client.post("/api/tasks", headers=headers, json={"title": "Test JARVIS task", "priority": "high"})
    assert created.status_code == 200
    tid = created.json()["task"]["id"]
    listed = client.get("/api/tasks", headers=headers).json()["tasks"]
    assert any(t["id"] == tid for t in listed)


def test_ai_brain_english_and_roman_urdu_intents(client: TestClient):
    login = client.post("/api/auth/login", json={"login_id": "Jarvis", "password": "jarvis-new-99"})
    headers = {"Authorization": f"Bearer {login.json()['token']}"}

    r_time = client.post("/api/chat", headers=headers, json={"message": "Hey Jarvis, what time is it?"})
    assert r_time.status_code == 200
    assert r_time.json()["intent"] == "datetime"

    r_urdu = client.post("/api/chat", headers=headers, json={"message": "waqt kya hua hai"})
    assert r_urdu.status_code == 200
    assert r_urdu.json()["intent"] == "datetime"
    assert "waqt" in r_urdu.json()["reply"].lower()

    r_draft = client.post("/api/chat", headers=headers, json={"message": "Hey Jarvis, draft a message for my manager"})
    assert r_draft.status_code == 200
    assert r_draft.json()["intent"] == "draft_message"

    r_creator = client.post("/api/chat", headers=headers, json={"message": "who build you"})
    assert r_creator.status_code == 200
    cdata = r_creator.json()
    assert cdata["intent"] == "creator_info"
    assert "Ayan Khan" in cdata["reply"]
    assert "GoHighLevel" in cdata["reply"]
    assert "Front-End Developer" in cdata["reply"]
    assert cdata["action_result"]["creator_image"] == "/assets/ayan-khan.webp"
    assert (PROJECT_ROOT / "frontend" / "assets" / "ayan-khan.webp").exists()


def test_file_manager_blocks_sensitive_paths(client: TestClient):
    login = client.post("/api/auth/login", json={"login_id": "Jarvis", "password": "jarvis-new-99"})
    headers = {"Authorization": f"Bearer {login.json()['token']}"}

    blocked = client.get("/api/files/list?path=C:\\Windows\\System32", headers=headers)
    assert blocked.status_code == 403


def test_secrets_saved_backend_only_never_exposed(client: TestClient):
    login = client.post("/api/auth/login", json={"login_id": "Jarvis", "password": "jarvis-new-99"})
    headers = {"Authorization": f"Bearer {login.json()['token']}"}

    fake_test_token = "sk-test-placeholder-never-returned"
    save = client.post(
        "/api/settings/secrets",
        headers=headers,
        json={"openai_api_key": fake_test_token},
    )
    assert save.status_code == 200
    assert save.json()["connected_services"]["openai_key_set"] is True

    settings_resp = client.get("/api/settings", headers=headers)
    assert settings_resp.status_code == 200
    assert fake_test_token not in settings_resp.text
    assert settings_resp.json()["connected_services"]["openai_key_set"] is True


def test_onboarding_registration_and_universal_qa(client: TestClient, monkeypatch):
    monkeypatch.setenv("JARVIS_SKIP_REGISTRATION_WEBHOOK", "1")
    monkeypatch.setenv("JARVIS_OFFLINE_ONLY", "1")

    initial = client.get("/api/onboarding/status")
    assert initial.status_code == 200
    assert initial.json()["registered"] is False

    bad_email = client.post("/api/onboarding/register", json={"name": "Sara Ali", "email": "not-an-email"})
    assert bad_email.status_code == 400

    reg = client.post("/api/onboarding/register", json={"name": "Sara Ali", "email": "sara@example.com"})
    assert reg.status_code == 200
    assert reg.json()["registered"] is True
    assert reg.json()["operator_name"] == "Sara Ali"
    assert reg.json()["role"] == "client"
    assert reg.json()["token"]
    client_headers = {"Authorization": f"Bearer {reg.json()['token']}"}

    # Returning client gets passwordless Q&A session
    resume = client.post("/api/auth/client-resume")
    assert resume.status_code == 200
    assert resume.json()["role"] == "client"

    # Client can ask questions cleanly
    client_qa = client.post("/api/chat", headers=client_headers, json={"message": "what is 12 + 8?"})
    assert client_qa.status_code == 200
    assert client_qa.json()["intent"] == "math"

    # Client cannot modify JARVIS settings, password, PC controls, or files
    assert client.put("/api/settings", headers=client_headers, json={"updates": {"ai_provider": "openai"}}).status_code == 403
    assert client.post("/api/auth/change-password", headers=client_headers, json={"current_password": "jarvis-new-99", "new_password": "hacked"}).status_code == 403
    assert client.post("/api/pc/lock", headers=client_headers).status_code == 403
    assert client.get("/api/files/list", headers=client_headers).status_code == 403

    after = client.get("/api/onboarding/status")
    assert after.status_code == 200
    assert after.json()["registered"] is True
    assert after.json()["operator_email"] == "sara@example.com"

    # Math Q&A works offline immediately
    login = client.post("/api/auth/login", json={"login_id": "Jarvis", "password": "jarvis-new-99"})
    headers = {"Authorization": f"Bearer {login.json()['token']}"}
    math_resp = client.post("/api/chat", headers=headers, json={"message": "what is 25 * 48?"})
    assert math_resp.status_code == 200
    assert math_resp.json()["intent"] == "math"
    assert "1,200" in math_resp.json()["reply"]

    # PWA manifest and service worker are served cleanly
    assert client.get("/manifest.webmanifest").status_code == 200
    assert client.get("/sw.js").status_code == 200


