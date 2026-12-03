/**
 * JARVIS — Personal AI Desktop Assistant Client Controller
 * Zero hardcoded credentials. All sensitive actions require active session token & permissions.
 */

(function () {
  "use strict";

  const state = {
    token: sessionStorage.getItem("jarvis_token") || "",
    voiceState: "idle",
    micMuted: false,
    wakeActive: false,
    ws: null,
    audioLevel: 0,
    micStream: null,
    analyser: null,
    pendingPowerToken: null,
    currentDir: null,
    parentDir: null,
    sfxEnabled: localStorage.getItem("jarvis_sfx") !== "0",
    sfxCtx: null,
    hasGreeted: false,
    operatorName: "Ayan Khan",
    role: "client",
    deferredInstallPrompt: null
  };

  // Synthesized Stark HUD Web Audio sound effects (zero external audio files needed)
  function playHudChime(kind = "send") {
    if (!state.sfxEnabled) return;
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      if (!state.sfxCtx) state.sfxCtx = new AudioCtx();
      if (state.sfxCtx.state === "suspended") {
        state.sfxCtx.resume().catch(() => {});
      }
      const ctx = state.sfxCtx;
      const now = ctx.currentTime;
      const presets = {
        boot: [[523.25, 0, 0.09], [659.25, 0.08, 0.09], [783.99, 0.16, 0.16]],
        wake: [[660, 0, 0.08], [988, 0.07, 0.14]],
        send: [[580, 0, 0.06], [760, 0.05, 0.08]],
        reply: [[880, 0, 0.06], [660, 0.06, 0.1]],
        grant: [[620, 0, 0.06], [880, 0.06, 0.12]],
        decline: [[320, 0, 0.09], [240, 0.09, 0.15]]
      };
      const notes = presets[kind] || presets.send;
      notes.forEach(([freq, offset, dur]) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + offset);
        gain.gain.setValueAtTime(0.001, now + offset);
        gain.gain.exponentialRampToValueAtTime(0.055, now + offset + 0.015);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + offset + dur);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + offset);
        osc.stop(now + offset + dur + 0.01);
      });
    } catch (_) {
      // Audio playback blocked before interaction or unsupported in headless test runner
    }
  }

  // Spoken Stark HUD status feedback ("Authentication granted", "Authentication declined", "Granted", "Declined")
  function speakHudVoice(phrase, chimeKind = null, forceSpeak = false) {
    if (chimeKind) playHudChime(chimeKind);
    if (!forceSpeak && !state.sfxEnabled) return;
    try {
      if (!("speechSynthesis" in window) || typeof SpeechSynthesisUtterance === "undefined") return;
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(phrase);
      utter.rate = 1.04;
      utter.pitch = 0.94;
      utter.volume = 0.95;
      const voices = window.speechSynthesis.getVoices ? window.speechSynthesis.getVoices() : [];
      const preferred = voices.find((v) => /en[-_]gb|daniel|david|george|jarvis/i.test(`${v.lang} ${v.name}`))
        || voices.find((v) => /^en/i.test(v.lang));
      if (preferred) utter.voice = preferred;
      window.speechSynthesis.speak(utter);
    } catch (_) {
      // SpeechSynthesis unavailable in headless/test browser
    }
  }

  const sfxBtn = document.getElementById("sfx-toggle-btn");
  function syncSfxButton() {
    if (!sfxBtn) return;
    sfxBtn.textContent = state.sfxEnabled ? "HUD SFX: ON" : "HUD SFX: OFF";
    sfxBtn.classList.toggle("is-muted", !state.sfxEnabled);
  }
  if (sfxBtn) {
    syncSfxButton();
    sfxBtn.addEventListener("click", () => {
      state.sfxEnabled = !state.sfxEnabled;
      localStorage.setItem("jarvis_sfx", state.sfxEnabled ? "1" : "0");
      syncSfxButton();
      if (state.sfxEnabled) {
        speakHudVoice("HUD audio granted.", "grant", true);
      } else {
        speakHudVoice("HUD audio declined.", "decline", true);
      }
    });
  }

  // Helper: authenticated API requests
  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (state.token) headers.set("Authorization", `Bearer ${state.token}`);
    if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const resp = await fetch(path, { ...options, headers });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      if (resp.status === 401 && !path.startsWith("/api/auth/")) {
        handleLogout(false);
      }
      throw new Error(data.detail || data.error || `HTTP ${resp.status}`);
    }
    return data;
  }

  // DOM References
  const loginScreen = document.getElementById("login-screen");
  const appShell = document.getElementById("app-shell");
  const loginForm = document.getElementById("login-form");
  const loginError = document.getElementById("login-error");
  const winHelloBtn = document.getElementById("windows-hello-btn");

  const navItems = Array.from(document.querySelectorAll(".nav-item"));
  const viewPanels = Array.from(document.querySelectorAll(".view-panel"));
  const sidebar = document.getElementById("sidebar");
  const mobileNavBtn = document.getElementById("mobile-nav-btn");

  // Live Clock & Dynamic Greeting
  function syncOperatorDisplays(name) {
    const clean = (name || "Ayan Khan").trim() || "Ayan Khan";
    state.operatorName = clean;
    const firstName = clean.split(/\s+/)[0];
    const loginOp = document.getElementById("login-operator-name");
    const sideOp = document.getElementById("sidebar-operator");
    const topOp = document.getElementById("top-operator-tag");
    if (loginOp) loginOp.textContent = clean;
    if (sideOp) sideOp.textContent = clean;
    if (topOp) topOp.textContent = `OPERATOR: ${clean.toUpperCase()}`;
    return firstName;
  }

  function tickClock() {
    const now = new Date();
    const clockEl = document.getElementById("top-clock");
    const heroClockEl = document.getElementById("dash-hero-clock");
    const dateEl = document.getElementById("dash-date");
    const greetEl = document.getElementById("dash-greeting");
    if (clockEl) clockEl.textContent = now.toLocaleTimeString();
    if (heroClockEl) heroClockEl.textContent = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    if (dateEl) dateEl.textContent = now.toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric", year: "numeric" });
    if (greetEl) {
      const hr = now.getHours();
      const greet = hr < 12 ? "Good Morning" : hr < 17 ? "Good Afternoon" : "Good Evening";
      const firstName = (state.operatorName || "Ayan").split(/\s+/)[0];
      greetEl.textContent = `${greet}, ${firstName}`;
    }
  }
  setInterval(tickClock, 1000);
  tickClock();

  /* ========================================================================
     1. Onboarding & Authentication Flow + PWA Install Support
     ======================================================================== */
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  const installAppBtn = document.getElementById("install-app-btn");
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    state.deferredInstallPrompt = e;
    if (installAppBtn) installAppBtn.hidden = false;
  });
  if (installAppBtn) {
    installAppBtn.addEventListener("click", async () => {
      if (!state.deferredInstallPrompt) return;
      state.deferredInstallPrompt.prompt();
      await state.deferredInstallPrompt.userChoice.catch(() => {});
      state.deferredInstallPrompt = null;
      installAppBtn.hidden = true;
    });
  }

  const onboardingPanel = document.getElementById("onboarding-panel");
  const clientResumePanel = document.getElementById("client-resume-panel");
  const authPanel = document.getElementById("auth-panel");
  const creatorToggleRow = document.getElementById("creator-toggle-row");
  const onboardForm = document.getElementById("onboard-form");
  const onboardError = document.getElementById("onboard-error");
  const onboardSuccess = document.getElementById("onboard-success");
  const clientResumeBtn = document.getElementById("client-resume-btn");
  const resumeError = document.getElementById("resume-error");

  function setEntryMode(mode) {
    if (onboardingPanel) onboardingPanel.hidden = mode !== "onboarding";
    if (clientResumePanel) clientResumePanel.hidden = mode !== "resume";
    if (authPanel) authPanel.hidden = mode !== "admin";
    if (creatorToggleRow) creatorToggleRow.hidden = mode === "admin";
  }

  function applyRoleUI(role) {
    const isAdmin = role === "admin";
    document.querySelectorAll('[data-admin-only="1"]').forEach((el) => {
      el.hidden = !isAdmin;
    });
    const navSetBtn = document.getElementById("nav-settings-btn");
    if (navSetBtn) navSetBtn.textContent = isAdmin ? "Settings" : "API Key (Optional)";
    const stopBtn = document.getElementById("stop-server-btn");
    if (stopBtn) stopBtn.hidden = false;
  }

  const openOnboardBtn = document.getElementById("open-onboard-btn");
  if (openOnboardBtn) {
    openOnboardBtn.addEventListener("click", () => setEntryMode("onboarding"));
  }
  const openAdminLoginBtn = document.getElementById("open-admin-login-btn");
  if (openAdminLoginBtn) {
    openAdminLoginBtn.addEventListener("click", () => setEntryMode("admin"));
  }
  const backToClientBtn = document.getElementById("back-to-client-btn");
  if (backToClientBtn) {
    backToClientBtn.addEventListener("click", () => initOnboardingStatus());
  }

  if (clientResumeBtn) {
    clientResumeBtn.addEventListener("click", async () => {
      if (resumeError) resumeError.hidden = true;
      clientResumeBtn.disabled = true;
      try {
        const res = await api("/api/auth/client-resume", { method: "POST" });
        speakHudVoice("Access granted.", "grant");
        await enterDashboard(res);
      } catch (err) {
        speakHudVoice("Authentication declined.", "decline");
        if (resumeError) {
          resumeError.textContent = err.message;
          resumeError.hidden = false;
        }
      } finally {
        clientResumeBtn.disabled = false;
      }
    });
  }

  if (onboardForm) {
    onboardForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      onboardError.hidden = true;
      onboardSuccess.hidden = true;
      const submitBtn = document.getElementById("onboard-submit-btn");
      const name = document.getElementById("onboard-name").value.trim();
      const email = document.getElementById("onboard-email").value.trim();
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Activating...";
      }
      try {
        const res = await api("/api/onboarding/register", {
          method: "POST",
          body: JSON.stringify({ name, email })
        });
        syncOperatorDisplays(res.operator_name || name);
        tickClock();
        onboardSuccess.textContent = `Welcome ${name}! Entering J.A.R.V.I.S...`;
        onboardSuccess.hidden = false;
        speakHudVoice("Access granted. Jarvis online.", "grant");
        if (res.token) {
          await enterDashboard(res);
        } else {
          setEntryMode("resume");
        }
      } catch (err) {
        speakHudVoice("Authentication declined.", "decline");
        onboardError.textContent = err.message;
        onboardError.hidden = false;
      } finally {
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = "Start J.A.R.V.I.S.";
        }
      }
    });
  }

  async function initOnboardingStatus() {
    try {
      const status = await api("/api/onboarding/status");
      if (status.operator_name) {
        syncOperatorDisplays(status.operator_name);
        tickClock();
      }
      if (clientResumeBtn && status.operator_name) {
        clientResumeBtn.textContent = `Continue as ${status.operator_name} (No Password)`;
      }
      if (!state.token) {
        setEntryMode(status.registered ? "resume" : "onboarding");
      }
    } catch (_) {
      if (!state.token) setEntryMode("onboarding");
    }
  }

  async function enterDashboard(sessionData) {
    state.token = sessionData.token;
    state.role = sessionData.role || "admin";
    sessionStorage.setItem("jarvis_token", state.token);
    syncOperatorDisplays(sessionData.username || state.operatorName || "Ayan Khan");
    tickClock();
    applyRoleUI(state.role);
    loginScreen.hidden = true;
    appShell.hidden = false;
    connectWebSocket();
    await refreshAllModules();
    if (!state.hasGreeted) {
      state.hasGreeted = true;
      playHudChime("boot");
      const transcriptEl = document.getElementById("live-transcript");
      if (transcriptEl) {
        transcriptEl.textContent = state.role === "client"
          ? 'J.A.R.V.I.S. online. Ask any question by voice or chat.'
          : 'J.A.R.V.I.S. neural core online. At your service, sir.';
      }
    }
  }

  async function handleLogout(callApi = true) {
    if (callApi && state.token) {
      await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    }
    if (state.ws) {
      state.ws.close();
      state.ws = null;
    }
    state.token = "";
    state.role = "client";
    sessionStorage.removeItem("jarvis_token");
    appShell.hidden = true;
    loginScreen.hidden = false;
    document.getElementById("login-password").value = "";
    await initOnboardingStatus();
  }

  loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    loginError.hidden = true;
    const loginId = document.getElementById("login-id").value.trim();
    const password = document.getElementById("login-password").value;
    try {
      const data = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ login_id: loginId, password })
      });
      speakHudVoice("Authentication granted. Welcome back, sir.", "grant");
      await enterDashboard(data);
    } catch (err) {
      speakHudVoice("Authentication declined.", "decline");
      loginError.textContent = err.message;
      loginError.hidden = false;
    }
  });

  winHelloBtn.addEventListener("click", async () => {
    loginError.hidden = true;
    winHelloBtn.disabled = true;
    winHelloBtn.textContent = "Waiting for Windows Verification...";
    try {
      const data = await api("/api/auth/windows-hello", { method: "POST" });
      speakHudVoice("Authentication granted.", "grant");
      await enterDashboard(data);
    } catch (err) {
      speakHudVoice("Authentication declined.", "decline");
      loginError.textContent = err.message;
      loginError.hidden = false;
    } finally {
      winHelloBtn.disabled = false;
      winHelloBtn.textContent = "Unlock with Windows Hello / OS Credentials";
    }
  });

  document.getElementById("logout-btn").addEventListener("click", () => handleLogout(true));

  document.getElementById("stop-server-btn").addEventListener("click", async () => {
    await api("/api/system/stop-server", { method: "POST" }).catch(() => {});
    document.getElementById("top-status-text").textContent = "SERVER STOPPED";
    await handleLogout(false);
  });

  /* ========================================================================
     2. Navigation & Responsive Sidebar
     ======================================================================== */
  function switchView(viewId) {
    navItems.forEach((b) => b.classList.toggle("is-active", b.dataset.view === viewId));
    viewPanels.forEach((p) => p.classList.toggle("is-active", p.id === `view-${viewId}`));
    sidebar.classList.remove("is-open");

    if (viewId === "pc-control") loadWindowsList();
    if (viewId === "files") loadDirectory(state.currentDir);
    if (viewId === "messaging" || viewId === "email") loadMessages();
    if (viewId === "tasks") loadTasks();
    if (viewId === "notifications") loadNotifications();
    if (viewId === "monitor") loadMonitorSnapshot();
    if (viewId === "settings" || viewId === "security") loadSettings();
  }

  navItems.forEach((btn) => btn.addEventListener("click", () => switchView(btn.dataset.view)));
  mobileNavBtn.addEventListener("click", () => sidebar.classList.toggle("is-open"));

  /* ========================================================================
     3. Voice Visualizer Canvas + Live States
     ======================================================================== */
  const voiceCanvas = document.getElementById("voice-canvas");
  const vctx = voiceCanvas.getContext("2d");
  let animPhase = 0;

  function setVoiceStateUI(newState) {
    state.voiceState = newState || "idle";
    const upper = state.voiceState.toUpperCase();
    document.getElementById("voice-state-chip").textContent = upper;
    document.getElementById("voice-state-pill").textContent = `VOICE: ${upper}`;
  }

  async function initMicAnalyser() {
    if (state.analyser || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;
    try {
      state.micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const actx = new AudioCtx();
      const src = actx.createMediaStreamSource(state.micStream);
      const analyser = actx.createAnalyser();
      analyser.fftSize = 64;
      src.connect(analyser);
      state.analyser = analyser;
    } catch {
      // Visual fallback continues even without browser mic permissions
    }
  }

  let frameCount = 0;
  function renderVisualizer() {
    const w = voiceCanvas.width;
    const h = voiceCanvas.height;
    const cx = w / 2;
    const cy = h / 2;
    vctx.clearRect(0, 0, w, h);

    if (state.analyser && !state.micMuted) {
      const bins = new Uint8Array(state.analyser.frequencyBinCount);
      state.analyser.getByteFrequencyData(bins);
      const avg = bins.reduce((a, b) => a + b, 0) / bins.length;
      state.audioLevel = avg / 255;
    } else {
      state.audioLevel = 0;
    }

    const modeBoost =
      state.voiceState === "speaking" ? 0.58 :
      state.voiceState === "listening" ? 0.36 + state.audioLevel * 0.65 :
      state.voiceState === "processing" ? 0.38 : 0.09;

    const primaryColor =
      state.voiceState === "processing" ? "#f59e0b" :
      state.voiceState === "speaking" ? "#38bdf8" : "#00e5ff";

    animPhase += 0.024 + modeBoost * 0.055;
    frameCount += 1;

    // Periodic readout telemetry sync (lightweight)
    if (frameCount % 10 === 0) {
      const gainEl = document.getElementById("hud-gain-readout");
      const coreEl = document.getElementById("hud-core-readout");
      if (gainEl) {
        const db = state.micMuted ? "MUTED" : `${(state.audioLevel * 28 - 18).toFixed(1)} dB`;
        gainEl.textContent = db;
      }
      if (coreEl) {
        coreEl.textContent = state.voiceState === "idle" ? "NOMINAL" : state.voiceState.toUpperCase();
      }
    }

    // 1. Concentric targeting reticle rings & crosshairs
    vctx.save();
    [56, 98, 138, 168].forEach((r, idx) => {
      vctx.strokeStyle = idx === 3 ? "rgba(0, 229, 255, 0.25)" : "rgba(56, 189, 248, 0.12)";
      vctx.lineWidth = 1;
      vctx.beginPath();
      vctx.arc(cx, cy, r, 0, Math.PI * 2);
      vctx.stroke();
    });
    vctx.strokeStyle = "rgba(0, 229, 255, 0.12)";
    vctx.beginPath();
    vctx.moveTo(cx - 172, cy);
    vctx.lineTo(cx + 172, cy);
    vctx.moveTo(cx, cy - 172);
    vctx.lineTo(cx, cy + 172);
    vctx.stroke();
    vctx.restore();

    // 2. Rotating radar sweep sector
    vctx.save();
    const sweepStart = animPhase * 0.85;
    const sweepGrad = vctx.createRadialGradient(cx, cy, 30, cx, cy, 168);
    sweepGrad.addColorStop(0, "rgba(0, 229, 255, 0.01)");
    sweepGrad.addColorStop(1, state.voiceState === "processing" ? "rgba(245, 158, 11, 0.15)" : "rgba(0, 229, 255, 0.16)");
    vctx.fillStyle = sweepGrad;
    vctx.beginPath();
    vctx.moveTo(cx, cy);
    vctx.arc(cx, cy, 168, sweepStart, sweepStart + 0.55);
    vctx.closePath();
    vctx.fill();
    vctx.restore();

    // 3. Outer 48-tick azimuth compass ring + cardinal degrees
    const ticks = 48;
    for (let t = 0; t < ticks; t++) {
      const a = (t / ticks) * Math.PI * 2 + animPhase * 0.1;
      const major = t % 4 === 0;
      const len = major ? 11 : 5;
      vctx.strokeStyle = major ? "rgba(0, 229, 255, 0.65)" : "rgba(56, 189, 248, 0.24)";
      vctx.lineWidth = major ? 2 : 1;
      vctx.beginPath();
      vctx.moveTo(cx + Math.cos(a) * (170 - len), cy + Math.sin(a) * (170 - len));
      vctx.lineTo(cx + Math.cos(a) * 170, cy + Math.sin(a) * 170);
      vctx.stroke();
    }
    vctx.fillStyle = "rgba(154, 174, 200, 0.55)";
    vctx.font = "600 9px 'JetBrains Mono', Consolas, monospace";
    vctx.textAlign = "center";
    vctx.fillText("000°", cx, 13);
    vctx.fillText("180°", cx, h - 6);
    vctx.fillText("090°", w - 16, cy + 3);
    vctx.fillText("270°", 16, cy + 3);

    // 4. Three counter-rotating glowing Stark HUD arcs
    vctx.save();
    vctx.shadowBlur = 16;
    vctx.shadowColor = primaryColor;
    vctx.strokeStyle = primaryColor;
    vctx.lineWidth = 2.6;
    for (let s = 0; s < 3; s++) {
      const start = animPhase * 0.62 + (s * Math.PI * 2) / 3;
      vctx.beginPath();
      vctx.arc(cx, cy, 150, start, start + 1.15);
      vctx.stroke();
    }
    vctx.strokeStyle = "rgba(56, 189, 248, 0.6)";
    vctx.lineWidth = 1.6;
    for (let s = 0; s < 2; s++) {
      const start = -animPhase * 0.92 + s * Math.PI;
      vctx.beginPath();
      vctx.arc(cx, cy, 136, start, start + 1.85);
      vctx.stroke();
    }
    vctx.strokeStyle = "rgba(0, 229, 255, 0.35)";
    vctx.setLineDash([6, 8]);
    vctx.lineWidth = 1.2;
    vctx.beginPath();
    vctx.arc(cx, cy, 122, animPhase * 0.4, animPhase * 0.4 + Math.PI * 2);
    vctx.stroke();
    vctx.setLineDash([]);
    vctx.restore();

    // 5. 72-bar radial acoustic frequency spectrum
    const bars = 72;
    for (let i = 0; i < bars; i++) {
      const angle = (i / bars) * Math.PI * 2 + animPhase * 0.2;
      const wave =
        Math.sin(i * 0.52 + animPhase * 3.2) * (6 + modeBoost * 24) +
        Math.cos(i * 1.15 - animPhase * 2.2) * (3 + modeBoost * 12);
      const r1 = 92;
      const r2 = r1 + Math.max(4, Math.abs(wave));
      vctx.strokeStyle = i % 2 === 0 ? primaryColor : "rgba(56, 189, 248, 0.72)";
      vctx.lineWidth = 2.1;
      vctx.beginPath();
      vctx.moveTo(cx + Math.cos(angle) * r1, cy + Math.sin(angle) * r1);
      vctx.lineTo(cx + Math.cos(angle) * r2, cy + Math.sin(angle) * r2);
      vctx.stroke();
    }

    // 6. Rotating octagonal inner containment frame
    vctx.save();
    vctx.strokeStyle = "rgba(0, 229, 255, 0.42)";
    vctx.lineWidth = 1.2;
    vctx.beginPath();
    for (let v = 0; v < 8; v++) {
      const va = -animPhase * 0.45 + (v * Math.PI) / 4;
      const vx = cx + Math.cos(va) * 78;
      const vy = cy + Math.sin(va) * 78;
      if (v === 0) vctx.moveTo(vx, vy);
      else vctx.lineTo(vx, vy);
    }
    vctx.closePath();
    vctx.stroke();
    vctx.restore();

    // 7. Orbiting satellite telemetry nodes
    for (let n = 0; n < 3; n++) {
      const na = animPhase * 1.35 + (n * Math.PI * 2) / 3;
      const nx = cx + Math.cos(na) * 82;
      const ny = cy + Math.sin(na) * 82;
      vctx.fillStyle = primaryColor;
      vctx.beginPath();
      vctx.arc(nx, ny, 3.3, 0, Math.PI * 2);
      vctx.fill();
    }

    // 8. Volumetric Arc-Reactor core orb + inner reactor geometry
    const pulseR = 56 + Math.sin(animPhase * 2.4) * (3 + modeBoost * 9);
    const grad = vctx.createRadialGradient(cx, cy, 6, cx, cy, pulseR);
    grad.addColorStop(0, state.voiceState === "processing" ? "rgba(245, 158, 11, 0.65)" : "rgba(0, 229, 255, 0.62)");
    grad.addColorStop(0.62, "rgba(14, 165, 233, 0.18)");
    grad.addColorStop(1, "rgba(0, 229, 255, 0.02)");
    vctx.fillStyle = grad;
    vctx.beginPath();
    vctx.arc(cx, cy, pulseR, 0, Math.PI * 2);
    vctx.fill();

    vctx.strokeStyle = primaryColor;
    vctx.lineWidth = 1.8;
    vctx.beginPath();
    vctx.arc(cx, cy, pulseR, 0, Math.PI * 2);
    vctx.stroke();

    // Inner inverted Stark triangle ring
    vctx.save();
    vctx.strokeStyle = "rgba(238, 247, 255, 0.35)";
    vctx.lineWidth = 1;
    vctx.beginPath();
    for (let t = 0; t < 3; t++) {
      const ta = animPhase * 0.5 + (t * Math.PI * 2) / 3 - Math.PI / 2;
      const tx = cx + Math.cos(ta) * (pulseR - 12);
      const ty = cy + Math.sin(ta) * (pulseR - 12);
      if (t === 0) vctx.moveTo(tx, ty);
      else vctx.lineTo(tx, ty);
    }
    vctx.closePath();
    vctx.stroke();
    vctx.restore();

    // 9. Core label
    vctx.fillStyle = "#eef7ff";
    vctx.font = "700 13px 'Orbitron', Consolas, monospace";
    vctx.textAlign = "center";
    vctx.fillText(state.voiceState.toUpperCase(), cx, cy + 5);

    requestAnimationFrame(renderVisualizer);
  }
  requestAnimationFrame(renderVisualizer);

  /* ========================================================================
     4. WebSocket Real-Time Telemetry & Voice Events
     ======================================================================== */
  function connectWebSocket() {
    if (!state.token) return;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws?token=${encodeURIComponent(state.token)}`);
    state.ws = ws;

    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.type === "telemetry") {
        updateTelemetryUI(msg.data);
      } else if (msg.type === "voice_state") {
        setVoiceStateUI(msg.state);
      } else if (msg.type === "wake_detected") {
        playHudChime("wake");
        document.getElementById("live-transcript").textContent = `Wake word "${msg.phrase}" detected — listening...`;
      } else if (msg.type === "voice_reply") {
        playHudChime("reply");
        document.getElementById("live-transcript").textContent = `"${msg.user_text}" -> ${msg.reply}`;
        loadChatHistory();
        loadActivities();
        if (msg.action_result && msg.action_result.requires_confirmation) {
          openPowerConfirmModal(msg.action_result);
        }
      } else if (msg.type === "voice_error") {
        document.getElementById("live-transcript").textContent = `Voice note: ${msg.error}`;
      }
    };

    ws.onclose = () => {
      if (state.token) {
        setTimeout(connectWebSocket, 3000);
      }
    };
  }

  function updateTelemetryUI(d) {
    if (!d) return;
    renderMonitorDetails(d);
  }

  // Dashboard quick-action matrix & configure jump
  document.querySelectorAll(".matrix-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.nav));
  });
  const dashConfigBtn = document.getElementById("dash-configure-btn");
  if (dashConfigBtn) {
    dashConfigBtn.addEventListener("click", () => switchView("settings"));
  }

  /* ========================================================================
     5. Voice Controls (PTT, Wake Word, Mute, Interrupt)
     ======================================================================== */
  document.getElementById("ptt-btn").addEventListener("click", async () => {
    if (state.micMuted) {
      speakHudVoice("Microphone declined.", "decline");
      document.getElementById("live-transcript").textContent = "Microphone is muted. Unmute first.";
      return;
    }
    playHudChime("wake");
    await initMicAnalyser();
    const transcriptEl = document.getElementById("live-transcript");

    // Prefer native browser Web Speech API when running in Chrome/Edge, fallback to Windows SAPI
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SpeechRec) {
      try {
        const rec = new SpeechRec();
        rec.lang = "en-US";
        rec.interimResults = true;
        rec.maxAlternatives = 1;
        setVoiceStateUI("listening");
        transcriptEl.textContent = "Listening via browser microphone (speak English or Roman Urdu)...";

        let finalTranscript = "";
        rec.onresult = (event) => {
          let interim = "";
          for (let i = event.resultIndex; i < event.results.length; i++) {
            const chunk = event.results[i][0].transcript;
            if (event.results[i].isFinal) finalTranscript += chunk;
            else interim += chunk;
          }
          transcriptEl.textContent = `Heard: "${finalTranscript || interim}"`;
        };
        rec.onerror = async () => {
          setVoiceStateUI("idle");
          transcriptEl.textContent = "Browser speech unavailable, switching to Windows Speech...";
          const res = await api("/api/voice/ptt", { method: "POST" }).catch(() => ({ ok: false }));
          if (res.ok && res.text) {
            transcriptEl.textContent = `Heard: "${res.text}"`;
            await sendCommand(res.text, "voice", true);
          }
        };
        rec.onend = async () => {
          setVoiceStateUI("idle");
          if (finalTranscript.trim()) {
            await sendCommand(finalTranscript.trim(), "voice", true);
          }
        };
        rec.start();
        return;
      } catch {
        // Fall through to Windows SAPI below
      }
    }

    transcriptEl.textContent = "Listening for 5 seconds (Windows Speech)...";
    try {
      const res = await api("/api/voice/ptt", { method: "POST" });
      if (res.ok && res.text) {
        transcriptEl.textContent = `Heard: "${res.text}"`;
        await sendCommand(res.text, "voice", true);
      } else {
        transcriptEl.textContent = res.error || "Could not transcribe speech.";
      }
    } catch (err) {
      transcriptEl.textContent = err.message;
    }
  });

  document.getElementById("wake-toggle-btn").addEventListener("click", async (e) => {
    await initMicAnalyser();
    const btn = e.currentTarget;
    if (!state.wakeActive) {
      const res = await api("/api/voice/wake/start", { method: "POST" });
      state.wakeActive = Boolean(res.running);
      btn.textContent = state.wakeActive ? 'Disable "Hey Jarvis"' : 'Enable "Hey Jarvis"';
      speakHudVoice(state.wakeActive ? "Wake listener granted." : "Wake listener declined.", state.wakeActive ? "grant" : "decline");
    } else {
      await api("/api/voice/wake/stop", { method: "POST" });
      state.wakeActive = false;
      btn.textContent = 'Enable "Hey Jarvis"';
      speakHudVoice("Wake listener declined.", "decline");
    }
  });

  document.getElementById("mic-mute-btn").addEventListener("click", async (e) => {
    state.micMuted = !state.micMuted;
    e.currentTarget.textContent = state.micMuted ? "Unmute Mic" : "Mute Mic";
    speakHudVoice(state.micMuted ? "Microphone declined." : "Microphone granted.", state.micMuted ? "decline" : "grant");
    if (state.role === "admin") {
      await api("/api/settings", { method: "PUT", body: JSON.stringify({ updates: { mic_muted: state.micMuted } }) }).catch(() => {});
    }
    if (state.micMuted && state.wakeActive) {
      await api("/api/voice/wake/stop", { method: "POST" }).catch(() => {});
      state.wakeActive = false;
      document.getElementById("wake-toggle-btn").textContent = 'Enable "Hey Jarvis"';
    }
  });

  document.getElementById("interrupt-speech-btn").addEventListener("click", async () => {
    try {
      if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    } catch (_) {}
    playHudChime("decline");
    await api("/api/voice/stop", { method: "POST" });
  });

  /* ========================================================================
     6. AI Chat & Quick Commands
     ======================================================================== */
  function appendOptimisticPending(message) {
    const targets = [
      document.getElementById("chat-messages"),
      document.getElementById("dash-chat-messages")
    ].filter(Boolean);

    targets.forEach((container) => {
      const userBubble = buildChatBubble({ role: "user", content: message });
      userBubble.dataset.tempPending = "1";
      container.appendChild(userBubble);

      const thinking = document.createElement("div");
      thinking.className = "chat-bubble assistant hud-thinking";
      thinking.dataset.tempPending = "1";
      thinking.innerHTML =
        '<div class="thinking-bars" aria-hidden="true"><span></span><span></span><span></span><span></span></div>' +
        "<span>J.A.R.V.I.S. IS PROCESSING...</span>";
      container.appendChild(thinking);
      container.scrollTop = container.scrollHeight;
    });
  }

  async function sendCommand(message, source = "chat", speakReply = true) {
    playHudChime("send");
    appendOptimisticPending(message);
    setVoiceStateUI("processing");
    try {
      const res = await api("/api/chat", {
        method: "POST",
        body: JSON.stringify({ message, source, speak_reply: speakReply })
      });
      const transcriptEl = document.getElementById("live-transcript");
      if (transcriptEl) {
        transcriptEl.textContent = source === "voice" ? `Heard: "${message}"` : `Executed: "${message}"`;
      }
      playHudChime("reply");
      await loadChatHistory();
      await loadActivities();
      if (res.action_result && res.action_result.requires_confirmation) {
        openPowerConfirmModal(res.action_result);
      }
      return res;
    } catch (err) {
      document.querySelectorAll('[data-temp-pending="1"]').forEach((el) => el.remove());
      const transcriptEl = document.getElementById("live-transcript");
      if (transcriptEl) transcriptEl.textContent = `Error: ${err.message}`;
      throw err;
    } finally {
      setVoiceStateUI("idle");
    }
  }

  document.getElementById("quick-command-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = document.getElementById("quick-command-input");
    const txt = input.value.trim();
    if (!txt) return;
    input.value = "";
    await sendCommand(txt, "dashboard", document.getElementById("chat-speak-toggle").checked);
  });

  document.getElementById("chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = document.getElementById("chat-input");
    const txt = input.value.trim();
    if (!txt) return;
    input.value = "";
    await sendCommand(txt, "chat", document.getElementById("chat-speak-toggle").checked);
  });

  document.querySelectorAll(".chip-btn").forEach((chip) => {
    chip.addEventListener("click", () => sendCommand(chip.dataset.prompt, "chat", document.getElementById("chat-speak-toggle").checked));
  });

  async function clearChatNow() {
    await api("/api/chat/history", { method: "DELETE" });
    await loadChatHistory();
  }
  document.getElementById("clear-chat-btn").addEventListener("click", clearChatNow);
  const dashClearBtn = document.getElementById("dash-clear-chat-btn");
  if (dashClearBtn) dashClearBtn.addEventListener("click", clearChatNow);

  function buildChatBubble(m) {
    const div = document.createElement("div");
    div.className = `chat-bubble ${m.role === "user" ? "user" : "assistant"}`;
    const p = document.createElement("div");
    p.textContent = m.content;
    div.appendChild(p);

    if (m.role === "assistant" && m.intent === "creator_info") {
      const card = document.createElement("div");
      card.className = "creator-card";
      card.innerHTML =
        '<img src="/assets/ayan-khan.webp" alt="Ayan Khan" class="creator-avatar">' +
        '<div class="creator-meta">' +
        "<strong>Ayan Khan</strong>" +
        "<span>GoHighLevel Expert &amp; Front-End Developer</span>" +
        "</div>";
      div.appendChild(card);
    }
    return div;
  }

  async function loadChatHistory() {
    const data = await api("/api/chat/history");
    const targets = [
      document.getElementById("chat-messages"),
      document.getElementById("dash-chat-messages")
    ].filter(Boolean);

    targets.forEach((container) => {
      container.innerHTML = "";
      if (!data.messages.length) {
        container.innerHTML = '<div class="chat-bubble assistant">At your service, sir. I am J.A.R.V.I.S. Issue a command or ask a question in English or Roman Urdu.</div>';
        return;
      }
      data.messages.forEach((m) => {
        container.appendChild(buildChatBubble(m));
      });
      container.scrollTop = container.scrollHeight;
    });
  }

  /* ========================================================================
     7. Windows PC Control & Power Confirmation Modal
     ======================================================================== */
  const pcStatus = document.getElementById("pc-control-status");

  async function openApp(name) {
    try {
      const res = await api("/api/pc/open-app", { method: "POST", body: JSON.stringify({ name }) });
      pcStatus.textContent = res.message;
      loadActivities();
    } catch (err) {
      pcStatus.textContent = err.message;
    }
  }

  document.getElementById("open-app-btn").addEventListener("click", () => {
    const val = document.getElementById("app-target-input").value.trim();
    if (val) openApp(val);
  });

  document.getElementById("close-app-btn").addEventListener("click", async () => {
    const val = document.getElementById("app-target-input").value.trim();
    if (!val) return;
    try {
      const res = await api("/api/pc/close-app", { method: "POST", body: JSON.stringify({ name: val }) });
      pcStatus.textContent = res.message;
    } catch (err) {
      pcStatus.textContent = err.message;
    }
  });

  document.querySelectorAll(".quick-app").forEach((b) => b.addEventListener("click", () => openApp(b.dataset.app)));

  async function loadWindowsList() {
    const data = await api("/api/pc/windows");
    const list = document.getElementById("windows-list");
    list.innerHTML = "";
    data.windows.forEach((w) => {
      const li = document.createElement("li");
      li.className = "list-item";
      const span = document.createElement("span");
      span.textContent = w.title;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn-outline btn-sm";
      btn.textContent = "Focus";
      btn.addEventListener("click", async () => {
        const res = await api("/api/pc/switch-window", { method: "POST", body: JSON.stringify({ name: String(w.hwnd) }) });
        pcStatus.textContent = res.message;
      });
      li.append(span, btn);
      list.appendChild(li);
    });
  }
  document.getElementById("refresh-windows-btn").addEventListener("click", loadWindowsList);

  document.getElementById("vol-down-btn").addEventListener("click", async () => {
    const res = await api("/api/pc/volume", { method: "POST", body: JSON.stringify({ action: "down" }) });
    pcStatus.textContent = res.message;
  });
  document.getElementById("vol-mute-btn").addEventListener("click", async () => {
    const res = await api("/api/pc/volume", { method: "POST", body: JSON.stringify({ action: "mute" }) });
    pcStatus.textContent = res.message;
  });
  document.getElementById("vol-up-btn").addEventListener("click", async () => {
    const res = await api("/api/pc/volume", { method: "POST", body: JSON.stringify({ action: "up" }) });
    pcStatus.textContent = res.message;
  });

  document.getElementById("take-screenshot-btn").addEventListener("click", async () => {
    const img = document.getElementById("screenshot-preview");
    try {
      const res = await api("/api/pc/screenshot", { method: "POST" });
      pcStatus.textContent = res.message;
      img.src = `${res.url}?token=${encodeURIComponent(state.token)}`;
      img.hidden = false;
    } catch (err) {
      pcStatus.textContent = err.message;
    }
  });

  async function lockPcNow() {
    try {
      const res = await api("/api/pc/lock", { method: "POST" });
      pcStatus.textContent = res.message;
    } catch (err) {
      pcStatus.textContent = err.message;
    }
  }
  document.getElementById("pc-lock-btn").addEventListener("click", lockPcNow);
  document.getElementById("lock-pc-quick").addEventListener("click", lockPcNow);

  const confirmModal = document.getElementById("confirm-modal");
  function openPowerConfirmModal(reqData) {
    state.pendingPowerToken = reqData.token;
    document.getElementById("confirm-modal-title").textContent = reqData.prompt;
    document.getElementById("confirm-modal-desc").textContent = `Explicit confirmation is required before JARVIS executes Windows ${reqData.action}.`;
    confirmModal.hidden = false;
  }

  document.getElementById("pc-restart-btn").addEventListener("click", async () => {
    const res = await api("/api/pc/power/request", { method: "POST", body: JSON.stringify({ name: "restart" }) });
    openPowerConfirmModal(res);
  });
  document.getElementById("pc-shutdown-btn").addEventListener("click", async () => {
    const res = await api("/api/pc/power/request", { method: "POST", body: JSON.stringify({ name: "shutdown" }) });
    openPowerConfirmModal(res);
  });

  document.getElementById("confirm-cancel-btn").addEventListener("click", async () => {
    if (state.pendingPowerToken) {
      await api("/api/pc/power/confirm", { method: "POST", body: JSON.stringify({ token: state.pendingPowerToken, confirmed: false }) });
    }
    speakHudVoice("Command declined.", "decline");
    state.pendingPowerToken = null;
    confirmModal.hidden = true;
  });
  document.getElementById("confirm-accept-btn").addEventListener("click", async () => {
    if (state.pendingPowerToken) {
      const res = await api("/api/pc/power/confirm", { method: "POST", body: JSON.stringify({ token: state.pendingPowerToken, confirmed: true }) });
      pcStatus.textContent = res.message;
    }
    speakHudVoice("Command granted.", "grant");
    state.pendingPowerToken = null;
    confirmModal.hidden = true;
  });

  /* ========================================================================
     8. File Manager
     ======================================================================== */
  async function loadFileRoots() {
    const data = await api("/api/files/roots");
    const bar = document.getElementById("file-roots-bar");
    bar.innerHTML = "";
    data.roots.forEach((r) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn-outline btn-sm";
      b.textContent = r.name;
      b.addEventListener("click", () => loadDirectory(r.path));
      bar.appendChild(b);
    });
  }

  async function loadDirectory(path = null) {
    const summaryBox = document.getElementById("file-summary-box");
    summaryBox.hidden = true;
    const url = path ? `/api/files/list?path=${encodeURIComponent(path)}` : "/api/files/list";
    try {
      const data = await api(url);
      state.currentDir = data.current_path;
      state.parentDir = data.parent_path;
      document.getElementById("file-current-path").textContent = data.current_path;
      renderFileEntries(data.items);
    } catch (err) {
      document.getElementById("file-current-path").textContent = err.message;
    }
  }

  function renderFileEntries(items) {
    const list = document.getElementById("file-list");
    list.innerHTML = "";
    items.forEach((item) => {
      const li = document.createElement("li");
      li.className = "list-item";
      const label = document.createElement("span");
      label.textContent = `${item.is_dir ? "[DIR]" : "[FILE]"} ${item.name}${item.size_kb != null ? ` (${item.size_kb} KB)` : ""}`;
      const actions = document.createElement("div");
      actions.className = "row-actions";

      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "btn-outline btn-sm";
      openBtn.textContent = item.is_dir ? "Browse" : "Open";
      openBtn.addEventListener("click", () => {
        if (item.is_dir) loadDirectory(item.path);
        else api("/api/files/open", { method: "POST", body: JSON.stringify({ path: item.path }) });
      });
      actions.appendChild(openBtn);

      if (!item.is_dir && /\.(txt|md|py|js|html|css|json|csv|log)$/i.test(item.name)) {
        const sumBtn = document.createElement("button");
        sumBtn.type = "button";
        sumBtn.className = "btn-cyan btn-sm";
        sumBtn.textContent = "Summarize";
        sumBtn.addEventListener("click", async () => {
          const box = document.getElementById("file-summary-box");
          box.textContent = "Summarizing document...";
          box.hidden = false;
          try {
            const res = await api("/api/files/summarize", { method: "POST", body: JSON.stringify({ path: item.path }) });
            box.textContent = res.summary;
          } catch (err) {
            box.textContent = err.message;
          }
        });
        actions.appendChild(sumBtn);
      }

      li.append(label, actions);
      list.appendChild(li);
    });
  }

  document.getElementById("file-up-btn").addEventListener("click", () => {
    if (state.parentDir) loadDirectory(state.parentDir);
  });

  document.getElementById("file-search-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = document.getElementById("file-search-input").value.trim();
    if (!q) return;
    const data = await api(`/api/files/search?q=${encodeURIComponent(q)}`);
    document.getElementById("file-current-path").textContent = `Search results for "${q}" (${data.count})`;
    renderFileEntries(data.results);
  });

  /* ========================================================================
     9. Messaging & Email (Explicit Approval Before Sending)
     ======================================================================== */
  async function loadMessages() {
    const q = document.getElementById("msg-search-input").value.trim();
    try {
      const data = await api(`/api/messages?q=${encodeURIComponent(q)}`);
      const list = document.getElementById("messages-list");
      const emailList = document.getElementById("email-list");
      list.innerHTML = "";
      emailList.innerHTML = "";

      data.messages.forEach((m) => {
        const li = document.createElement("li");
        li.className = "list-item";
        const info = document.createElement("div");
        info.innerHTML = `<strong>${m.channel.toUpperCase()} · ${m.recipient}</strong> <span class="mono-tag">[${m.status}]</span><br><span>${m.body}</span>`;

        const btns = document.createElement("div");
        btns.className = "row-actions";
        if (m.direction === "outbound" && m.status === "draft") {
          const editBtn = document.createElement("button");
          editBtn.type = "button";
          editBtn.className = "btn-outline btn-sm";
          editBtn.textContent = "Edit";
          editBtn.addEventListener("click", () => {
            document.getElementById("draft-id").value = m.id;
            document.getElementById("draft-channel").value = m.channel;
            document.getElementById("draft-recipient").value = m.recipient;
            document.getElementById("draft-subject").value = m.subject || "";
            document.getElementById("draft-body").value = m.body;
          });

          const sendBtn = document.createElement("button");
          sendBtn.type = "button";
          sendBtn.className = "btn-cyan btn-sm";
          sendBtn.textContent = "Approve & Send";
          sendBtn.addEventListener("click", async () => {
            const res = await api(`/api/messages/${m.id}/send`, {
              method: "POST",
              body: JSON.stringify({ approved: true })
            });
            document.getElementById("msg-status-note").textContent = res.detail;
            await loadMessages();
          });
          btns.append(editBtn, sendBtn);
        }
        li.append(info, btns);
        list.appendChild(li);

        if (m.channel === "email") {
          emailList.appendChild(li.cloneNode(true));
        }
      });
    } catch (err) {
      document.getElementById("msg-status-note").textContent = err.message;
    }
  }

  document.getElementById("draft-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = document.getElementById("draft-id").value;
    const payload = {
      channel: document.getElementById("draft-channel").value,
      recipient: document.getElementById("draft-recipient").value,
      subject: document.getElementById("draft-subject").value,
      body: document.getElementById("draft-body").value
    };
    if (id) {
      await api(`/api/messages/${id}`, { method: "PUT", body: JSON.stringify(payload) });
    } else {
      await api("/api/messages/draft", { method: "POST", body: JSON.stringify(payload) });
    }
    document.getElementById("draft-form").reset();
    document.getElementById("draft-id").value = "";
    document.getElementById("msg-status-note").textContent = "Draft saved. Review and click 'Approve & Send' to dispatch.";
    await loadMessages();
  });

  document.getElementById("msg-search-input").addEventListener("input", loadMessages);
  document.getElementById("sync-email-btn").addEventListener("click", async () => {
    const res = await api("/api/messages/sync", { method: "POST" });
    document.getElementById("email-status-note").textContent = res.detail;
    await loadMessages();
  });

  /* ========================================================================
     10. Browser, Tasks, Notifications, Monitor, Settings & Security
     ======================================================================== */
  document.getElementById("browser-open-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const target = document.getElementById("browser-url-input").value.trim();
    if (!target) return;
    const res = await api("/api/browser/open", { method: "POST", body: JSON.stringify({ target }) });
    document.getElementById("browser-status").textContent = res.message;
  });

  document.getElementById("browser-search-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const target = document.getElementById("browser-search-input").value.trim();
    const engine = document.getElementById("browser-engine").value;
    if (!target) return;
    const res = await api("/api/browser/search", { method: "POST", body: JSON.stringify({ target, engine }) });
    document.getElementById("browser-status").textContent = res.message;
  });

  async function loadTasks() {
    const data = await api("/api/tasks");
    const list = document.getElementById("tasks-list");
    list.innerHTML = "";
    data.tasks.forEach((t) => {
      const li = document.createElement("li");
      li.className = "list-item";
      const span = document.createElement("span");
      span.textContent = `[${t.priority.toUpperCase()}] ${t.title} (${t.status})`;
      const acts = document.createElement("div");
      acts.className = "row-actions";
      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = "btn-outline btn-sm";
      toggleBtn.textContent = t.status === "done" ? "Reopen" : "Complete";
      toggleBtn.addEventListener("click", async () => {
        await api(`/api/tasks/${t.id}`, { method: "PATCH", body: JSON.stringify({ status: t.status === "done" ? "pending" : "done" }) });
        loadTasks();
      });
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-danger btn-sm";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        await api(`/api/tasks/${t.id}`, { method: "DELETE" });
        loadTasks();
      });
      acts.append(toggleBtn, delBtn);
      li.append(span, acts);
      list.appendChild(li);
    });
  }

  document.getElementById("task-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = document.getElementById("task-title-input").value.trim();
    const priority = document.getElementById("task-priority-input").value;
    if (!title) return;
    await api("/api/tasks", { method: "POST", body: JSON.stringify({ title, priority }) });
    document.getElementById("task-title-input").value = "";
    loadTasks();
  });

  async function loadNotifications() {
    const data = await api("/api/notifications");
    const list = document.getElementById("notifications-list");
    const badge = document.getElementById("notif-badge");
    list.innerHTML = "";
    let unread = 0;
    data.notifications.forEach((n) => {
      if (!n.is_read) unread++;
      const li = document.createElement("li");
      li.className = "list-item";
      li.innerHTML = `<div><strong>${n.title}</strong><br><span>${n.message}</span></div><span class="mono-tag">${n.is_read ? "READ" : "NEW"}</span>`;
      list.appendChild(li);
    });
    badge.textContent = String(unread);
    badge.hidden = unread === 0;
  }

  document.getElementById("read-all-notif-btn").addEventListener("click", async () => {
    await api("/api/notifications/read-all", { method: "POST" });
    loadNotifications();
  });
  document.getElementById("test-notif-btn").addEventListener("click", async () => {
    await api("/api/notifications/test", { method: "POST" });
    loadNotifications();
  });

  async function loadActivities() {
    const data = await api("/api/activities");
    const list = document.getElementById("recent-activities-list");
    list.innerHTML = "";
    data.activities.slice(0, 6).forEach((a) => {
      const li = document.createElement("li");
      li.className = "list-item";
      li.innerHTML = `<span><strong>${a.module}</strong>: ${a.action}</span><span class="mono-tag">${a.status}</span>`;
      list.appendChild(li);
    });
  }

  async function loadMonitorSnapshot() {
    const snap = await api("/api/monitor/snapshot");
    updateTelemetryUI(snap);
  }

  function renderMonitorDetails(d) {
    document.getElementById("mon-host").textContent = `${d.hostname} · ${d.os} · Up ${d.uptime}`;
    const grid = document.getElementById("monitor-stats-grid");
    grid.innerHTML = `
      <div class="stat-box"><span class="mono-tag">CPU (${d.cpu_cores} cores)</span><strong>${d.cpu_percent}%</strong></div>
      <div class="stat-box"><span class="mono-tag">RAM (${d.ram_used_gb}/${d.ram_total_gb} GB)</span><strong>${d.ram_percent}%</strong></div>
      <div class="stat-box"><span class="mono-tag">DISK FREE</span><strong>${d.disk_free_gb} GB</strong></div>
      <div class="stat-box"><span class="mono-tag">BATTERY</span><strong>${d.battery_percent != null ? d.battery_percent + "%" : "AC"}</strong></div>
    `;
    const tbody = document.getElementById("processes-tbody");
    tbody.innerHTML = "";
    (d.top_processes || []).forEach((p) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td>${p.pid}</td><td>${p.name}</td><td>${p.memory_percent}%</td>`;
      tbody.appendChild(tr);
    });
  }

  async function loadSettings() {
    const [data, voiceInfo] = await Promise.all([api("/api/settings"), api("/api/voice/status")]);
    const s = data.settings;
    const svc = data.connected_services;

    document.getElementById("set-ai-provider").value = s.ai_provider || "local_fallback";
    document.getElementById("set-ai-model").value = s.ai_model || "gpt-4o-mini";
    document.getElementById("set-tts-rate").value = s.tts_rate ?? 1;
    document.getElementById("set-tts-enabled").checked = Boolean(s.tts_enabled);
    document.getElementById("set-autostart").checked = Boolean(svc.windows_autostart);

    const voiceSelect = document.getElementById("set-tts-voice");
    voiceSelect.innerHTML = "";
    (voiceInfo.voices || []).forEach((v) => {
      const opt = document.createElement("option");
      opt.value = v;
      opt.textContent = v;
      if (v === s.tts_voice) opt.selected = true;
      voiceSelect.appendChild(opt);
    });

    document.getElementById("perm-windows").checked = Boolean(s.perm_windows_control);
    document.getElementById("perm-files").checked = Boolean(s.perm_file_access);
    document.getElementById("perm-screenshots").checked = Boolean(s.perm_screenshots);
    document.getElementById("perm-msg-read").checked = Boolean(s.perm_messaging_read);

    const svcList = document.getElementById("connected-services-list");
    svcList.innerHTML = `
      <li class="list-item"><span>AI Provider</span><span class="mono-tag">${s.ai_provider}</span></li>
      <li class="list-item"><span>OpenAI API Key</span><span class="mono-tag">${svc.openai_key_set ? "CONFIGURED" : "NOT SET"}</span></li>
      <li class="list-item"><span>Gemini API Key</span><span class="mono-tag">${svc.gemini_key_set ? "CONFIGURED" : "NOT SET"}</span></li>
      <li class="list-item"><span>Email SMTP/IMAP</span><span class="mono-tag">${svc.smtp_configured ? "READY" : "NOT SET"}</span></li>
      <li class="list-item"><span>Windows Startup</span><span class="mono-tag">${svc.windows_autostart ? "ENABLED" : "MANUAL"}</span></li>
    `;
  }

  document.getElementById("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const updates = {
      ai_provider: document.getElementById("set-ai-provider").value,
      ai_model: document.getElementById("set-ai-model").value.trim(),
      tts_voice: document.getElementById("set-tts-voice").value,
      tts_rate: Number(document.getElementById("set-tts-rate").value || 1),
      tts_enabled: document.getElementById("set-tts-enabled").checked
    };
    await api("/api/settings", { method: "PUT", body: JSON.stringify({ updates }) });
    const autostart = document.getElementById("set-autostart").checked;
    await api("/api/pc/autostart", { method: "POST", body: JSON.stringify({ enabled: autostart }) });
    document.getElementById("settings-status").textContent = "Settings and Windows Startup preference saved.";
    speakHudVoice("Settings granted.", "grant");
    loadSettings();
  });

  document.getElementById("secrets-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const statusEl = document.getElementById("secrets-status");
    const smtpUser = document.getElementById("sec-smtp-user").value.trim();
    const smtpPass = document.getElementById("sec-smtp-pass").value.trim();
    const payload = {
      openai_api_key: document.getElementById("sec-openai-key").value.trim(),
      gemini_api_key: document.getElementById("sec-gemini-key").value.trim(),
      smtp_user: smtpUser,
      smtp_password: smtpPass,
      smtp_host: document.getElementById("sec-smtp-host").value.trim() || (smtpUser ? "smtp.gmail.com" : ""),
      smtp_port: smtpUser ? "587" : "",
      imap_host: document.getElementById("sec-imap-host").value.trim() || (smtpUser ? "imap.gmail.com" : ""),
      imap_port: smtpUser ? "993" : "",
      messaging_webhook_url: document.getElementById("sec-webhook-url").value.trim()
    };
    try {
      const res = await api("/api/settings/secrets", { method: "POST", body: JSON.stringify(payload) });
      e.target.reset();
      statusEl.textContent = `Saved ${res.updated} backend credential(s). Connected services updated.`;
      speakHudVoice("Credentials granted.", "grant");
      await loadSettings();
    } catch (err) {
      speakHudVoice("Credentials declined.", "decline");
      statusEl.textContent = err.message;
    }
  });

  document.getElementById("change-password-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const statusEl = document.getElementById("sec-pass-status");
    try {
      const res = await api("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify({
          current_password: document.getElementById("cur-pass").value,
          new_password: document.getElementById("new-pass").value
        })
      });
      speakHudVoice("Password update granted.", "grant");
      statusEl.textContent = res.message;
      e.target.reset();
    } catch (err) {
      speakHudVoice("Password update declined.", "decline");
      statusEl.textContent = err.message;
    }
  });

  document.getElementById("reverify-os-btn").addEventListener("click", async () => {
    const statusEl = document.getElementById("sec-pass-status");
    try {
      const res = await api("/api/auth/windows-hello", { method: "POST" });
      speakHudVoice("Authentication granted.", "grant");
      statusEl.textContent = `Verified via ${res.method}.`;
    } catch (err) {
      speakHudVoice("Authentication declined.", "decline");
      statusEl.textContent = err.message;
    }
  });

  document.getElementById("save-perms-btn").addEventListener("click", async () => {
    const updates = {
      perm_windows_control: document.getElementById("perm-windows").checked,
      perm_file_access: document.getElementById("perm-files").checked,
      perm_screenshots: document.getElementById("perm-screenshots").checked,
      perm_messaging_read: document.getElementById("perm-msg-read").checked
    };
    await api("/api/settings", { method: "PUT", body: JSON.stringify({ updates }) });
    speakHudVoice("Permissions granted.", "grant");
    document.getElementById("perm-status").textContent = "Security permissions updated.";
  });

  // Toggle switches announce Granted / Declined when turned ON or OFF
  ["chat-speak-toggle", "set-tts-enabled", "set-autostart", "perm-windows", "perm-files", "perm-screenshots", "perm-msg-read"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) {
      el.addEventListener("change", () => {
        speakHudVoice(el.checked ? "Granted." : "Declined.", el.checked ? "grant" : "decline");
      });
    }
  });

  async function refreshAllModules() {
    const jobs = [
      loadChatHistory(),
      loadNotifications(),
      loadActivities(),
      loadSettings()
    ];
    if (state.role === "admin") {
      jobs.push(loadFileRoots(), loadMonitorSnapshot());
    }
    await Promise.all(jobs);
  }

  // Initialize onboarding state & restore session if token still valid
  initOnboardingStatus();
  if (state.token) {
    api("/api/auth/me")
      .then((me) => enterDashboard({ token: state.token, ...me }))
      .catch(() => handleLogout(false));
  }
})();
