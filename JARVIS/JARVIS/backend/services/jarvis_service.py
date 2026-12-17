import io
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from sqlalchemy.orm import Session

root_dir = Path(__file__).resolve().parent.parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

from action_executor import ActionExecutor
from brain import BrainOrchestrator
from config import GROQ_API_KEY, OWNER
from connectivity import ConnectivityMonitor
from device_manager import DeviceManager
from intent_parser import IntentParser
from memory import get_memory
from personality import PersonalityEngine
from scheduler import Scheduler
from stt_engine import STTConfig, STTEngine
from task_runner import AutonomousTaskRunner, is_payment_or_banking_request
from backend.database.models import Conversation, User


logger = logging.getLogger("Backend.JarvisService")
logging.basicConfig(level=logging.INFO)


class JarvisService:
    def __init__(self):
        logger.info("[Backend] Starting JARVIS Intelligence Service Core...")
        self.started_at = time.time()
        self._event_lock = threading.Lock()
        self._event_seq = 0
        self.events: List[Dict] = []
        self._ws_broadcast: Optional[Callable[[Dict], None]] = None

        self.memory = get_memory()
        self.dm = DeviceManager()
        self.dm.connect_all()

        self.connectivity = ConnectivityMonitor(interval_s=5.0)
        self.brain = BrainOrchestrator(connectivity_monitor=self.connectivity)
        self.personality = PersonalityEngine(
            mode=self.memory.preference("personality_mode", "companion"),
            owner=OWNER,
        )
        self.parser = IntentParser()
        self.scheduler = Scheduler(
            speak_fn=lambda text: logger.info("[Scheduler] %s", text),
            poll_interval=20.0,
        )
        self.scheduler.start()

        def llm_fn(text: str) -> str:
            from intent_parser import IntentResult

            dummy = IntentResult(intent="llm_chat", raw=text, confidence=0.5)
            decision = self.brain.decide(dummy, text, memory=self.memory)
            return decision.response or "I have no response right now."

        self.task_runner = AutonomousTaskRunner(
            device_manager=self.dm,
            memory=self.memory,
            connectivity_monitor=self.connectivity,
            on_task_update=self._on_task_update,
        )
        self.executor = ActionExecutor(
            device_manager=self.dm,
            memory=self.memory,
            llm_fn=llm_fn,
            scheduler=self.scheduler,
            personality=self.personality,
            task_runner=self.task_runner,
        )
        self.scheduler.set_executor(self.executor)
        try:
            self.scheduler.load_routines_from_db(self.memory)
        except Exception as exc:
            logger.warning("[Backend] Failed to load saved routines: %s", exc)

        try:
            self.stt = STTEngine(cfg=STTConfig(use_local=True))
            logger.info("[Backend] STT engine initialised (%s).", ", ".join(self.stt.available_backends))
        except Exception as exc:
            self.stt = None
            logger.warning("[Backend] STT unavailable; checking Groq Whisper fallback: %s", exc)

        # Wire Auto-Connect seamless switching & announcements
        self.connectivity.register_callback(self._on_connectivity_change)
        self.connectivity.start()

        logger.info("[Backend] JARVIS pipeline connected.")

    def set_ws_broadcast(self, fn: Optional[Callable[[Dict], None]]) -> None:
        self._ws_broadcast = fn

    def _push_event(self, event_type: str, payload: Dict) -> Dict:
        with self._event_lock:
            self._event_seq += 1
            evt = {
                "id": self._event_seq,
                "type": event_type,
                "timestamp": time.time(),
                **payload,
            }
            self.events.append(evt)
            if len(self.events) > 100:
                self.events = self.events[-100:]

        if self._ws_broadcast:
            try:
                self._ws_broadcast(evt)
            except Exception:
                pass
        return evt

    def get_events(self, after_id: int = 0) -> List[Dict]:
        with self._event_lock:
            return [e for e in self.events if e["id"] > after_id]

    def _on_connectivity_change(self, online: bool, announcement: str) -> None:
        llm_name = self.brain.switch_connectivity(online)
        self._push_event(
            "connectivity",
            {
                "online": online,
                "state": "ONLINE" if online else "OFFLINE",
                "llm_backend": llm_name,
                "announcement": announcement,
            },
        )

    def _on_task_update(self, record, announcement: str = "") -> None:
        payload = {"task": record.to_dict()}
        if announcement:
            payload["announcement"] = announcement
        self._push_event("task_update", payload)

    def _ensure_user_exists(self, user_id: str, db: Session):
        try:
            user = db.query(User).filter(User.user_id == user_id).first()
            if not user:
                new_user = User(user_id=user_id)
                db.add(new_user)
                db.commit()
                db.refresh(new_user)
        except Exception as exc:
            db.rollback()
            logger.error("[DB ERROR] User registration error: %s", exc)
            raise

    def process_input(self, text: str, user_id: str, db: Session) -> dict:
        if not text.strip():
            return {"status": "error", "error": "Empty input string."}

        self._ensure_user_exists(user_id, db)
        lowered = text.strip().lower()

        # 1. Hard block payments & banking
        if is_payment_or_banking_request(text):
            msg = "I cannot make payments or touch banking, Mr. Red."
            self._log_conversation(db, user_id, text, msg, "payment_blocked", 1.0)
            return {"status": "success", "response": msg, "intent": "payment_blocked", "confidence": 1.0}

        # 2. "Jarvis stop" cancels any running/waiting/paused background task immediately
        if lowered in {"jarvis stop", "stop task", "cancel task", "stop"} or lowered.startswith("jarvis stop"):
            if self.task_runner.has_active_task():
                count = self.task_runner.cancel_active_tasks()
                msg = f"Cancelled {count} active task(s), Mr. Red."
                self._log_conversation(db, user_id, text, msg, "task_cancelled", 1.0)
                return {"status": "success", "response": msg, "intent": "task_cancelled", "confidence": 1.0}

        # 3. Resolve pending task confirmation via chat/voice
        waiting_task = self.task_runner.get_waiting_confirmation_task()
        if waiting_task is not None:
            if lowered in {"yes", "confirm", "approve", "proceed", "ok", "okay", "do it", "yes confirm"}:
                self.task_runner.confirm_task(waiting_task.id, True)
                msg = f"Confirmed step for '{waiting_task.title}', Mr. Red."
                self._log_conversation(db, user_id, text, msg, "task_confirmed", 1.0)
                return {"status": "success", "response": msg, "intent": "task_confirmed", "confidence": 1.0}
            if lowered in {"no", "cancel", "deny", "reject", "abort"}:
                self.task_runner.confirm_task(waiting_task.id, False)
                msg = f"Cancelled '{waiting_task.title}', Mr. Red."
                self._log_conversation(db, user_id, text, msg, "task_cancelled", 1.0)
                return {"status": "success", "response": msg, "intent": "task_cancelled", "confidence": 1.0}

        # 4. Undo last file organization via chat/voice
        if lowered in {"undo", "undo organize", "undo organization", "undo last task", "undo files"}:
            for t in reversed(self.task_runner.tasks):
                if t.undo_available and not t.undone:
                    res = self.task_runner.undo_task(t.id)
                    msg = res.get("task", {}).get("result") or f"Restored {res.get('restored', 0)} files, Mr. Red."
                    self._log_conversation(db, user_id, text, msg, "undo_task", 1.0)
                    return {"status": "success", "response": msg, "intent": "undo_task", "confidence": 1.0}

        intents = self.parser.parse_multi(text)

        # 5. Route big/multi-step requests directly to background task runner ("On it, Mr. Red" < 2s)
        if any(i.intent == "autonomous_task" for i in intents):
            res = self.assign_task(text, user_id, db, background=True)
            return {
                "status": "success",
                "response": res["reply"],
                "intent": "autonomous_task",
                "confidence": 0.95,
                "task": res.get("task"),
            }

        final_responses = []
        last_intent = "llm_chat"
        min_conf = 1.0
        should_stop = False

        self.memory.add_turn("user", text)

        for intent in intents:
            last_intent = intent.intent
            min_conf = min(min_conf, intent.confidence)

            decision = self.brain.decide(intent, text, memory=self.memory)
            response = ""

            if decision.type == "stop":
                response = "Standing by, Mr. Red."
                should_stop = True
            elif decision.type == "conversation":
                response = decision.response or "Understood."
            elif decision.type == "action":
                try:
                    result = self.executor.execute(decision.intent)
                    response = result if result != "__STOP__" else "Stopping execution."
                    if result == "__STOP__":
                        should_stop = True
                    elif intent.intent != "autonomous_task":
                        src = "mobile" if "android" in user_id.lower() or "mobile" in user_id.lower() else "hud"
                        self.task_runner.log_action(
                            title=text,
                            result=response,
                            source=src,
                            intent_name=intent.intent,
                            status="completed",
                        )
                except Exception as exc:
                    logger.error("[Backend] Executor failed: %s", exc)
                    response = f"Error executing {intent.intent}: {exc}"
                    self.task_runner.log_action(
                        title=text,
                        result=response,
                        source="hud",
                        intent_name=intent.intent,
                        status="failed",
                    )
            elif decision.type == "clarification":
                response = decision.response or "Could you be more specific?"

            if self.personality:
                response = self.personality.wrap(response)

            self.memory.add_turn("assistant", response)
            self.memory.log(intent.intent, text, response, success=True)
            final_responses.append(response)

            if should_stop or decision.type == "clarification":
                break

        final_text = " ".join(final_responses).strip()
        self._log_conversation(db, user_id, text, final_text, last_intent, min_conf)

        return {
            "status": "success",
            "response": final_text,
            "intent": last_intent,
            "confidence": min_conf,
        }

    def _log_conversation(
        self, db: Session, user_id: str, text: str, response: str, intent: str, confidence: float
    ) -> None:
        try:
            conv = Conversation(
                user_id=user_id,
                message=text,
                response=response,
                intent=intent,
                confidence=confidence,
            )
            db.add(conv)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.error("[DB ERROR] Conversation insertion failed: %s", exc)

    def assign_task(
        self,
        task_text: str,
        user_id: str,
        db: Session,
        background: bool = True,
        auto_confirm: bool = False,
    ) -> dict:
        if not task_text.strip():
            return {"status": "error", "error": "Empty task description."}

        self._ensure_user_exists(user_id, db)

        def llm_fn(prompt: str) -> str:
            from intent_parser import IntentResult

            dummy = IntentResult(intent="llm_chat", raw=prompt, confidence=0.5)
            decision = self.brain.decide(dummy, prompt, memory=self.memory)
            return decision.response or ""

        if background:
            # Fast heuristic plan first so response returns well under 2 seconds
            plan = self.task_runner.build_plan(task_text, llm_fn=None)
            src = "mobile" if "android" in user_id.lower() or "mobile" in user_id.lower() else "hud"
            record = self.task_runner.start_background_task(
                task_text,
                llm_fn=llm_fn,
                initial_plan=plan,
                auto_confirm=auto_confirm,
                source=src,
            )
            reply = record.result if record.status == "failed" else "On it, Mr. Red"
            self._log_conversation(db, user_id, f"[TASK] {task_text}", reply, "autonomous_task", 1.0)
            return {"status": "success", "reply": reply, "task": record.to_dict()}

        record = self.task_runner.execute_work(task_text, llm_fn=llm_fn, auto_confirm=auto_confirm)
        self._log_conversation(db, user_id, f"[TASK] {task_text}", record.result, "autonomous_task", 1.0)
        return {"status": "success", "reply": record.result, "task": record.to_dict()}

    def list_tasks(self) -> list:
        return self.task_runner.list_tasks()

    def list_plugins(self) -> list:
        return self.task_runner.plugins.list_plugins()

    def _transcribe_with_groq(self, audio_bytes: bytes) -> str:
        api_key = os.getenv("GROQ_API_KEY") or GROQ_API_KEY
        if not api_key or api_key.startswith("your_") or not self.connectivity.online:
            return ""
        try:
            from groq import Groq

            client = Groq(api_key=api_key)
            audio_file = io.BytesIO(audio_bytes)
            audio_file.name = "voice.webm"
            transcript = client.audio.transcriptions.create(
                file=("voice.webm", audio_file.read()),
                model="whisper-large-v3-turbo",
            )
            return (getattr(transcript, "text", "") or "").strip()
        except Exception as exc:
            logger.warning("[Backend] Groq Whisper fallback failed: %s", exc)
            return ""

    def process_voice(self, audio_bytes: bytes, user_id: str, db: Session) -> dict:
        if not audio_bytes:
            return {"status": "error", "error": "Empty audio upload."}

        text = ""
        if self.stt is not None:
            try:
                stt_result = self.stt.transcribe(audio_bytes)
                text = (stt_result.text or "").strip()
            except Exception as exc:
                logger.warning("[Backend] Local STT failed: %s", exc)

        if not text:
            text = self._transcribe_with_groq(audio_bytes)

        if not text:
            return {"status": "error", "error": "Audio indiscernible or empty."}

        try:
            logger.info("[Backend] Voice extracted: %r", text)
            result = self.process_input(text, user_id, db)
            result["text_transcribed"] = text
            return result
        except Exception as exc:
            logger.error("[Backend] Audio pipeline crash: %s", exc)
            return {"status": "error", "error": str(exc)}

    def get_runtime_status(self) -> dict:
        from task_runner import get_lan_ips
        import autostart

        cpu_percent = None
        mem_used_gb = None
        mem_total_gb = None
        mem_percent = None
        battery_percent = None
        battery_plugged = None
        try:
            import psutil

            cpu_percent = round(psutil.cpu_percent(interval=None), 1)
            vm = psutil.virtual_memory()
            mem_used_gb = round((vm.total - vm.available) / (1024 ** 3), 1)
            mem_total_gb = round(vm.total / (1024 ** 3), 1)
            mem_percent = round(vm.percent, 1)
            bat = psutil.sensors_battery()
            if bat is not None:
                battery_percent = round(bat.percent, 0)
                battery_plugged = bool(bat.power_plugged)
        except Exception:
            pass

        offline_only = os.getenv("JARVIS_OFFLINE", "").strip().lower() in {"1", "true", "yes", "on"}
        groq_key = (os.getenv("GROQ_API_KEY") or GROQ_API_KEY or "").strip()
        groq_configured = (not offline_only) and self.connectivity.online and bool(groq_key) and not groq_key.startswith("your_")

        return {
            "cpu_percent": cpu_percent,
            "memory_used_gb": mem_used_gb,
            "memory_total_gb": mem_total_gb,
            "memory_percent": mem_percent,
            "battery_percent": battery_percent,
            "battery_plugged": battery_plugged,
            "uptime_seconds": int(time.time() - self.started_at),
            "online": self.connectivity.online,
            "connection_state": "ONLINE" if self.connectivity.online else "OFFLINE",
            "llm_backend": self.brain.active_llm_name(),
            "offline_mode": offline_only or (not self.connectivity.online),
            "owner": OWNER,
            "stt_available": self.stt is not None or groq_configured,
            "stt_backends": self.stt.available_backends if self.stt else [],
            "personality_mode": self.personality.mode if self.personality else "companion",
            "lan_ips": get_lan_ips(),
            "autostart_enabled": autostart.is_installed(),
            "connectivity": self.connectivity.status(),
            "latest_events": self.get_events(max(0, self._event_seq - 10)),
        }

    def get_greeting(self) -> str:
        import datetime

        hour = datetime.datetime.now().hour
        return self.personality.greet(hour) if self.personality else "Hello."


jarvis_core = JarvisService()
