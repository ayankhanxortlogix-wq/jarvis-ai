"""Windows SAPI Text-to-Speech (interruptible), Wake-Word listener, and Speech-to-Text."""

from __future__ import annotations

import base64
import os
import subprocess
import threading
from typing import Any, Callable

import httpx

from .database import get_setting, log_activity

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class VoiceEngine:
    """Manages natural Windows SAPI TTS with instant interrupt and wake-word recognition."""

    def __init__(self) -> None:
        self._tts_lock = threading.Lock()
        self._tts_proc: subprocess.Popen[str] | None = None
        self._state = "idle"  # idle | listening | processing | speaking
        self._wake_proc: subprocess.Popen[str] | None = None
        self._wake_thread: threading.Thread | None = None
        self._wake_running = False
        self._event_cb: Callable[[dict[str, Any]], None] | None = None

    def set_event_callback(self, cb: Callable[[dict[str, Any]], None]) -> None:
        self._event_cb = cb

    def _emit(self, payload: dict[str, Any]) -> None:
        if self._event_cb:
            try:
                self._event_cb(payload)
            except Exception:
                pass

    @property
    def state(self) -> str:
        return self._state

    def set_state(self, new_state: str) -> None:
        self._state = new_state
        self._emit({"type": "voice_state", "state": new_state})

    def list_voices(self) -> list[str]:
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }"
        )
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=NO_WINDOW,
            )
            return [line.strip() for line in res.stdout.splitlines() if line.strip()]
        except Exception:
            return ["Microsoft David Desktop", "Microsoft Zira Desktop"]

    def speak(self, text: str) -> None:
        """Speak text aloud via Windows SAPI5 in a cancellable subprocess."""
        cleaned = (text or "").strip()
        if not cleaned or not get_setting("tts_enabled", True):
            return

        self.stop_speaking()

        voice = str(get_setting("tts_voice", "Microsoft David Desktop")).replace("'", "''")
        rate = int(get_setting("tts_rate", 1) or 1)
        rate = max(-5, min(5, rate))
        b64 = base64.b64encode(cleaned.encode("utf-8")).decode("ascii")

        ps_cmd = f"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {{ $s.SelectVoice('{voice}') }} catch {{}}
