# Tony-Stark-Jarvis

A full-stack personal AI assistant featuring a FastAPI + SQLAlchemy backend, local Ollama / Groq LLM orchestration, OS & browser automation, a React HUD web interface, and a native Android Jetpack Compose client.

## Architecture

- **`JARVIS/JARVIS/`** — Core Python backend, intent parser, multi-agent brain (`BrainOrchestrator`), SQLite/MySQL persistence, scheduler, plugins, and FastAPI server (`backend.main:app`)
- **`frountend/`** — React + Vite HUD web application (`http://localhost:5173`)
- **`JARVIS_Android_Native/`** — Android Jetpack Compose client (`MainActivity.kt`)
- **`Start_JARVIS.bat`** — One-click Windows launcher for backend + frontend
- **`Start_OFFLINE_JARVIS.bat`** — Offline launcher for local FastAPI backend + CLI/voice core (`main.py`)

## Quick Start

### 1. Backend Setup

```bash
cd JARVIS/JARVIS
python -m venv .venv
.venv\Scripts\activate
pip install fastapi "uvicorn[standard]" websockets python-dotenv requests pydantic groq sqlalchemy pymysql cryptography python-multipart psutil pyttsx3 pyautogui pygetwindow apscheduler pyperclip
```

Optional `.env` configuration (copy `.env.example` to `.env` in the repo root or `JARVIS/JARVIS/.env`):
- **Database:** Automatically connects to MySQL if configured and running, or falls back cleanly to SQLite (`JARVIS/JARVIS/backend/database/jarvis_backend.db`).
- **LLM:** Uses local **Ollama** (`http://localhost:11434`) automatically when available, or falls back to **Groq** when `GROQ_API_KEY` is set.

Run the backend:
```bash
cd JARVIS/JARVIS
.venv\Scripts\python.exe -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

### 2. Frontend Setup

```bash
cd frountend
npm install
npm run dev
```

Open `http://localhost:5173` in your browser.

### 3. One-Click Launch (Windows)

Run `Start_JARVIS.bat` from the repository root to start both the FastAPI backend (`:8000`) and React frontend (`:5173`).

## API Endpoints

- `GET /api/v1/health` — Backend, database, LLM, and live CPU/RAM/uptime status
- `POST /api/v1/chat` — Send a text message (`{"text": "...", "user_id": "default_user"}`)
- `POST /api/v1/command` — Execute a command (`{"command": "...", "user_id": "default_user"}`)
- `POST /api/v1/voice` — Upload audio for STT transcription and execution
- `GET /api/v1/history/{user_id}` — Fetch recent conversation history
- `DELETE /api/v1/history/{user_id}` — Clear conversation history for a user
