# JARVIS — Personal AI Desktop Assistant

A modular Windows desktop AI assistant built with Python, FastAPI, WebSockets, Windows native Speech/Win32 APIs, SQLite, and a dark-navy/cyan Edge WebView2 desktop UI.

## Architecture & Technology Choices

- **Desktop Window (`pywebview` + Edge WebView2)**: Uses Windows 11's built-in Microsoft Edge WebView2 runtime for a lightweight native desktop window with full HTML5 Canvas visualizer and CSS3 HUD rendering.
- **Secure Backend (`FastAPI` + `uvicorn` + `websockets`)**: Keeps all AI keys, email credentials, OS commands, and database operations strictly on the backend (`127.0.0.1`), authenticated via Bearer session tokens.
- **Database (`sqlite3`)**: Zero-dependency local persistence (`%LOCALAPPDATA%\JARVIS\data\jarvis.db` in builds, `./data/jarvis.db` in dev) for users, sessions, settings, conversations, tasks, message drafts, notifications, and activity logs.
- **Security (`PBKDF2-HMAC-SHA256` + Windows Hello / Credential UI)**:
  - Operator: `Ayan Khan` | Login Identifier: `Jarvis`
  - Initial password is seeded as a salted PBKDF2 hash (`260,000` iterations); plaintext passwords are never stored in frontend code.
  - Supports changing password inside **Security & Permissions** and unlocking via Windows Hello (`UserConsentVerifier`) or Windows OS Credential UI.
- **Voice Engine (`System.Speech` + Optional OpenAI Whisper)**:
  - Natural Windows SAPI5 TTS with instant speech interruption (`Stop Speaking`).
  - Wake-word listener (`"Hey Jarvis"`) and Push-to-Talk via Windows `SpeechRecognitionEngine`.
  - Optional Whisper endpoint (`/api/voice/transcribe`) for English and Urdu/Roman Urdu audio.
- **Windows Controls (`ctypes` Win32 + `psutil` + `Pillow`)**:
  - Open/close curated apps, list/focus active windows, adjust system volume, capture permission-gated screenshots, lock Windows immediately (`LockWorkStation`), and require explicit confirmation for restart/shutdown.

## Running in Development

```powershell
cd "c:\Users\pc\Downloads\khan portfolio\python"
C:\Users\pc\Downloads\JARVIS\.venv\Scripts\python.exe jarvis.py
```

## API & Service Configuration (`.env`)

Copy `.env.example` to `.env` inside this folder (or `%LOCALAPPDATA%\JARVIS\data\.env` for installed builds) and fill only the services you want to connect:

- **AI Providers**: `JARVIS_AI_PROVIDER` (`local_fallback`, `openai`, `gemini`, or `ollama`) + `JARVIS_OPENAI_API_KEY` or `JARVIS_GEMINI_API_KEY`.
- **Email (SMTP/IMAP)**: `JARVIS_SMTP_HOST`, `JARVIS_SMTP_PORT`, `JARVIS_SMTP_USER`, `JARVIS_SMTP_PASSWORD`, `JARVIS_IMAP_HOST`.
- **Messaging Webhook**: `JARVIS_MESSAGING_WEBHOOK_URL` (explicit user approval is always required before sending).

## Building the Windows Executable & Installer

1. Build `dist\JARVIS\JARVIS.exe`:
   ```powershell
   .\build_windows.ps1
   ```
2. Install to `%LOCALAPPDATA%\JARVIS` and create Start Menu + Desktop shortcuts:
   ```powershell
   .\install_jarvis.ps1
   ```
3. Optional — Auto-start JARVIS when Windows starts (user permission required):
   - Toggle **Start JARVIS Automatically with Windows** inside the **Settings** module, or run:
   ```powershell
   .\install_jarvis.ps1 -AutoStart
   ```

## Running Automated Tests

```powershell
C:\Users\pc\Downloads\JARVIS\.venv\Scripts\pytest.exe tests/test_jarvis.py -v
```