$s.Rate = {rate}
$text = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{b64}'))
$s.Speak($text)
"""
        def _run_tts() -> None:
            self.set_state("speaking")
            with self._tts_lock:
                self._tts_proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-Command", ps_cmd],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=NO_WINDOW,
                )
                proc = self._tts_proc
            proc.wait()
            with self._tts_lock:
                if self._tts_proc is proc:
                    self._tts_proc = None
            if self._state == "speaking":
                self.set_state("listening" if self._wake_running else "idle")

        threading.Thread(target=_run_tts, daemon=True).start()

    def stop_speaking(self) -> bool:
        """Immediately interrupt active JARVIS speech."""
        stopped = False
        with self._tts_lock:
            if self._tts_proc and self._tts_proc.poll() is None:
                self._tts_proc.terminate()
                stopped = True
            self._tts_proc = None
        if self._state == "speaking":
            self.set_state("listening" if self._wake_running else "idle")
        return stopped

    def start_wake_word_listener(self) -> dict[str, Any]:
        """Start background Windows SpeechRecognitionEngine listening for 'Hey Jarvis' + command."""
        if get_setting("mic_muted", False):
            return {"running": False, "detail": "Microphone is muted."}
        if self._wake_running:
            return {"running": True, "detail": "Wake-word listener already active."}

        phrase = str(get_setting("wake_word_phrase", "hey jarvis")).strip().lower() or "hey jarvis"
        ps_listener = f"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech
$culture = New-Object System.Globalization.CultureInfo('en-US')
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine($culture)
$rec.SetInputToDefaultAudioDevice()

# Wake word grammar
$wakeChoices = New-Object System.Speech.Recognition.Choices(@('{phrase}', 'jarvis'))
$wakeGrammar = New-Object System.Speech.Recognition.Grammar((New-Object System.Speech.Recognition.GrammarBuilder($wakeChoices)))
$wakeGrammar.Name = 'wake'

# Dictation grammar for natural commands after wake word
$dictGrammar = New-Object System.Speech.Recognition.DictationGrammar
$dictGrammar.Name = 'dictation'

$rec.LoadGrammar($wakeGrammar)
$rec.LoadGrammar($dictGrammar)

$awaitingCommand = $false
$awakeUntil = [DateTime]::UtcNow
Write-Output 'EVENT:READY'
[Console]::Out.Flush()

while ($true) {{
    $result = $rec.Recognize([TimeSpan]::FromSeconds(2))
    if ($null -eq $result) {{
        if ($awaitingCommand -and [DateTime]::UtcNow -gt $awakeUntil) {{
            $awaitingCommand = $false
            Write-Output 'EVENT:SLEEP'
            [Console]::Out.Flush()
        }}
        continue
    }}
    $txt = ($result.Text).Trim()
    if (-not $txt) {{ continue }}
    $lower = $txt.ToLowerInvariant()
    if ($lower -eq '{phrase}' -or $lower -eq 'jarvis') {{
        $awaitingCommand = $true
        $awakeUntil = [DateTime]::UtcNow.AddSeconds(12)
        Write-Output 'EVENT:WAKE'
        [Console]::Out.Flush()
    }} elseif ($lower.StartsWith('{phrase} ')) {{
        $cmd = $txt.Substring('{phrase} '.Length).Trim()
        Write-Output ('EVENT:CMD:' + $cmd)
        [Console]::Out.Flush()
        $awaitingCommand = $false
    }} elseif ($lower.StartsWith('jarvis ')) {{
        $cmd = $txt.Substring(7).Trim()
        Write-Output ('EVENT:CMD:' + $cmd)
        [Console]::Out.Flush()
        $awaitingCommand = $false
    }} elseif ($awaitingCommand) {{
        Write-Output ('EVENT:CMD:' + $txt)
        [Console]::Out.Flush()
        $awaitingCommand = $false
    }}
}}
"""
        self._wake_running = True

        def _reader() -> None:
            try:
                self._wake_proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_listener],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=NO_WINDOW,
                )
                assert self._wake_proc.stdout is not None
                for raw_line in self._wake_proc.stdout:
                    if not self._wake_running:
                        break
                    line = raw_line.strip()
                    if line == "EVENT:READY":
                        self.set_state("listening")
                    elif line == "EVENT:WAKE":
                        self.stop_speaking()
                        self.set_state("listening")
                        self._emit({"type": "wake_detected", "phrase": phrase})
                    elif line == "EVENT:SLEEP":
                        self.set_state("idle")
                    elif line.startswith("EVENT:CMD:"):
                        command_text = line[len("EVENT:CMD:") :].strip()
                        if command_text:
                            self._emit({"type": "voice_command", "text": command_text})
                if self._wake_running:
                    err = ""
                    if self._wake_proc and self._wake_proc.stderr:
                        err = self._wake_proc.stderr.read().strip()
                    if err:
                        self._emit({"type": "voice_error", "error": err[:300]})
            except Exception as exc:
                self._emit({"type": "voice_error", "error": str(exc)})
            finally:
                self._wake_running = False
                self.set_state("idle")

        self._wake_thread = threading.Thread(target=_reader, daemon=True)
        self._wake_thread.start()
        log_activity("voice", "wake_listener_started", f"Listening for '{phrase}'", "ok")
        return {"running": True, "phrase": phrase}

    def stop_wake_word_listener(self) -> dict[str, Any]:
        self._wake_running = False
        if self._wake_proc and self._wake_proc.poll() is None:
            self._wake_proc.terminate()
        self._wake_proc = None
        self.set_state("idle")
        log_activity("voice", "wake_listener_stopped", "Wake-word listener stopped", "ok")
        return {"running": False}

    def transcribe_once_windows(self, seconds: int = 5) -> dict[str, Any]:
        """Single-shot push-to-talk capture using Windows SpeechRecognitionEngine."""
        if get_setting("mic_muted", False):
            return {"ok": False, "error": "Microphone is muted."}
        self.set_state("listening")
        ps = f"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech
$culture = New-Object System.Globalization.CultureInfo('en-US')
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine($culture)
$rec.SetInputToDefaultAudioDevice()
$rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$res = $rec.Recognize([TimeSpan]::FromSeconds({max(2, min(seconds, 12))}))
if ($res) {{ Write-Output $res.Text }}
"""
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=seconds + 6,
                creationflags=NO_WINDOW,
            )
            text = (proc.stdout or "").strip()
            if proc.returncode != 0:
                err = (proc.stderr or "").strip()
                self.set_state("idle")
                return {"ok": False, "error": err or "Microphone input device unavailable."}
            self.set_state("idle")
            if not text:
                return {"ok": False, "error": "No speech detected. Try speaking closer to the microphone."}
            return {"ok": True, "text": text}
        except Exception as exc:
            self.set_state("idle")
            return {"ok": False, "error": str(exc)}

    async def transcribe_audio_blob(self, audio_bytes: bytes, filename: str = "speech.webm") -> dict[str, Any]:
        """Transcribe uploaded audio using OpenAI Whisper when configured (supports English & Urdu)."""
        api_key = os.environ.get("JARVIS_OPENAI_API_KEY", "").strip()
        base_url = os.environ.get("JARVIS_OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        if not api_key:
            return {
                "ok": False,
                "needs_config": True,
                "error": "Cloud audio transcription requires JARVIS_OPENAI_API_KEY in .env (or use Windows Speech Push-to-Talk).",
            }
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    f"{base_url}/audio/transcriptions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    files={"file": (filename, audio_bytes, "audio/webm")},
                    data={"model": "whisper-1"},
                )
            if resp.status_code >= 400:
                return {"ok": False, "error": f"Transcription API error ({resp.status_code}): {resp.text[:200]}"}
            data = resp.json()
            return {"ok": True, "text": data.get("text", "").strip()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


voice_engine = VoiceEngine()
