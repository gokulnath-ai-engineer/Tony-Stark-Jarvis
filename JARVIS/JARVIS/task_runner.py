"""
JARVIS Autonomous Task & Plugin Runner
======================================
Executes real user-assigned work:
  - Plugin commands (SmartHome, Crypto, Fitness, StudyMode)
  - OS & Hardware tools (battery, Wi-Fi/LAN IP, brightness, media, apps)
  - File & Workspace tasks (create/read/search/list files, organize Downloads)
  - Multi-step LLM-planned autonomous task execution with safety guardrails
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("JARVIS.TaskRunner")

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

_DOWNLOAD_CATEGORIES: Dict[str, tuple[str, ...]] = {
    "Images": (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico"),
    "Documents": (".pdf", ".doc", ".docx", ".txt", ".md", ".ppt", ".pptx", ".xls", ".xlsx", ".csv"),
    "Archives": (".zip", ".rar", ".7z", ".tar", ".gz"),
    "Installers": (".exe", ".msi", ".msix", ".apk"),
    "Media": (".mp3", ".wav", ".mp4", ".mkv", ".avi", ".mov", ".flac"),
    "Code": (".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".json", ".sql", ".java", ".kt"),
}


@dataclass
class TaskRecord:
    id: str
    title: str
    status: str  # queued | running | completed | failed
    steps: List[str] = field(default_factory=list)
    result: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    finished_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def get_lan_ips() -> List[str]:
    """Return local non-loopback IPv4 addresses for LAN mobile connections."""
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
        out = []
        for plugin_id, plugin in self._loader.plugins.items():
            meta = plugin.metadata
            out.append(
                {
                    "id": plugin_id,
                    "name": meta.name,
                    "description": meta.description,
                    "triggers": meta.trigger_words,
                }
            )
        return out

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
    """Resolve user-friendly path specs like 'Desktop/report.md' safely under home."""
    home = Path.home()
    cleaned = (path_spec or "").strip().strip('"').strip("'")
    if not cleaned:
        return home / "Desktop" / f"jarvis_output_{int(time.time())}.txt"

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

    if lowered in {"desktop", "documents", "downloads", "pictures"}:
        return (home / cleaned.capitalize()).resolve()

    candidate = Path(cleaned).expanduser()
    if not candidate.is_absolute():
        return (home / "Desktop" / candidate).resolve()
    return candidate.resolve()


class AutonomousTaskRunner:
    """Executes complex multi-step tasks and maintains a live task log."""

    def __init__(self, device_manager=None, memory=None) -> None:
        self.dm = device_manager
        self.memory = memory
        self.plugins = PluginBridge()
        self.tasks: List[TaskRecord] = []

    def list_tasks(self, limit: int = 20) -> List[Dict[str, Any]]:
        return [t.to_dict() for t in self.tasks[-limit:]][::-1]

    # ── Direct system/productivity primitives ──────────────────────────────

    def battery_status(self) -> str:
        try:
            import psutil

            bat = psutil.sensors_battery()
            if bat is None:
                return "No battery detected (desktop or AC-only power), Sir."
            state = "charging" if bat.power_plugged else "on battery"
            mins = ""
            if not bat.power_plugged and bat.secsleft not in (-1, -2):
                hrs = bat.secsleft // 3600
                rem_m = (bat.secsleft % 3600) // 60
                mins = f", about {hrs}h {rem_m}m remaining"
            return f"Battery is at {bat.percent:.0f}% ({state}{mins}), Sir."
        except Exception as exc:
            return f"Could not check battery status: {exc}"

    def network_info(self) -> str:
        ips = get_lan_ips()
        if not ips:
            return "No active LAN network interface detected, Sir."
        primary = ips[0]
        return (
            f"PC LAN IP: {primary}. "
            f"Open http://{primary}:8000 on your mobile phone (same Wi-Fi) to access JARVIS Mobile HUD."
        )

    def set_brightness(self, level: int) -> str:
        level = max(10, min(100, int(level)))
        if os.name != "nt":
            return "Brightness control is only supported on Windows."
        try:
            cmd = (
                f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods)"
                f".WmiSetBrightness(1,{level})"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", cmd],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if proc.returncode == 0:
                return f"Screen brightness set to {level}%, Sir."
            return f"Brightness adjustment not supported on this display ({proc.stderr.strip()})."
        except Exception as exc:
            return f"Brightness control failed: {exc}"

    def media_control(self, action: str) -> str:
        key_map = {
            "play_pause": ("playpause", "Toggled media playback, Sir."),
            "next": ("nexttrack", "Skipped to next track, Sir."),
            "prev": ("prevtrack", "Returned to previous track, Sir."),
        }
        key, msg = key_map.get(action, ("playpause", "Media command sent."))
        try:
            import pyautogui

            pyautogui.press(key)
            return msg
        except Exception as exc:
            return f"Media control failed: {exc}"

    def create_file(self, path_spec: str, content: str) -> str:
        target = resolve_safe_path(path_spec)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"Created file at {target}"

    def read_file(self, path_spec: str) -> str:
        target = resolve_safe_path(path_spec)
        if not target.exists() or not target.is_file():
            return f"File not found: {target}"
        text = target.read_text(encoding="utf-8", errors="replace")
        if len(text) > 1200:
            return text[:1200] + "\n...[truncated]"
        return text

    def list_files(self, dir_spec: str = "Desktop") -> str:
        target = resolve_safe_path(dir_spec)
        if not target.exists() or not target.is_dir():
            return f"Directory not found: {target}"
        items = sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir())[:25]
        if not items:
            return f"{target} is empty."
        return f"Files in {target}: " + ", ".join(items)

    def find_files(self, query: str, dir_spec: str = "~") -> str:
        base = Path(dir_spec).expanduser() if dir_spec == "~" else resolve_safe_path(dir_spec)
        if not base.exists():
            return f"Directory not found: {base}"
        matches = []
        try:
            for p in base.rglob(f"*{query}*"):
                if any(part.startswith(".") or part == "node_modules" for part in p.parts):
                    continue
                matches.append(str(p))
                if len(matches) >= 8:
                    break
        except Exception:
            pass
        if not matches:
            return f"No files matching '{query}' found under {base}."
        return "Found files: " + " | ".join(matches)

    def organize_downloads(self) -> str:
        downloads = Path.home() / "Downloads"
        if not downloads.exists():
            return "Downloads folder not found, Sir."
        moved: Dict[str, int] = {}
        for item in downloads.iterdir():
            if not item.is_file() or item.name.startswith("."):
                continue
            ext = item.suffix.lower()
            dest_cat = "Other"
            for cat, exts in _DOWNLOAD_CATEGORIES.items():
                if ext in exts:
                    dest_cat = cat
                    break
            dest_dir = downloads / dest_cat
            dest_dir.mkdir(exist_ok=True)
            dest_path = dest_dir / item.name
            if dest_path.exists():
                dest_path = dest_dir / f"{item.stem}_{int(time.time())}{item.suffix}"
            shutil.move(str(item), str(dest_path))
            moved[dest_cat] = moved.get(dest_cat, 0) + 1

        if not moved:
            return "Your Downloads folder is already clean, Sir."
        summary = ", ".join(f"{count} {cat}" for cat, count in moved.items())
        return f"Organized Downloads folder: {summary}."

    def run_safe_command(self, command: str) -> str:
        lowered = command.lower()
        for pat in _UNSAFE_CMD_PATTERNS:
            if re.search(pat, lowered):
                return f"Blocked potentially destructive command for safety: {command}"
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", command],
                capture_output=True,
                text=True,
                timeout=15,
            )
            out = (proc.stdout or "").strip()
            err = (proc.stderr or "").strip()
            if proc.returncode != 0:
                return f"Command exited ({proc.returncode}): {err or out or 'error'}"
            return (out[:800] if out else "Command executed successfully.")
        except subprocess.TimeoutExpired:
            return "Command timed out after 15 seconds."
        except Exception as exc:
            return f"Command execution failed: {exc}"

    # ── Multi-step autonomous planner ──────────────────────────────────────

    def execute_work(
        self,
        task_text: str,
        llm_fn: Optional[Callable[[str], str]] = None,
    ) -> TaskRecord:
        record = TaskRecord(
            id=uuid.uuid4().hex[:8],
            title=task_text.strip(),
            status="running",
        )
        self.tasks.append(record)

        # 1. Check plugin match first
        plugin_res = self.plugins.match_and_execute(task_text)
        if plugin_res:
            record.steps.append(f"Plugin executed: {task_text}")
            record.status = "completed"
            record.result = plugin_res
            record.finished_at = datetime.now().isoformat(timespec="seconds")
            return record

        # 2. Ask LLM to produce a structured JSON action plan
        steps_plan = self._plan_with_llm(task_text, llm_fn) if llm_fn else []
        if not steps_plan:
            steps_plan = self._heuristic_plan(task_text, llm_fn)

        if not steps_plan:
            # Pure conversation/answer fallback
            answer = llm_fn(task_text) if llm_fn else "Task noted, Sir."
            record.steps.append("Generated direct response")
            record.status = "completed"
            record.result = answer
            record.finished_at = datetime.now().isoformat(timespec="seconds")
            return record

        outputs: List[str] = []
        try:
            for idx, step in enumerate(steps_plan[:5], start=1):
                tool = str(step.get("tool", "")).strip()
                args = step.get("args") or {}
                out = self._run_tool(tool, args)
                record.steps.append(f"[{idx}] {tool}: {out}")
                outputs.append(out)
            record.status = "completed"
            record.result = " | ".join(outputs)
        except Exception as exc:
            logger.error("[TaskRunner] Work failed: %s", exc, exc_info=True)
            record.status = "failed"
            record.result = f"Task interrupted: {exc}"
        finally:
            record.finished_at = datetime.now().isoformat(timespec="seconds")
        return record

    def _plan_with_llm(
        self, task_text: str, llm_fn: Callable[[str], str]
    ) -> List[Dict[str, Any]]:
        prompt = (
            "You are JARVIS Task Planner. Convert the user's assigned work into a JSON array of executable steps.\n"
            "Available tools:\n"
            '- {"tool": "create_file", "args": {"path": "Desktop/filename.ext", "content": "full file content"}}\n'
            '- {"tool": "read_file", "args": {"path": "Desktop/filename.ext"}}\n'
            '- {"tool": "list_files", "args": {"directory": "Desktop"}}\n'
            '- {"tool": "find_files", "args": {"query": "keyword"}}\n'
            '- {"tool": "organize_downloads", "args": {}}\n'
            '- {"tool": "open_app", "args": {"name": "notepad"}}\n'
            '- {"tool": "open_url", "args": {"url": "https://..."}}\n'
            '- {"tool": "search_web", "args": {"query": "..."}}\n'
            '- {"tool": "youtube_play", "args": {"query": "..."}}\n'
            '- {"tool": "create_note", "args": {"body": "..."}}\n'
            '- {"tool": "battery_status", "args": {}}\n'
            '- {"tool": "network_info", "args": {}}\n'
            '- {"tool": "system_info", "args": {}}\n'
            '- {"tool": "run_command", "args": {"command": "safe powershell command"}}\n\n'
            "If the request is just normal chat/Q&A with no OS/file/app work needed, return [] .\n"
            "Respond with STRICT JSON ARRAY ONLY (no markdown, no explanation).\n"
            f"User request: {task_text}"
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

    def _heuristic_plan(
        self, task_text: str, llm_fn: Optional[Callable[[str], str]]
    ) -> List[Dict[str, Any]]:
        lowered = task_text.lower()
        if "organize" in lowered and "download" in lowered:
            return [{"tool": "organize_downloads", "args": {}}]
        if "battery" in lowered:
            return [{"tool": "battery_status", "args": {}}]
        if any(k in lowered for k in ("ip address", "lan ip", "mobile url", "wifi ip")):
            return [{"tool": "network_info", "args": {}}]
        if any(k in lowered for k in ("create file", "write file", "save file", "report", "essay", "script")):
            ext = ".py" if "python" in lowered or "script" in lowered else ".md"
            filename = f"jarvis_work_{int(time.time())}{ext}"
            content = llm_fn(f"Write clean content for: {task_text}") if llm_fn else task_text
            return [{"tool": "create_file", "args": {"path": f"Desktop/{filename}", "content": content}}]
        return []

    def _run_tool(self, tool: str, args: Dict[str, Any]) -> str:
        if tool == "create_file":
            return self.create_file(args.get("path", ""), args.get("content", ""))
        if tool == "read_file":
            return self.read_file(args.get("path", ""))
        if tool == "list_files":
            return self.list_files(args.get("directory", "Desktop"))
        if tool == "find_files":
            return self.find_files(args.get("query", ""))
        if tool == "organize_downloads":
            return self.organize_downloads()
        if tool == "battery_status":
            return self.battery_status()
        if tool == "network_info":
            return self.network_info()
        if tool == "system_info":
            import psutil

            return (
                f"CPU {psutil.cpu_percent(interval=0.2):.1f}%, "
                f"RAM {psutil.virtual_memory().percent:.1f}%"
            )
        if tool == "run_command":
            return self.run_safe_command(args.get("command", ""))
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
        return f"Unknown tool '{tool}'"


__all__ = ["AutonomousTaskRunner", "PluginBridge", "TaskRecord", "get_lan_ips", "resolve_safe_path"]
