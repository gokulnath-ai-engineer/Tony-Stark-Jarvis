# Tony-Stark-Jarvis

A full-stack personal AI assistant featuring an always-on **"Hey Dude"** voice wake daemon, Windows boot auto-start, an autonomous multi-step task runner, local Ollama / Groq LLM orchestration, OS & browser automation, a mobile-responsive PWA HUD, and a native Android Jetpack Compose client.

## Key Capabilities

- **Auto-Start on Laptop Boot & `"Hey Dude"` Wake Word**:
  - Run `Setup_AutoStart.bat` once so JARVIS launches automatically whenever your laptop boots and logs in (`JARVIS_AutoStart.vbs` in Windows Startup).
  - Passive low-CPU Windows SAPI wake listener waits quietly for **"Hey Dude"** (or **"Jarvis"**), then records and executes your voice commands and speaks replies aloud.
- **Autonomous Work & Task Execution (`task_runner.py`)**:
  - Executes OS commands, opens/closes apps, creates/reads/searches files, organizes `~/Downloads`, checks battery/CPU/RAM/LAN IP, runs Smart Home / Crypto / Fitness / Study Mode plugins, and plans multi-step work via local Ollama / Groq.
- **Active on Mobile (PWA + QR Connect + Android)**:
  - Open `http://<YOUR_PC_LAN_IP>:8000` on your phone (or scan the **Mobile Connect (QR)** code inside the HUD) to control your PC, assign tasks, and use browser `"Hey Dude"` voice wake on mobile.
  - Includes updated Android Jetpack Compose app in `JARVIS_Android_Native/MainActivity.kt` with runtime Server URL settings and TTS voice output.

## Quick Start

### 1. One-Click Launch (Windows)
- Double-click **`Start_JARVIS.bat`** to start:
  1. FastAPI Backend + Mobile PWA Server (`http://0.0.0.0:8000`)
  2. React HUD (`http://localhost:5173`)
  3. `"Hey Dude"` Always-On Voice Wake Daemon (`main.py --wake`)
- Double-click **`Setup_AutoStart.bat`** to enable automatic startup every time you turn on your laptop (or **`Remove_AutoStart.bat`** to disable it).

### 2. API Endpoints
- `GET /api/v1/health` — Live CPU, RAM, battery, DB, LLM, STT, LAN IP, and auto-start status
- `POST /api/v1/chat` — Send text/voice commands (`{"text": "...", "user_id": "..."}`)
- `POST /api/v1/tasks` & `GET /api/v1/tasks` — Assign autonomous multi-step work and inspect execution steps
- `POST /api/v1/voice` — Upload audio for STT transcription and execution
- `GET /api/v1/mobile/info` — Get PC LAN URL, WebSocket URL, and scannable SVG QR code
- `GET /api/v1/autostart` & `POST /api/v1/autostart` — Query or toggle Windows boot auto-start
- `GET /api/v1/plugins` — List active JARVIS plugins
- `GET /api/v1/history/{user_id}` & `DELETE /api/v1/history/{user_id}` — Fetch or clear conversation history
- `WS /ws` — Real-time WebSocket command & telemetry channel
