import base64
import io
import os
from typing import List

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from backend.database.db import engine, get_db
from backend.database.models import Conversation
from backend.schemas.request import (
    AutoStartToggleRequest,
    ChatRequest,
    CommandRequest,
    TaskAssignRequest,
    TaskConfirmRequest,
)
from backend.schemas.response import ConversationHistory, JarvisResponse
from backend.services.jarvis_service import jarvis_core


router = APIRouter()


@router.post("/chat", response_model=JarvisResponse)
def chat_endpoint(req: ChatRequest, db: Session = Depends(get_db)):
    try:
        result = jarvis_core.process_input(req.text, req.user_id, db)
        if result.get("status") == "error":
            raise HTTPException(status_code=400, detail=result.get("error"))
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Database or server error: {exc}")


@router.post("/voice", response_model=JarvisResponse)
async def voice_endpoint(
    file: UploadFile = File(...),
    user_id: str = Form("default_user"),
    db: Session = Depends(get_db),
):
    try:
        audio_bytes = await file.read()
        result = jarvis_core.process_voice(audio_bytes, user_id, db)
        if result.get("status") == "error":
            raise HTTPException(status_code=400, detail=result.get("error"))
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Voice processing error: {exc}")


@router.post("/command", response_model=JarvisResponse)
def command_endpoint(req: CommandRequest, db: Session = Depends(get_db)):
    try:
        result = jarvis_core.process_input(req.command, req.user_id, db)
        if result.get("status") == "error":
            raise HTTPException(status_code=400, detail=result.get("error"))
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"System error: {exc}")


@router.get("/history/{user_id}", response_model=List[ConversationHistory])
def history_endpoint(user_id: str, db: Session = Depends(get_db)):
    try:
        history = (
            db.query(Conversation)
            .filter(Conversation.user_id == user_id)
            .order_by(Conversation.timestamp.desc(), Conversation.id.desc())
            .limit(20)
            .all()
        )
        return history[::-1]
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Database retrieval error: {exc}")


@router.delete("/history/{user_id}")
def clear_history_endpoint(user_id: str, db: Session = Depends(get_db)):
    try:
        deleted = (
            db.query(Conversation)
            .filter(Conversation.user_id == user_id)
            .delete(synchronize_session=False)
        )
        db.commit()
        return {"status": "success", "deleted": deleted}
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Database clear error: {exc}")


@router.get("/health")
def health_endpoint():
    db_status = "offline"
    try:
        from sqlalchemy import text

        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            db_status = "online"
    except Exception as exc:
        db_status = f"error: {exc}"

    runtime = jarvis_core.get_runtime_status()
    return {
        "status": "online",
        "database": db_status,
        "greeting": jarvis_core.get_greeting(),
        **runtime,
    }


@router.get("/tasks")
def list_tasks_endpoint(limit: int = 50):
    return {"status": "success", "tasks": jarvis_core.task_runner.list_tasks(limit=limit)}


@router.delete("/tasks")
def clear_tasks_endpoint():
    deleted = jarvis_core.task_runner.clear_tasks()
    return {"status": "success", "deleted": deleted}


@router.post("/tasks")
def assign_task_endpoint(req: TaskAssignRequest, db: Session = Depends(get_db)):
    result = jarvis_core.assign_task(
        req.task,
        req.user_id,
        db,
        background=True,
        auto_confirm=req.auto_confirm,
    )
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result.get("error"))
    return result


@router.get("/tasks/{task_id}")
def get_task_endpoint(task_id: str):
    task = jarvis_core.task_runner.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found.")
    return {"status": "success", "task": task}


@router.post("/tasks/{task_id}/confirm")
def confirm_task_endpoint(task_id: str, req: TaskConfirmRequest):
    res = jarvis_core.task_runner.confirm_task(task_id, req.approved)
    if res.get("status") == "error":
        raise HTTPException(status_code=400, detail=res.get("error"))
    return res


@router.post("/tasks/{task_id}/cancel")
def cancel_task_endpoint(task_id: str):
    res = jarvis_core.task_runner.cancel_task(task_id)
    if res.get("status") == "error":
        raise HTTPException(status_code=404, detail=res.get("error"))
    return res


@router.post("/tasks/{task_id}/undo")
def undo_task_endpoint(task_id: str):
    res = jarvis_core.task_runner.undo_task(task_id)
    if res.get("status") == "error":
        raise HTTPException(status_code=400, detail=res.get("error"))
    return res


@router.get("/events")
def list_events_endpoint(after_id: int = 0):
    return {"status": "success", "events": jarvis_core.get_events(after_id)}


@router.get("/plugins")
def list_plugins_endpoint():
    return {"status": "success", "plugins": jarvis_core.list_plugins()}


@router.get("/autostart")
def get_autostart_endpoint():
    import autostart

    return {
        "enabled": autostart.is_installed(),
        "path": str(autostart.VBS_PATH),
    }


@router.post("/autostart")
def set_autostart_endpoint(req: AutoStartToggleRequest):
    import autostart

    if req.enabled:
        path = autostart.install_autostart()
        return {"status": "success", "enabled": True, "path": str(path)}
    autostart.remove_autostart()
    return {"status": "success", "enabled": False, "path": str(autostart.VBS_PATH)}


@router.get("/mobile/info")
def mobile_info_endpoint(request: Request):
    from task_runner import get_lan_ips

    port = int(os.environ.get("PORT", request.url.port or 8000))
    ips = get_lan_ips()
    primary_ip = ips[0] if ips else "127.0.0.1"
    mobile_url = f"http://{primary_ip}:{port}"
    ws_url = f"ws://{primary_ip}:{port}/ws"

    qr_data_uri = ""
    try:
        import qrcode
        import qrcode.image.svg

        qr = qrcode.QRCode(box_size=8, border=2)
        qr.add_data(mobile_url)
        qr.make(fit=True)
        img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
        buf = io.BytesIO()
        img.save(buf)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        qr_data_uri = f"data:image/svg+xml;base64,{b64}"
    except Exception:
        pass

    return {
        "lan_ips": ips,
        "mobile_url": mobile_url,
        "ws_url": ws_url,
        "qr_svg_data_uri": qr_data_uri,
    }
