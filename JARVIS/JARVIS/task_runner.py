"""
JARVIS Autonomous Big-Task & Plugin Runner
==========================================
Reused across Desktop HUD, Mobile PWA, WebSocket, and Voice CLI:
  - Explicit step-by-step planning shown in the Working panel
  - Step-by-step execution with post-step verification and 1 automatic retry on failure
  - Background non-blocking execution ("On it, Mr. Red" returned immediately)
  - Offline pause/resume without repeating completed steps
  - Confirmation gates for deleting/moving files, running code/shell, and sending anything
  - Undoable file organization
  - Strict refusal of any payments or banking operations
  - Immediate cancellation on "Jarvis stop"
  - Supports Word (.docx), PowerPoint (.pptx), Excel (.xlsx), writing & running code,
    organizing files/folders, web research with summary, and plugins.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("JARVIS.TaskRunner")

_ACTIVITY_DB_PATH = Path(__file__).resolve().parent / "memory_pkg" / "jarvis.db"

_PAYMENT_BANKING_PATTERN = re.compile(
    r"\b("
    r"pay|payment|payments|bank|banking|netbanking|upi|gpay|google\s*pay|phonepe|paytm|"
    r"credit\s*card|debit\s*card|card\s*number|cvv|ifsc|neft|rtgs|imps|"
    r"transfer\s+money|send\s+money|wire\s+money|checkout|pay\s+bill|pay\s+bills|"
    r"account\s+balance|bank\s+account|wallet\s+transfer|razorpay|stripe|paypal"
    r")\b",
    re.IGNORECASE,
)

_UNSAFE_CMD_PATTERNS = (
    r"\bformat\b",
    r"\bdiskpart\b",
    r"\bshutdown\b",
    r"\brestart-computer\b",
    r"\bstop-computer\b",
    r"\breg\s+delete\b",
    r"\bcipher\s+/w\b",
    r"\brm\s+-rf\b",
    r"\bdel\s+/[sqf]",
    r"\brmdir\s+/s",
    r"remove-item.*-recurse",
)

_CONFIRM_TOOLS = {
    "delete_file",
    "move_file",
    "organize_files",
    "organize_downloads",
    "run_code",
    "run_command",
    "send_message",
    "send_whatsapp",
    "send_telegram",
}

_INTERNET_TOOLS = {
    "web_research",
    "search_web",
}

_DOWNLOAD_CATEGORIES: Dict[str, tuple[str, ...]] = {
    "Images": (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico"),
    "Documents": (".pdf", ".doc", ".docx", ".txt", ".md", ".ppt", ".pptx", ".xls", ".xlsx", ".csv"),
    "Archives": (".zip", ".rar", ".7z", ".tar", ".gz"),
    "Installers": (".exe", ".msi", ".msix", ".apk"),
    "Media": (".mp3", ".wav", ".mp4", ".mkv", ".avi", ".mov", ".flac"),
    "Code": (".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".json", ".sql", ".java", ".kt"),
}

_UNDO_DIR = Path(__file__).resolve().parent / "logs" / "undo_manifests"


def is_payment_or_banking_request(text: str) -> bool:
    """Return True if the request attempts payments or banking operations."""
    return bool(_PAYMENT_BANKING_PATTERN.search(text or ""))


@dataclass
class PlanStep:
    index: int
    tool: str
    args: Dict[str, Any] = field(default_factory=dict)
    description: str = ""
    requires_confirmation: bool = False
    requires_internet: bool = False
    status: str = "pending"  # pending | waiting_confirmation | running | paused_offline | completed | failed | cancelled
    attempts: int = 0
    result: str = ""
    verified: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TaskRecord:
    id: str
    title: str
    status: str  # queued | running | waiting_confirmation | paused_offline | completed | failed | cancelled
    source: str = "hud"  # hud | voice | mobile | api
    kind: str = "big_task"  # big_task | action
    plan: List[PlanStep] = field(default_factory=list)
    current_step: int = 0
    completed_step_indices: List[int] = field(default_factory=list)
    pending_confirmation: Optional[Dict[str, Any]] = None
    undo_available: bool = False
    undo_moves: List[Dict[str, str]] = field(default_factory=list)
    undone: bool = False
    steps: List[str] = field(default_factory=list)
    result: str = ""
    error: Optional[str] = None
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    finished_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "source": self.source,
            "kind": self.kind,
            "plan": [p.to_dict() for p in self.plan],
            "current_step": self.current_step,
            "completed_step_indices": list(self.completed_step_indices),
            "pending_confirmation": self.pending_confirmation,
            "undo_available": self.undo_available,
            "undo_count": len(self.undo_moves),
            "undone": self.undone,
            "steps": list(self.steps),
            "result": self.result,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "finished_at": self.finished_at,
        }


class TaskActivityStore:
    """SQLite-backed shared task feed so HUD, Voice, Mobile, and CLI stay synced."""

    def __init__(self, db_path: Path = _ACTIVITY_DB_PATH) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS task_activity (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        id TEXT UNIQUE NOT NULL,
                        title TEXT NOT NULL,
                        status TEXT NOT NULL,
                        source TEXT NOT NULL DEFAULT 'hud',
                        kind TEXT NOT NULL DEFAULT 'big_task',
                        payload_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.commit()

    def upsert(self, record: TaskRecord) -> None:
        record.updated_at = datetime.now().isoformat(timespec="seconds")
        payload = json.dumps(record.to_dict())
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO task_activity (id, title, status, source, kind, payload_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        status = excluded.status,
                        source = excluded.source,
                        kind = excluded.kind,
                        payload_json = excluded.payload_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        record.id,
                        record.title,
                        record.status,
                        record.source,
                        record.kind,
                        payload,
                        record.created_at,
                        record.updated_at,
                    ),
                )
                conn.commit()

    def list_recent(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT payload_json FROM task_activity ORDER BY seq DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            try:
                out.append(json.loads(row["payload_json"]))
            except Exception:
                continue
        return out

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT payload_json FROM task_activity WHERE id = ?",
                    (task_id,),
                ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["payload_json"])
        except Exception:
            return None

    def clear(self) -> int:
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute("DELETE FROM task_activity")
                conn.commit()
                return cur.rowcount


def get_lan_ips() -> List[str]:
    """Return local non-loopback IPv4 addresses."""
    ips: List[str] = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            primary = sock.getsockname()[0]
            if primary and not primary.startswith("127."):
                ips.append(primary)
        finally:
            sock.close()
    except Exception:
        pass
    try:
        host_ips = socket.gethostbyname_ex(socket.gethostname())[2]
        for ip in host_ips:
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


class PluginBridge:
    """Loads and routes natural commands to JARVIS/plugins."""

    def __init__(self, plugins_dir: Optional[Path] = None) -> None:
        self._dir = plugins_dir or (Path(__file__).resolve().parent / "plugins")
        self._loader = None
        self._loaded = False

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            from plugins.plugin_loader import PluginLoader

            self._loader = PluginLoader(plugins_dir=str(self._dir))
            self._loader.load_all_plugins()
        except Exception as exc:
            logger.warning("[TaskRunner] Plugin loader unavailable: %s", exc)
            self._loader = None

    def list_plugins(self) -> List[Dict[str, Any]]:
        self._ensure_loaded()
        if not self._loader:
            return []
        return [
            {
                "id": plugin_id,
                "name": plugin.metadata.name,
                "description": plugin.metadata.description,
                "triggers": plugin.metadata.trigger_words,
            }
            for plugin_id, plugin in self._loader.plugins.items()
        ]

    def match_and_execute(self, command: str) -> Optional[str]:
        self._ensure_loaded()
        if not self._loader or not self._loader.plugins:
            return None
        lowered = command.lower()
        best_plugin = None
        best_score = 0
        for plugin in self._loader.plugins.values():
            if not getattr(plugin, "enabled", True):
                continue
            triggers = plugin.metadata.trigger_words or []
            score = sum(1 for tw in triggers if tw.lower() in lowered)
            if score > best_score:
                best_score = score
                best_plugin = plugin
        if best_plugin is None or best_score == 0:
            return None
        try:
            res = best_plugin.execute(command, {})
            if isinstance(res, dict):
                return res.get("message") or res.get("response") or json.dumps(res)
            return str(res)
        except Exception as exc:
            logger.warning("[TaskRunner] Plugin '%s' error: %s", best_plugin.metadata.name, exc)
            return None


def resolve_safe_path(path_spec: str) -> Path:
    """Resolve user-friendly paths like 'Desktop/report.docx' safely."""
    home = Path.home()
    cleaned = (path_spec or "").strip().strip('"').strip("'")
    if not cleaned:
        return (home / "Desktop" / f"jarvis_output_{int(time.time())}.txt").resolve()

    lowered = cleaned.lower().replace("\\", "/")
    prefixes = {
        "desktop/": home / "Desktop",
        "documents/": home / "Documents",
        "downloads/": home / "Downloads",
        "pictures/": home / "Pictures",
        "music/": home / "Music",
        "videos/": home / "Videos",
    }
    for prefix, base in prefixes.items():
        if lowered.startswith(prefix):
            rel = cleaned[len(prefix):].lstrip("/\\")
            return (base / rel).resolve()

    if lowered in {"desktop", "documents", "downloads", "pictures", "music", "videos"}:
        return (home / lowered.capitalize()).resolve()

    candidate = Path(cleaned).expanduser()
    if not candidate.is_absolute():
        return (home / "Desktop" / candidate).resolve()
    return candidate.resolve()


class _TaskRuntime:
    def __init__(self, record: TaskRecord) -> None:
        self.record = record
        self.cancel_event = threading.Event()
        self.confirm_event = threading.Event()
        self.confirm_approved: Optional[bool] = None
        self.active_proc: Optional[subprocess.Popen] = None
        self.thread: Optional[threading.Thread] = None


class AutonomousTaskRunner:
    """Plans, displays, confirms, executes, verifies, pauses/resumes, and undoes big tasks."""

    def __init__(
        self,
        device_manager=None,
        memory=None,
        connectivity_monitor=None,
        on_task_update: Optional[Callable[[TaskRecord, str], None]] = None,
        store: Optional[TaskActivityStore] = None,
    ) -> None:
        self.dm = device_manager
        self.memory = memory
        self.connectivity = connectivity_monitor
        self.on_task_update = on_task_update
        self.store = store or TaskActivityStore()
        self.plugins = PluginBridge()
        self.tasks: List[TaskRecord] = []
        self._runtimes: Dict[str, _TaskRuntime] = {}
        self._lock = threading.Lock()

    def set_connectivity_monitor(self, monitor) -> None:
        self.connectivity = monitor

    def set_update_callback(self, cb: Callable[[TaskRecord, str], None]) -> None:
        self.on_task_update = cb

    def _emit_update(self, record: TaskRecord, announcement: str = "") -> None:
        try:
            self.store.upsert(record)
        except Exception as exc:
            logger.debug("[TaskRunner] Store upsert error: %s", exc)
        if self.on_task_update:
            try:
                self.on_task_update(record, announcement)
            except Exception as exc:
                logger.debug("[TaskRunner] Update callback error: %s", exc)

    def log_action(
        self,
        title: str,
        result: str,
        source: str = "hud",
        intent_name: str = "action",
        status: str = "completed",
    ) -> TaskRecord:
        """Record any regular action/command so every JARVIS activity is visible on screen."""
        step = PlanStep(
            index=1,
            tool=intent_name,
            description=title.strip()[:80],
            status=status,
            attempts=1,
            result=result,
            verified=(status == "completed"),
        )
        record = TaskRecord(
            id=uuid.uuid4().hex[:8],
            title=title.strip(),
            status=status,
            source=source,
            kind="action",
            plan=[step],
            current_step=1,
            completed_step_indices=[1] if status == "completed" else [],
            steps=[f"[1] {intent_name}: {result}"],
            result=result,
            finished_at=datetime.now().isoformat(timespec="seconds"),
        )
        with self._lock:
            self.tasks.append(record)
        self._emit_update(record, "")
        return record

    def _is_online(self) -> bool:
        if self.connectivity is not None:
            return bool(self.connectivity.online)
        from connectivity import probe_internet
        return probe_internet(timeout=1.5)

    def list_tasks(self, limit: int = 50) -> List[Dict[str, Any]]:
        try:
            db_rows = self.store.list_recent(limit=limit)
        except Exception:
            db_rows = []
        with self._lock:
            live_map = {t.id: t.to_dict() for t in self.tasks}
        merged: List[Dict[str, Any]] = []
        seen = set()
        # Keep newest live tasks first, then DB-persisted tasks (including from Voice CLI)
        for tid in reversed(list(live_map.keys())):
            merged.append(live_map[tid])
            seen.add(tid)
        for row in db_rows:
            tid = row.get("id")
            if tid and tid not in seen:
                merged.append(row)
                seen.add(tid)
        merged.sort(key=lambda r: (r.get("updated_at") or r.get("created_at") or ""), reverse=True)
        return merged[:limit]

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            rt = self._runtimes.get(task_id)
            if rt:
                return rt.record.to_dict()
        return self.store.get(task_id)

    def clear_tasks(self) -> int:
        with self._lock:
            self.tasks = [
                t for t in self.tasks
                if t.status in {"queued", "running", "waiting_confirmation", "paused_offline"}
            ]
        return self.store.clear()

    def has_active_task(self) -> bool:
        with self._lock:
            return any(
                t.status in {"queued", "running", "waiting_confirmation", "paused_offline"}
                for t in self.tasks
            )

    def get_waiting_confirmation_task(self) -> Optional[TaskRecord]:
        with self._lock:
            for t in reversed(self.tasks):
                if t.status == "waiting_confirmation":
                    return t
            return None

    # ── Confirmation, Cancellation, and Undo ───────────────────────────────

    def confirm_task(self, task_id: str, approved: bool) -> Dict[str, Any]:
        with self._lock:
            rt = self._runtimes.get(task_id)
        if not rt:
            return {"status": "error", "error": f"Task {task_id} not found."}
        if rt.record.status != "waiting_confirmation":
            return {"status": "error", "error": f"Task {task_id} is not waiting for confirmation."}
        rt.confirm_approved = approved
        rt.confirm_event.set()
        return {"status": "success", "task": rt.record.to_dict()}

    def cancel_task(self, task_id: str, reason: str = "Cancelled by Mr. Red.") -> Dict[str, Any]:
        with self._lock:
            rt = self._runtimes.get(task_id)
        if not rt:
            return {"status": "error", "error": f"Task {task_id} not found."}
        rt.cancel_event.set()
        rt.confirm_approved = False
        rt.confirm_event.set()
        proc = rt.active_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        rt.record.status = "cancelled"
        rt.record.pending_confirmation = None
        rt.record.error = reason
        rt.record.result = reason
        rt.record.finished_at = datetime.now().isoformat(timespec="seconds")
        self._emit_update(rt.record, "Task cancelled, Mr. Red.")
        return {"status": "success", "task": rt.record.to_dict()}

    def cancel_active_tasks(self, reason: str = "Cancelled by Mr. Red ('Jarvis stop').") -> int:
        with self._lock:
            active_ids = [
                t.id
                for t in self.tasks
                if t.status in {"queued", "running", "waiting_confirmation", "paused_offline"}
            ]
        for tid in active_ids:
            self.cancel_task(tid, reason=reason)
        return len(active_ids)

    def undo_task(self, task_id: str) -> Dict[str, Any]:
        with self._lock:
            rt = self._runtimes.get(task_id)
            record = rt.record if rt else None

        moves: List[Dict[str, str]] = []
        if record and record.undo_moves:
            moves = list(record.undo_moves)
        else:
            manifest = _UNDO_DIR / f"undo_{task_id}.json"
            if manifest.exists():
                moves = json.loads(manifest.read_text(encoding="utf-8"))

        if not moves:
            return {"status": "error", "error": f"No undoable file moves found for task {task_id}."}

        restored = 0
        errors: List[str] = []
        created_dirs = set()
        for mv in reversed(moves):
            src = Path(mv["from"])
            dst = Path(mv["to"])
            if dst.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.move(str(dst), str(src))
                    restored += 1
                    created_dirs.add(dst.parent)
                except Exception as exc:
                    errors.append(f"{dst.name}: {exc}")

        for folder in created_dirs:
            try:
                if folder.exists() and folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
            except Exception:
                pass

        if record:
            record.undone = True
            record.undo_available = False
            msg = f"Undid file organization: restored {restored} file(s)."
            if errors:
                msg += f" Errors: {'; '.join(errors)}"
            record.steps.append(f"[UNDO] {msg}")
            record.result = msg
            self._emit_update(record, f"Restored {restored} files, Mr. Red.")
            return {"status": "success" if not errors else "partial", "restored": restored, "task": record.to_dict()}

        return {"status": "success" if not errors else "partial", "restored": restored, "errors": errors}

    # ── Direct System, Office, Code & Research Primitives ──────────────────

    def battery_status(self) -> str:
        try:
            import psutil

            bat = psutil.sensors_battery()
            if bat is None:
                return "No battery detected (desktop or AC power), Mr. Red."
            state = "charging" if bat.power_plugged else "on battery"
            mins = ""
            if not bat.power_plugged and bat.secsleft not in (-1, -2):
                hrs = bat.secsleft // 3600
                rem_m = (bat.secsleft % 3600) // 60
                mins = f", about {hrs}h {rem_m}m remaining"
            return f"Battery is at {bat.percent:.0f}% ({state}{mins}), Mr. Red."
        except Exception as exc:
            return f"Could not check battery status: {exc}"

    def network_info(self) -> str:
        ips = get_lan_ips()
        if not ips:
            return "No active LAN network interface detected, Mr. Red."
        return f"Local IP: {ips[0]} (Offline/Localhost bound at 127.0.0.1:8000)."

    def set_brightness(self, level: int) -> str:
        level = max(10, min(100, int(level)))
        if os.name != "nt":
            return "Brightness control is only supported on Windows."
        cmd = (
            f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods)"
            f".WmiSetBrightness(1,{level})"
        )
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=5)
        if proc.returncode == 0:
            return f"Screen brightness set to {level}%, Mr. Red."
        raise RuntimeError(proc.stderr.strip() or "Brightness adjustment failed.")

    def media_control(self, action: str) -> str:
        key_map = {
            "play_pause": ("playpause", "Toggled media playback, Mr. Red."),
            "next": ("nexttrack", "Skipped to next track, Mr. Red."),
            "prev": ("prevtrack", "Returned to previous track, Mr. Red."),
        }
        key, msg = key_map.get(action, ("playpause", "Media command sent."))
        import pyautogui
        pyautogui.press(key)
        return msg

    def create_file(self, path_spec: str, content: str) -> Dict[str, Any]:
        target = resolve_safe_path(path_spec)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"path": str(target), "message": f"Created file {target} ({len(content)} chars)."}

    def create_word_doc(self, path_spec: str, title: str, content: str) -> Dict[str, Any]:
        from docx import Document

        target = resolve_safe_path(path_spec)
        if target.suffix.lower() != ".docx":
            target = target.with_suffix(".docx")
        target.parent.mkdir(parents=True, exist_ok=True)

        doc = Document()
        doc.add_heading(title or "JARVIS Report", level=1)
        for block in (content or "Generated by JARVIS.").split("\n\n"):
            cleaned = block.strip()
            if not cleaned:
                continue
            if cleaned.startswith("# "):
                doc.add_heading(cleaned[2:].strip(), level=2)
            elif cleaned.startswith("- "):
                for line in cleaned.splitlines():
                    doc.add_paragraph(line.lstrip("- ").strip(), style="List Bullet")
            else:
                doc.add_paragraph(cleaned)
        doc.save(str(target))
        return {"path": str(target), "message": f"Created Word document {target}."}

    def create_ppt_deck(self, path_spec: str, title: str, slides: List[Dict[str, Any]]) -> Dict[str, Any]:
        from pptx import Presentation

        target = resolve_safe_path(path_spec)
        if target.suffix.lower() != ".pptx":
            target = target.with_suffix(".pptx")
        target.parent.mkdir(parents=True, exist_ok=True)

        prs = Presentation()
        cover = prs.slides.add_slide(prs.slide_layouts[0])
        cover.shapes.title.text = title or "JARVIS Presentation"
        if len(cover.placeholders) > 1:
            cover.placeholders[1].text = f"Prepared for Mr. Red • {datetime.now():%Y-%m-%d}"

        for s in (slides or [{"title": "Overview", "bullets": ["Generated automatically by JARVIS."]}]):
            slide = prs.slides.add_slide(prs.slide_layouts[1])
            slide.shapes.title.text = str(s.get("title", "Slide"))
            tf = slide.placeholders[1].text_frame
            bullets = s.get("bullets") or [str(s.get("body", ""))]
            tf.text = str(bullets[0]) if bullets else ""
            for b in bullets[1:]:
                p = tf.add_paragraph()
                p.text = str(b)
        prs.save(str(target))
        return {"path": str(target), "slide_count": len(prs.slides), "message": f"Created PowerPoint {target} ({len(prs.slides)} slides)."}

    def create_excel_sheet(
        self,
        path_spec: str,
        sheet_name: str,
        headers: List[str],
        rows: List[List[Any]],
    ) -> Dict[str, Any]:
        from openpyxl import Workbook

        target = resolve_safe_path(path_spec)
        if target.suffix.lower() != ".xlsx":
            target = target.with_suffix(".xlsx")
        target.parent.mkdir(parents=True, exist_ok=True)

        wb = Workbook()
        ws = wb.active
        ws.title = (sheet_name or "Data")[:31]
        if headers:
            ws.append(list(headers))
        for r in rows:
            ws.append(list(r))
        wb.save(str(target))
        return {"path": str(target), "rows": len(rows), "message": f"Created Excel workbook {target} ({len(rows)} data rows)."}

    def read_file(self, path_spec: str) -> str:
        target = resolve_safe_path(path_spec)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"File not found: {target}")
        text = target.read_text(encoding="utf-8", errors="replace")
        return text[:1500] + ("\n...[truncated]" if len(text) > 1500 else "")

    def list_files(self, dir_spec: str = "Desktop") -> str:
        target = resolve_safe_path(dir_spec)
        if not target.exists() or not target.is_dir():
            raise FileNotFoundError(f"Directory not found: {target}")
        items = sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir())[:30]
        if not items:
            return f"{target} is empty."
        return f"Files in {target}: " + ", ".join(items)

    def find_files(self, query: str, dir_spec: str = "~") -> str:
        base = Path(dir_spec).expanduser() if dir_spec == "~" else resolve_safe_path(dir_spec)
        if not base.exists():
            raise FileNotFoundError(f"Directory not found: {base}")
        matches = []
        for p in base.rglob(f"*{query}*"):
            if any(part.startswith(".") or part in {"node_modules", ".venv", "__pycache__"} for part in p.parts):
                continue
            matches.append(str(p))
            if len(matches) >= 10:
                break
        if not matches:
            return f"No files matching '{query}' found under {base}."
        return "Found files: " + " | ".join(matches)

    def move_file(self, src_spec: str, dst_spec: str, record: Optional[TaskRecord] = None) -> Dict[str, Any]:
        src = resolve_safe_path(src_spec)
        dst = resolve_safe_path(dst_spec)
        if not src.exists():
            raise FileNotFoundError(f"Source not found: {src}")
        if dst.exists() and dst.is_dir():
            dst = dst / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        if record is not None:
            record.undo_moves.append({"from": str(src), "to": str(dst)})
            record.undo_available = True
            self._save_undo_manifest(record)
        return {"from": str(src), "to": str(dst), "message": f"Moved {src.name} -> {dst}"}

    def delete_file(self, path_spec: str) -> Dict[str, Any]:
        target = resolve_safe_path(path_spec)
        if not target.exists():
            raise FileNotFoundError(f"File not found: {target}")
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return {"deleted": str(target), "message": f"Deleted {target}"}

    def organize_files(self, dir_spec: str = "Downloads", record: Optional[TaskRecord] = None) -> Dict[str, Any]:
        target_dir = resolve_safe_path(dir_spec)
        if not target_dir.exists() or not target_dir.is_dir():
            raise FileNotFoundError(f"Directory not found: {target_dir}")
        moved: Dict[str, int] = {}
        moves_list: List[Dict[str, str]] = []
        for item in sorted(target_dir.iterdir()):
            if not item.is_file() or item.name.startswith("."):
                continue
            ext = item.suffix.lower()
            dest_cat = "Other"
            for cat, exts in _DOWNLOAD_CATEGORIES.items():
                if ext in exts:
                    dest_cat = cat
                    break
            dest_dir = target_dir / dest_cat
            dest_dir.mkdir(exist_ok=True)
            dest_path = dest_dir / item.name
            if dest_path.exists():
                dest_path = dest_dir / f"{item.stem}_{int(time.time())}{item.suffix}"
            shutil.move(str(item), str(dest_path))
            moves_list.append({"from": str(item), "to": str(dest_path)})
            moved[dest_cat] = moved.get(dest_cat, 0) + 1

        if record is not None and moves_list:
            record.undo_moves.extend(moves_list)
            record.undo_available = True
            self._save_undo_manifest(record)

        if not moved:
            return {"directory": str(target_dir), "moved": 0, "message": f"{target_dir} is already organized."}
        summary = ", ".join(f"{count} {cat}" for cat, count in moved.items())
        return {"directory": str(target_dir), "moved": len(moves_list), "message": f"Organized {target_dir}: {summary} (undoable)."}

    def _save_undo_manifest(self, record: TaskRecord) -> None:
        _UNDO_DIR.mkdir(parents=True, exist_ok=True)
        manifest = _UNDO_DIR / f"undo_{record.id}.json"
        manifest.write_text(json.dumps(record.undo_moves, indent=2), encoding="utf-8")

    def run_code(self, path_spec: str, rt: Optional[_TaskRuntime] = None) -> Dict[str, Any]:
        target = resolve_safe_path(path_spec)
        if not target.exists():
            raise FileNotFoundError(f"Code file not found: {target}")
        ext = target.suffix.lower()
        if ext == ".py":
            cmd = [sys.executable, str(target)]
        elif ext in {".ps1"}:
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(target)]
        else:
            raise ValueError(f"Unsupported runnable code extension: {ext}")

        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if rt is not None:
            rt.active_proc = proc
        try:
            stdout, stderr = proc.communicate(timeout=20)
        finally:
            if rt is not None:
                rt.active_proc = None

        if proc.returncode != 0:
            raise RuntimeError(f"Exit {proc.returncode}: {(stderr or stdout).strip()}")
        out = (stdout or "").strip()
        return {"path": str(target), "returncode": proc.returncode, "stdout": out, "message": f"Executed {target.name}: {out[:300] or 'OK (exit 0)'}"}

    def run_safe_command(self, command: str, rt: Optional[_TaskRuntime] = None) -> Dict[str, Any]:
        lowered = command.lower()
        for pat in _UNSAFE_CMD_PATTERNS:
            if re.search(pat, lowered):
                raise PermissionError(f"Blocked potentially destructive command: {command}")
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", command],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if rt is not None:
            rt.active_proc = proc
        try:
            stdout, stderr = proc.communicate(timeout=20)
        finally:
            if rt is not None:
                rt.active_proc = None
        if proc.returncode != 0:
            raise RuntimeError(f"Exit {proc.returncode}: {(stderr or stdout).strip()}")
        out = (stdout or "").strip()
        return {"returncode": 0, "stdout": out, "message": out[:600] if out else "Command completed (exit 0)."}

    def web_research(self, query: str, llm_fn: Optional[Callable[[str], str]] = None) -> Dict[str, Any]:
        import requests
        from bs4 import BeautifulSoup

        if not self._is_online():
            raise ConnectionError("Internet offline — cannot run web research.")

        snippets: List[str] = []
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JARVIS/2.5"}

        # 1. DuckDuckGo HTML search
        try:
            url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote_plus(query)}"
            resp = requests.get(url, headers=headers, timeout=10)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            for res in soup.select(".result")[:5]:
                title_el = res.select_one(".result__a")
                snip_el = res.select_one(".result__snippet")
                title = title_el.get_text(" ", strip=True) if title_el else ""
                snip = snip_el.get_text(" ", strip=True) if snip_el else ""
                if title or snip:
                    snippets.append(f"- {title}: {snip}".strip(": "))
        except Exception as exc:
            logger.debug("[WebResearch] DDG HTML failed: %s", exc)

        # 2. Wikipedia REST summary fallback if needed
        if not snippets:
            try:
                wiki_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(query.replace(' ', '_'))}"
                wresp = requests.get(wiki_url, headers=headers, timeout=8)
                if wresp.status_code == 200:
                    data = wresp.json()
                    extract = (data.get("extract") or "").strip()
                    if extract:
                        snippets.append(f"- {data.get('title', query)}: {extract}")
            except Exception as exc:
                logger.debug("[WebResearch] Wikipedia fallback failed: %s", exc)

        if not snippets:
            raise RuntimeError(f"Web research returned no results for '{query}'.")

        raw_findings = "\n".join(snippets)
        summary = raw_findings
        if llm_fn:
            try:
                llm_summary = llm_fn(
                    f"Summarize these web research findings concisely in 3-4 bullet points for Mr. Red:\n{raw_findings}"
                )
                if llm_summary and "not connected" not in llm_summary.lower():
                    summary = llm_summary.strip()
            except Exception:
                pass

        return {"query": query, "sources_count": len(snippets), "summary": summary, "message": summary}

    # ── Planning ───────────────────────────────────────────────────────────

    def build_plan(
        self,
        task_text: str,
        llm_fn: Optional[Callable[[str], str]] = None,
    ) -> List[PlanStep]:
        raw_steps: List[Dict[str, Any]] = []

        # Fast-path heuristic plans for deterministic multi-step requests
        raw_steps = self._heuristic_plan(task_text, llm_fn)

        # LLM-planned multi-step breakdown when heuristic didn't cover it
        if not raw_steps and llm_fn:
            raw_steps = self._plan_with_llm(task_text, llm_fn)

        if not raw_steps:
            raw_steps = [{"tool": "llm_answer", "args": {"prompt": task_text}, "description": f"Answer: {task_text[:60]}"}]

        plan: List[PlanStep] = []
        for idx, s in enumerate(raw_steps[:8], start=1):
            tool = str(s.get("tool", "llm_answer")).strip()
            args = dict(s.get("args") or {})
            desc = str(s.get("description") or f"{tool}({', '.join(f'{k}={str(v)[:30]}' for k, v in args.items())})")
            req_confirm = bool(s.get("requires_confirmation")) or (tool in _CONFIRM_TOOLS)
            req_net = bool(s.get("requires_internet")) or (tool in _INTERNET_TOOLS)
            plan.append(
                PlanStep(
                    index=idx,
                    tool=tool,
                    args=args,
                    description=desc,
                    requires_confirmation=req_confirm,
                    requires_internet=req_net,
                )
            )
        return plan

    def _plan_with_llm(self, task_text: str, llm_fn: Callable[[str], str]) -> List[Dict[str, Any]]:
        prompt = (
            "You are JARVIS Task Planner for Mr. Red. Break the request into a JSON array of executable steps.\n"
            "Available tools:\n"
            '- {"tool": "organize_files", "args": {"directory": "Downloads"}, "description": "Organize folder"}\n'
            '- {"tool": "move_file", "args": {"src": "...", "dst": "..."}, "description": "Move file"}\n'
            '- {"tool": "delete_file", "args": {"path": "..."}, "description": "Delete file"}\n'
            '- {"tool": "create_word_doc", "args": {"path": "Desktop/report.docx", "title": "...", "content": "..."}, "description": "Create Word document"}\n'
            '- {"tool": "create_ppt_deck", "args": {"path": "Desktop/slides.pptx", "title": "...", "slides": [{"title": "...", "bullets": ["..."]}]}, "description": "Create PowerPoint"}\n'
            '- {"tool": "create_excel_sheet", "args": {"path": "Desktop/sheet.xlsx", "sheet_name": "Data", "headers": ["Col1"], "rows": [["Val1"]]}, "description": "Create Excel file"}\n'
            '- {"tool": "create_file", "args": {"path": "Desktop/app.py", "content": "..."}, "description": "Write code/file"}\n'
            '- {"tool": "run_code", "args": {"path": "Desktop/app.py"}, "description": "Run Python/PS1 script"}\n'
            '- {"tool": "web_research", "args": {"query": "..."}, "description": "Research topic online and summarize"}\n'
            '- {"tool": "read_file", "args": {"path": "..."}, "description": "Read file"}\n'
            '- {"tool": "list_files", "args": {"directory": "Desktop"}, "description": "List directory"}\n'
            '- {"tool": "find_files", "args": {"query": "..."}, "description": "Find files"}\n'
            '- {"tool": "run_command", "args": {"command": "..."}, "description": "Run PowerShell command"}\n'
            '- {"tool": "battery_status", "args": {}, "description": "Check battery"}\n'
            '- {"tool": "system_info", "args": {}, "description": "Check CPU & RAM"}\n'
            "Respond with STRICT JSON ARRAY ONLY.\n"
            f"Request: {task_text}"
        )
        try:
            raw = llm_fn(prompt).strip()
            match = re.search(r"\[.*\]", raw, flags=re.DOTALL)
            if not match:
                return []
            parsed = json.loads(match.group(0))
            if isinstance(parsed, list):
                return [s for s in parsed if isinstance(s, dict) and s.get("tool")]
        except Exception as exc:
            logger.debug("[TaskRunner] LLM plan parse skipped: %s", exc)
        return []

    def _heuristic_plan(self, task_text: str, llm_fn: Optional[Callable[[str], str]]) -> List[Dict[str, Any]]:
        lowered = task_text.lower()

        if "organize" in lowered and ("download" in lowered or "folder" in lowered or "files" in lowered):
            dir_match = re.search(r"(?:organize|clean|sort)\s+(?:files\s+in\s+|folder\s+)?([A-Za-z]:\\[^\s]+|desktop|downloads|documents)", task_text, re.IGNORECASE)
            target_dir = dir_match.group(1) if dir_match else "Downloads"
            return [
                {"tool": "list_files", "args": {"directory": target_dir}, "description": f"Inspect files in {target_dir}"},
                {"tool": "organize_files", "args": {"directory": target_dir}, "description": f"Organize files in {target_dir} into category folders"},
            ]

        if any(k in lowered for k in ("word file", "word doc", ".docx", "docx")):
            topic = re.sub(r".*(?:about|on|for)\s+", "", task_text, flags=re.IGNORECASE).strip() or "JARVIS Summary"
            body = llm_fn(f"Write a concise structured report about: {topic}") if llm_fn else f"Overview of {topic}\n\nPrepared by JARVIS for Mr. Red."
            return [
                {"tool": "create_word_doc", "args": {"path": f"Desktop/jarvis_report_{int(time.time())}.docx", "title": topic[:60], "content": body}, "description": f"Create Word document on {topic[:40]}"},
            ]

        if any(k in lowered for k in ("ppt", "powerpoint", "presentation", ".pptx")):
            count_match = re.search(r"\b(\d{1,2})\s*[- ]?\s*slides?\b", lowered)
            total_slides = max(2, min(15, int(count_match.group(1)))) if count_match else 4
            content_count = total_slides - 1  # cover slide + content slides = total_slides

            topic = ""
            m_en = re.search(r"(?:about|on|for)\s+(.+?)(?:\s+\d+\s*slides?|\s+ppt|\s+powerpoint|$)", task_text, re.IGNORECASE)
            m_ta = re.search(r"(?:desktop-la|desktop\s+la|documents-la)?\s*(.+?)\s+pathi\b", task_text, re.IGNORECASE)
            if m_ta:
                topic = re.sub(r"^(?:hey|hi|hyy)?\s*(?:dude|jarvis)[,:\s]*", "", m_ta.group(1), flags=re.IGNORECASE)
                topic = re.sub(r"\bdesktop(?:-la|\s+la)?\b", "", topic, flags=re.IGNORECASE).strip(" ,.-")
            elif m_en:
                topic = m_en.group(1).strip(" ,.-")
            topic = topic or "Artificial Intelligence"

            default_templates = [
                ("What is " + topic, [f"Introduction to {topic}", "Core concepts and how machines simulate human intelligence", "Real-world impact across industries"]),
                ("Core Technologies", ["Machine Learning & Deep Learning", "Natural Language Processing & Vision", "Autonomous Agents & Automation"]),
                ("Real-World Applications", ["Healthcare diagnostics & research", "Software engineering & smart assistants", "Finance, robotics, and education"]),
                ("Future & Ethics", ["Responsible AI, safety, and transparency", "Human + AI collaboration", f"Prepared by JARVIS for Mr. Red"]),
            ]
            slides = []
            for idx_s in range(content_count):
                t_s, b_s = default_templates[idx_s % len(default_templates)]
                if idx_s >= len(default_templates):
                    t_s = f"{topic} — Part {idx_s + 1}"
                slides.append({"title": t_s, "bullets": b_s})

            safe_slug = re.sub(r"[^a-zA-Z0-9]+", "_", topic).strip("_")[:24] or "JARVIS"
            dest_prefix = "Documents" if "documents" in lowered else "Desktop"
            return [
                {
                    "tool": "create_ppt_deck",
                    "args": {
                        "path": f"{dest_prefix}/{safe_slug}_Presentation_{int(time.time())}.pptx",
                        "title": topic[:60],
                        "slides": slides,
                    },
                    "description": f"Create {total_slides}-slide PowerPoint deck on {topic[:40]} in {dest_prefix}",
                },
            ]

        if any(k in lowered for k in ("excel", "spreadsheet", ".xlsx")):
            return [
                {
                    "tool": "create_excel_sheet",
                    "args": {
                        "path": f"Desktop/jarvis_sheet_{int(time.time())}.xlsx",
                        "sheet_name": "Summary",
                        "headers": ["Item", "Status", "Notes"],
                        "rows": [[task_text[:40], "Ready", f"Created {datetime.now():%Y-%m-%d %H:%M}"]],
                    },
                    "description": "Create Excel workbook",
                }
            ]

        if any(k in lowered for k in ("research", "look up", "web search")) and any(k in lowered for k in ("summary", "summarize", "research", "about")):
            query = re.sub(r"^(?:do\s+)?(?:web\s+)?research\s+(?:on|about)?\s*", "", task_text, flags=re.IGNORECASE).strip()
            return [
                {"tool": "web_research", "args": {"query": query or task_text}, "description": f"Web research & summarize: {(query or task_text)[:45]}", "requires_internet": True},
            ]

        if "write" in lowered and "run" in lowered and any(k in lowered for k in ("code", "python", "script")):
            fname = f"Desktop/jarvis_script_{int(time.time())}.py"
            code = "print('JARVIS code execution verified for Mr. Red!')\n"
            if llm_fn:
                gen = llm_fn(f"Write ONLY valid Python code (no markdown fences) for: {task_text}")
                gen_clean = re.sub(r"^```[a-z]*\n?|\n?```$", "", gen.strip()).strip()
                if gen_clean and "not connected" not in gen_clean.lower() and "taking too long" not in gen_clean.lower():
                    code = gen_clean + "\n"
            return [
                {"tool": "create_file", "args": {"path": fname, "content": code}, "description": f"Write Python code to {fname}"},
                {"tool": "run_code", "args": {"path": fname}, "description": f"Run Python script {fname}"},
            ]

        if "battery" in lowered and len(lowered.split()) <= 5:
            return [{"tool": "battery_status", "args": {}, "description": "Check battery status"}]

        return []

    # ── Execution & Verification Engine ────────────────────────────────────

    def start_background_task(
        self,
        task_text: str,
        llm_fn: Optional[Callable[[str], str]] = None,
        initial_plan: Optional[List[PlanStep]] = None,
        auto_confirm: bool = False,
        source: str = "hud",
    ) -> TaskRecord:
        if is_payment_or_banking_request(task_text):
            record = TaskRecord(
                id=uuid.uuid4().hex[:8],
                title=task_text.strip(),
                status="failed",
                source=source,
                error="Blocked: JARVIS never makes payments or accesses banking.",
                result="I cannot make payments or touch banking, Mr. Red.",
                finished_at=datetime.now().isoformat(timespec="seconds"),
            )
            with self._lock:
                self.tasks.append(record)
            self._emit_update(record, record.result)
            return record

        record = TaskRecord(
            id=uuid.uuid4().hex[:8],
            title=task_text.strip(),
            status="queued",
            source=source,
            plan=initial_plan or self.build_plan(task_text, llm_fn=llm_fn),
        )
        rt = _TaskRuntime(record)
        with self._lock:
            self.tasks.append(record)
            self._runtimes[record.id] = rt

        self._emit_update(record, "")
        thread = threading.Thread(
            target=self._run_task_thread,
            args=(rt, llm_fn, auto_confirm),
            daemon=True,
            name=f"JARVIS-Task-{record.id}",
        )
        rt.thread = thread
        thread.start()
        return record

    def execute_work(
        self,
        task_text: str,
        llm_fn: Optional[Callable[[str], str]] = None,
        auto_confirm: bool = True,
        timeout_s: float = 90.0,
    ) -> TaskRecord:
        """Synchronous convenience wrapper (used by tests & direct calls)."""
        record = self.start_background_task(task_text, llm_fn=llm_fn, auto_confirm=auto_confirm)
        rt = self._runtimes.get(record.id)
        if rt and rt.thread:
            rt.thread.join(timeout=timeout_s)
        return record

    def _run_task_thread(
        self,
        rt: _TaskRuntime,
        llm_fn: Optional[Callable[[str], str]],
        auto_confirm: bool,
    ) -> None:
        record = rt.record
        record.status = "running"
        self._emit_update(record, "")

        # Check plugin shortcut if plan was only default llm_answer
        if len(record.plan) == 1 and record.plan[0].tool == "llm_answer":
            plugin_res = self.plugins.match_and_execute(record.title)
            if plugin_res:
                step = record.plan[0]
                step.status = "completed"
                step.attempts = 1
                step.result = plugin_res
                step.verified = True
                record.completed_step_indices.append(step.index)
                record.steps.append(f"[{step.index}] plugin: {plugin_res}")
                record.status = "completed"
                record.result = plugin_res
                record.finished_at = datetime.now().isoformat(timespec="seconds")
                self._emit_update(record, f"Task done, Mr. Red: {plugin_res[:120]}")
                return

        outputs: List[str] = []
        for step in record.plan:
            if rt.cancel_event.is_set():
                return

            # Never repeat steps already verified & completed
            if step.index in record.completed_step_indices:
                continue

            record.current_step = step.index

            # Confirmation gate
            if step.requires_confirmation and not auto_confirm:
                record.status = "waiting_confirmation"
                step.status = "waiting_confirmation"
                record.pending_confirmation = {
                    "step_index": step.index,
                    "tool": step.tool,
                    "description": step.description,
                    "prompt": f"Confirm step {step.index}: {step.description}?",
                }
                rt.confirm_event.clear()
                rt.confirm_approved = None
                self._emit_update(record, f"Confirmation needed for step {step.index}: {step.description}")

                while not rt.confirm_event.wait(timeout=0.5):
                    if rt.cancel_event.is_set():
                        return
                if not rt.confirm_approved or rt.cancel_event.is_set():
                    record.status = "cancelled"
                    step.status = "cancelled"
                    record.pending_confirmation = None
                    record.result = f"Step {step.index} not confirmed; task cancelled, Mr. Red."
                    record.finished_at = datetime.now().isoformat(timespec="seconds")
                    self._emit_update(record, "Task cancelled, Mr. Red.")
                    return

                record.pending_confirmation = None
                record.status = "running"

            # Pause & resume if offline before/during internet-dependent step
            if step.requires_internet and not self._is_online():
                record.status = "paused_offline"
                step.status = "paused_offline"
                self._emit_update(record, f"Task paused at step {step.index} — waiting for internet, Mr. Red.")
                while not self._is_online():
                    if rt.cancel_event.wait(timeout=1.0):
                        return
                record.status = "running"
                self._emit_update(record, f"Internet back — resuming task at step {step.index}, Mr. Red.")

            # Execute step with 1 automatic retry
            step.status = "running"
            self._emit_update(record, "")
            last_err = ""
            succeeded = False

            for attempt in (1, 2):
                if rt.cancel_event.is_set():
                    return
                step.attempts = attempt
                try:
                    raw_out = self._run_step(step, record, rt, llm_fn)
                    verified_msg = self._verify_step(step, raw_out)
                    step.status = "completed"
                    step.verified = True
                    step.result = verified_msg
                    record.completed_step_indices.append(step.index)
                    record.steps.append(f"[{step.index}] {step.tool}: {verified_msg}")
                    outputs.append(verified_msg)
                    succeeded = True
                    break
                except ConnectionError as conn_exc:
                    last_err = str(conn_exc)
                    if not self._is_online():
                        record.status = "paused_offline"
                        step.status = "paused_offline"
                        self._emit_update(record, f"Internet dropped — task paused at step {step.index}, Mr. Red.")
                        while not self._is_online():
                            if rt.cancel_event.wait(timeout=1.0):
                                return
                        record.status = "running"
                        # Re-attempt same step cleanly on reconnect
                        try:
                            raw_out = self._run_step(step, record, rt, llm_fn)
                            verified_msg = self._verify_step(step, raw_out)
                            step.status = "completed"
                            step.verified = True
                            step.result = verified_msg
                            record.completed_step_indices.append(step.index)
                            record.steps.append(f"[{step.index}] {step.tool}: {verified_msg}")
                            outputs.append(verified_msg)
                            succeeded = True
                            break
                        except Exception as resume_exc:
                            last_err = str(resume_exc)
                except Exception as exc:
                    last_err = str(exc)
                    logger.warning("[TaskRunner] Step %d (%s) attempt %d failed: %s", step.index, step.tool, attempt, last_err)
                    if attempt == 1 and not rt.cancel_event.is_set():
                        time.sleep(0.4)

            if not succeeded:
                step.status = "failed"
                step.result = last_err
                record.status = "failed"
                record.error = f"Step {step.index} ({step.tool}) failed after retry: {last_err}"
                record.result = record.error
                record.steps.append(f"[{step.index}] FAILED: {last_err}")
                record.finished_at = datetime.now().isoformat(timespec="seconds")
                self._emit_update(record, f"Task failed at step {step.index}: {last_err}")
                return

            self._emit_update(record, "")

        if rt.cancel_event.is_set():
            return

        record.status = "completed"
        record.result = " | ".join(outputs) if outputs else "Task completed."
        record.finished_at = datetime.now().isoformat(timespec="seconds")
        summary_short = outputs[-1][:140] if outputs else "All steps verified."
        self._emit_update(record, f"Task completed, Mr. Red. {summary_short}")

    def _run_step(
        self,
        step: PlanStep,
        record: TaskRecord,
        rt: _TaskRuntime,
        llm_fn: Optional[Callable[[str], str]],
    ) -> Any:
        tool = step.tool
        args = step.args
        if tool == "create_file":
            return self.create_file(args.get("path", ""), args.get("content", ""))
        if tool == "create_word_doc":
            return self.create_word_doc(args.get("path", ""), args.get("title", "JARVIS Document"), args.get("content", ""))
        if tool == "create_ppt_deck":
            return self.create_ppt_deck(args.get("path", ""), args.get("title", "JARVIS Presentation"), args.get("slides", []))
        if tool == "create_excel_sheet":
            return self.create_excel_sheet(
                args.get("path", ""),
                args.get("sheet_name", "Data"),
                args.get("headers", []),
                args.get("rows", []),
            )
        if tool == "read_file":
            return self.read_file(args.get("path", ""))
        if tool == "list_files":
            return self.list_files(args.get("directory", "Desktop"))
        if tool == "find_files":
            return self.find_files(args.get("query", ""), args.get("directory", "~"))
        if tool == "move_file":
            return self.move_file(args.get("src", ""), args.get("dst", ""), record=record)
        if tool == "delete_file":
            return self.delete_file(args.get("path", ""))
        if tool in {"organize_files", "organize_downloads"}:
            return self.organize_files(args.get("directory", "Downloads"), record=record)
        if tool == "run_code":
            return self.run_code(args.get("path", ""), rt=rt)
        if tool == "run_command":
            return self.run_safe_command(args.get("command", ""), rt=rt)
        if tool == "web_research":
            return self.web_research(args.get("query", record.title), llm_fn=llm_fn)
        if tool == "battery_status":
            return self.battery_status()
        if tool == "network_info":
            return self.network_info()
        if tool == "system_info":
            import psutil
            return f"CPU {psutil.cpu_percent(interval=0.2):.1f}%, RAM {psutil.virtual_memory().percent:.1f}%"
        if tool == "open_app" and self.dm:
            return self.dm.laptop.launch_app(args.get("name", "notepad"))
        if tool == "open_url" and self.dm:
            return self.dm.browser.open(args.get("url", "https://google.com"))
        if tool == "search_web" and self.dm:
            return self.dm.browser.search_google(args.get("query", ""))
        if tool == "youtube_play" and self.dm:
            return self.dm.browser.play_youtube(args.get("query", ""))
        if tool == "create_note" and self.memory:
            from memory import Note
            body = args.get("body", "")
            self.memory.long.add_note(Note(body=body, title=f"Note {datetime.now():%Y-%m-%d %H:%M}"))
            return f"Saved note: {body[:60]}"
        if tool == "llm_answer":
            prompt = args.get("prompt", record.title)
            if llm_fn:
                return llm_fn(prompt)
            return "No language model available right now, Mr. Red."
        raise ValueError(f"Unknown tool: {tool}")

    def _verify_step(self, step: PlanStep, raw_out: Any) -> str:
        """Verify actual result before declaring a step done."""
        tool = step.tool
        if tool == "create_file":
            p = Path(raw_out["path"])
            if not p.exists() or p.stat().st_size == 0:
                raise RuntimeError(f"Verification failed: {p} missing or empty.")
            return raw_out["message"]
        if tool == "create_word_doc":
            from docx import Document
            p = Path(raw_out["path"])
            doc = Document(str(p))
            if not p.exists() or len(doc.paragraphs) == 0:
                raise RuntimeError(f"Verification failed: Word file {p} invalid.")
            return raw_out["message"]
        if tool == "create_ppt_deck":
            from pptx import Presentation
            p = Path(raw_out["path"])
            prs = Presentation(str(p))
            if not p.exists() or len(prs.slides) == 0:
                raise RuntimeError(f"Verification failed: PowerPoint {p} has no slides.")
            return raw_out["message"]
        if tool == "create_excel_sheet":
            from openpyxl import load_workbook
            p = Path(raw_out["path"])
            wb = load_workbook(str(p))
            if not p.exists() or wb.active.max_row == 0:
                raise RuntimeError(f"Verification failed: Excel {p} has no rows.")
            return raw_out["message"]
        if tool == "move_file":
            dst = Path(raw_out["to"])
            if not dst.exists():
                raise RuntimeError(f"Verification failed: destination {dst} missing.")
            return raw_out["message"]
        if tool == "delete_file":
            deleted = Path(raw_out["deleted"])
            if deleted.exists():
                raise RuntimeError(f"Verification failed: {deleted} still exists.")
            return raw_out["message"]
        if tool in {"run_code", "run_command"}:
            if raw_out.get("returncode") != 0:
                raise RuntimeError("Verification failed: non-zero exit code.")
            return raw_out["message"]
        if tool == "web_research":
            if not raw_out.get("summary") or len(raw_out["summary"].strip()) < 15:
                raise RuntimeError("Verification failed: empty research summary.")
            return raw_out["message"]
        if isinstance(raw_out, dict):
            return raw_out.get("message") or json.dumps(raw_out)
        if not str(raw_out).strip():
            raise RuntimeError(f"Verification failed: {tool} produced empty result.")
        return str(raw_out)


__all__ = [
    "AutonomousTaskRunner",
    "PlanStep",
    "PluginBridge",
    "TaskRecord",
    "get_lan_ips",
    "is_payment_or_banking_request",
    "resolve_safe_path",
]
