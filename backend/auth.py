"""Authentication, salted PBKDF2 password verification, and Windows Hello / OS unlock."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import subprocess
from datetime import datetime, timedelta, timezone
from typing import Any

from .database import get_conn, get_setting, log_activity, utc_now_iso

PBKDF2_ITERATIONS = 260_000
SESSION_HOURS = 12


def hash_password(password: str) -> str:
    """Hash a password with a cryptographically random 16-byte salt."""
    if not password or len(password) < 4:
        raise ValueError("Password must be at least 4 characters.")
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify plaintext password against stored PBKDF2 hash in constant time."""
    try:
        algo, iter_str, salt_hex, hash_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except Exception:
        return False

    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(candidate, expected)


def create_session(user_id: int, auth_method: str = "password") -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=SESSION_HOURS)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sessions (token, user_id, auth_method, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (token, user_id, auth_method, now.isoformat(), expires.isoformat()),
        )
    return token


def create_client_session(client_name: str, auth_method: str = "client_onboarding") -> dict[str, Any]:
    """Issue a restricted client-only Q&A session (cannot modify JARVIS settings or system)."""
    with get_conn() as conn:
        user = conn.execute("SELECT id FROM users LIMIT 1").fetchone()
    if not user:
        raise RuntimeError("System user seed missing.")
    token = create_session(int(user["id"]), auth_method=auth_method)
    log_activity("client", "client_session_started", f"Client '{client_name}' entered via {auth_method}", "ok")
    return {
        "token": token,
        "username": client_name,
        "login_id": "Client",
        "auth_method": auth_method,
        "role": "client",
    }


def validate_session(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT s.token, s.auth_method, s.expires_at, u.id AS user_id, u.username, u.login_id
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ?
            """,
            (token,),
        ).fetchone()
    if not row:
        return None
    try:
        expires = datetime.fromisoformat(row["expires_at"])
        if datetime.now(timezone.utc) >= expires:
            revoke_session(token)
            return None
    except ValueError:
        return None
    role = "client" if row["auth_method"] in ("client_onboarding", "client_resume") else "admin"
    display_name = str(get_setting("operator_name", row["username"])) if role == "client" else row["username"]
    return {
        "token": row["token"],
        "user_id": row["user_id"],
        "username": display_name,
        "login_id": "Client" if role == "client" else row["login_id"],
        "auth_method": row["auth_method"],
        "role": role,
    }


def revoke_session(token: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def authenticate_with_password(login_id: str, password: str) -> dict[str, Any] | None:
    """Authenticate user by login_id ('Jarvis') or username ('Ayan Khan') and password."""
    cleaned_id = (login_id or "").strip().lower()
    with get_conn() as conn:
        user = conn.execute(
            "SELECT id, username, login_id, password_hash FROM users WHERE lower(login_id) = ? OR lower(username) = ?",
            (cleaned_id, cleaned_id),
        ).fetchone()

    if not user or not verify_password(password, user["password_hash"]):
        log_activity("security", "login_failed", f"Failed login attempt for '{login_id}'", "warn")
        return None

    token = create_session(user["id"], auth_method="password")
    log_activity("security", "login_success", f"{user['username']} signed in via password", "ok")
    return {
        "token": token,
        "username": user["username"],
        "login_id": user["login_id"],
        "auth_method": "password",
        "role": "admin",
    }


def change_user_password(user_id: int, current_password: str, new_password: str) -> tuple[bool, str]:
    with get_conn() as conn:
        user = conn.execute("SELECT id, password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
        if not user:
            return False, "User record not found."
        if not verify_password(current_password, user["password_hash"]):
            log_activity("security", "password_change_denied", "Incorrect current password provided", "warn")
            return False, "Current password is incorrect."
        try:
            new_hash = hash_password(new_password)
        except ValueError as exc:
            return False, str(exc)

        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
            (new_hash, utc_now_iso(), user_id),
        )
    log_activity("security", "password_changed", "User password updated with fresh PBKDF2 salt", "ok")
    return True, "Password updated successfully."


def verify_windows_hello_or_os(prompt_message: str = "JARVIS Security Verification") -> dict[str, Any]:
    """
    Invoke legitimate Windows Hello (WinRT UserConsentVerifier) and fall back to
    Windows native Credential UI (CredUIPromptForWindowsCredentialsW) if Windows Hello
    is not configured on the device. Never bypasses OS authentication.
    """
    ps_script = f"""
$ErrorActionPreference = 'Stop'
$msg = '{prompt_message.replace("'", "''")}'
try {{
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Security.Credentials.UI.UserConsentVerifier, Windows.Security.Credentials.UI, ContentType=WindowsRuntime]
    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {{
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    }})[0]
    function Await($WinRtTask, $ResultType) {{
        $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
        $netTask.Wait(-1) | Out-Null
        return $netTask.Result
    }}
    $avail = Await ([Windows.Security.Credentials.UI.UserConsentVerifier]::CheckAvailabilityAsync()) ([Windows.Security.Credentials.UI.UserConsentVerifierAvailability])
    if ($avail -eq 'Available') {{
        $res = Await ([Windows.Security.Credentials.UI.UserConsentVerifier]::RequestVerificationAsync($msg)) ([Windows.Security.Credentials.UI.UserConsentVerificationResult])
        if ($res -eq 'Verified') {{
            Write-Output 'HELLO_VERIFIED'
            exit 0
        }} else {{
            Write-Output ('HELLO_DENIED:' + $res)
            exit 2
        }}
    }}
}} catch {{
    # Fallback below if WinRT UserConsentVerifier is unavailable
}}

# Fallback: Legitimate Windows Credential UI prompt (validates Windows account credentials)
$cred = $Host.UI.PromptForCredential('JARVIS Windows Verification', $msg, $env:USERNAME, '')
if ($null -eq $cred) {{
    Write-Output 'OS_CANCELLED'
    exit 3
}}
Add-Type -AssemblyName System.DirectoryServices.AccountManagement
$ctx = New-Object System.DirectoryServices.AccountManagement.PrincipalContext([System.DirectoryServices.AccountManagement.ContextType]::Machine)
$netCred = $cred.GetNetworkCredential()
if ($ctx.ValidateCredentials($netCred.UserName, $netCred.Password)) {{
    Write-Output 'OS_VERIFIED'
    exit 0
}} else {{
    Write-Output 'OS_INVALID'
    exit 4
}}
"""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=90,
        )
        out = (proc.stdout or "").strip()
        if proc.returncode == 0 and ("HELLO_VERIFIED" in out or "OS_VERIFIED" in out):
            method = "windows_hello" if "HELLO_VERIFIED" in out else "windows_os_credentials"
            with get_conn() as conn:
                user = conn.execute("SELECT id, username, login_id FROM users LIMIT 1").fetchone()
            token = create_session(user["id"], auth_method=method)
            log_activity("security", "os_auth_success", f"Authenticated via {method}", "ok")
            return {
                "verified": True,
                "method": method,
                "token": token,
                "username": user["username"],
                "login_id": user["login_id"],
                "role": "admin",
            }
        reason = out or (proc.stderr or "").strip() or "Windows verification was cancelled or denied."
        log_activity("security", "os_auth_failed", reason[:200], "warn")
        return {"verified": False, "error": reason}
    except Exception as exc:
        return {"verified": False, "error": str(exc)}
