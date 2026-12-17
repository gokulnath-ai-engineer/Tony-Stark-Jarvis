import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Set

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

_JARVIS_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _JARVIS_DIR.parent.parent
for _env_file in (_JARVIS_DIR / ".env", _REPO_ROOT / ".env"):
    if _env_file.exists():
        load_dotenv(dotenv_path=_env_file, override=False)
logging.basicConfig(level=logging.INFO)

from backend.api.routes import router  # noqa: E402
from backend.database.db import Base, SessionLocal, engine  # noqa: E402
from backend.services.jarvis_service import jarvis_core  # noqa: E402

try:
    Base.metadata.create_all(bind=engine)
    logging.info("[Backend] SQL schema bindings established cleanly.")
except Exception as e:
    logging.error(f"[Backend] SQL Configuration Interrupted: {e}")

_app_loop = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _app_loop
    _app_loop = asyncio.get_running_loop()

    def _broadcast_sync(payload: dict) -> None:
        if _app_loop and not _app_loop.is_closed():
            asyncio.run_coroutine_threadsafe(ws_manager.broadcast(payload), _app_loop)

    jarvis_core.set_ws_broadcast(_broadcast_sync)
    yield
    jarvis_core.set_ws_broadcast(None)


app = FastAPI(
    title="JARVIS Core & Mobile HUD Backend",
    description="FastAPI orchestration serving JARVIS AI intelligence, task runner, WebSocket telemetry, and Mobile PWA.",
    version="2.5.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api/v1")

FRONTEND_DIST = _REPO_ROOT / "frountend" / "dist"
if (FRONTEND_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")


class _WSManager:
    def __init__(self) -> None:
        self.connections: Set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.connections.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.connections.discard(ws)

    async def broadcast(self, payload: dict) -> None:
        dead = []
        raw = json.dumps(payload)
        for conn in list(self.connections):
            try:
                await conn.send_text(raw)
            except Exception:
                dead.append(conn)
        for conn in dead:
            self.connections.discard(conn)


ws_manager = _WSManager()


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await ws_manager.connect(websocket)
    try:
        await websocket.send_json({"type": "status", "data": jarvis_core.get_runtime_status()})
        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                msg = {"type": "command", "text": raw}

            msg_type = msg.get("type", "command")
            if msg_type == "ping":
                await websocket.send_json({"type": "pong", "data": jarvis_core.get_runtime_status()})
                continue

            text = (msg.get("text") or msg.get("command") or "").strip()
            user_id = msg.get("user_id") or "mobile_ws_user"
            if not text:
                continue

            db = SessionLocal()
            try:
                result = jarvis_core.process_input(text, user_id, db)
            finally:
                db.close()

            await websocket.send_json({"type": "response", "data": result})
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
    except Exception:
        ws_manager.disconnect(websocket)


@app.get("/")
def endpoint_home(request: Request):
    accept = (request.headers.get("accept") or "").lower()
    index_file = FRONTEND_DIST / "index.html"
    if "text/html" in accept and index_file.exists():
        return FileResponse(str(index_file))
    return {"message": "JARVIS Cloud Backend is strictly online.", "docs": "/docs", "mobile_hud": "/mobile"}


@app.get("/mobile")
def mobile_hud():
    index_file = FRONTEND_DIST / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return JSONResponse({"message": "Build frountend first with npm run build."}, status_code=404)


@app.get("/manifest.webmanifest")
def pwa_manifest():
    for candidate in (FRONTEND_DIST / "manifest.webmanifest", _REPO_ROOT / "frountend" / "public" / "manifest.webmanifest"):
        if candidate.exists():
            return FileResponse(str(candidate), media_type="application/manifest+json")
    return JSONResponse({"error": "manifest not found"}, status_code=404)


@app.get("/favicon.svg")
def pwa_favicon():
    for candidate in (FRONTEND_DIST / "favicon.svg", _REPO_ROOT / "frountend" / "public" / "favicon.svg"):
        if candidate.exists():
            return FileResponse(str(candidate), media_type="image/svg+xml")
    return JSONResponse({"error": "favicon not found"}, status_code=404)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("backend.main:app", host="127.0.0.1", port=port, reload=True)
