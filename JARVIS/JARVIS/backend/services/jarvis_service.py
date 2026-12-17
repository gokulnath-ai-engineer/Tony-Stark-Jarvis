import io
import logging
import os
import sys
import time
from pathlib import Path

from sqlalchemy.orm import Session

root_dir = Path(__file__).resolve().parent.parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

from action_executor import ActionExecutor
from brain import BrainOrchestrator
from config import GROQ_API_KEY, OWNER
from device_manager import DeviceManager
from intent_parser import IntentParser
from memory import get_memory
from personality import PersonalityEngine
from scheduler import Scheduler
from stt_engine import STTConfig, STTEngine
from backend.database.models import Conversation, User


logger = logging.getLogger("Backend.JarvisService")
logging.basicConfig(level=logging.INFO)


class JarvisService:
    def __init__(self):
        logger.info("[Backend] Starting JARVIS Intelligence Service Core...")
        self.started_at = time.time()
        self.memory = get_memory()
        self.dm = DeviceManager()
        self.dm.connect_all()
        self.brain = BrainOrchestrator()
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

        self.executor = ActionExecutor(
            device_manager=self.dm,
            memory=self.memory,
            llm_fn=llm_fn,
            scheduler=self.scheduler,
            personality=self.personality,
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

        logger.info("[Backend] JARVIS pipeline connected.")

    def _ensure_user_exists(self, user_id: str, db: Session):
        try:
            user = db.query(User).filter(User.user_id == user_id).first()
            if not user:
                logger.info("[DB] Creating new user: %s", user_id)
                new_user = User(user_id=user_id)
                db.add(new_user)
                db.commit()
                db.refresh(new_user)
            else:
                logger.info("[DB] User already exists: %s", user_id)
        except Exception as exc:
            db.rollback()
            logger.error("[DB ERROR] User registration error: %s", exc)
            raise

    def process_input(self, text: str, user_id: str, db: Session) -> dict:
        if not text.strip():
            return {"status": "error", "error": "Empty input string."}

        self._ensure_user_exists(user_id, db)

        intents = self.parser.parse_multi(text)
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
                response = "Shutting down the backend service..."
                should_stop = True
            elif decision.type == "conversation":
                response = decision.response or "Understood."
            elif decision.type == "action":
                try:
                    result = self.executor.execute(decision.intent)
                    response = result if result != "__STOP__" else "Stopping execution."
                    if result == "__STOP__":
                        should_stop = True
                except Exception as exc:
                    logger.error("[Backend] Executor failed: %s", exc)
                    response = f"Error executing {intent.intent}: {exc}"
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

        logger.info("[DB] Attempting to insert conversation for user %s", user_id)
        try:
            conv = Conversation(
                user_id=user_id,
                message=text,
                response=final_text,
                intent=last_intent,
                confidence=min_conf,
            )
            db.add(conv)
            db.commit()
            db.refresh(conv)
            logger.info("[DB] Conversation inserted successfully (ID: %s)", conv.id)
        except Exception as exc:
            db.rollback()
            logger.error("[DB ERROR] Conversation insertion failed: %s", exc)
            raise

        return {
            "status": "success",
            "response": final_text,
            "intent": last_intent,
            "confidence": min_conf,
        }

    def assign_task(self, task_text: str, user_id: str, db: Session) -> dict:
        if not task_text.strip():
            return {"status": "error", "error": "Empty task description."}

        self._ensure_user_exists(user_id, db)

        def llm_fn(prompt: str) -> str:
            from intent_parser import IntentResult

            dummy = IntentResult(intent="llm_chat", raw=prompt, confidence=0.5)
            decision = self.brain.decide(dummy, prompt, memory=self.memory)
            return decision.response or ""

        record = self.executor.task_runner.execute_work(task_text, llm_fn=llm_fn)
        try:
            conv = Conversation(
                user_id=user_id,
                message=f"[TASK] {task_text}",
                response=record.result,
                intent="autonomous_task",
                confidence=1.0 if record.status == "completed" else 0.5,
            )
            db.add(conv)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.warning("[DB] Failed to log task conversation: %s", exc)

        return {"status": "success", "task": record.to_dict()}

    def list_tasks(self) -> list:
        return self.executor.task_runner.list_tasks()

    def list_plugins(self) -> list:
        return self.executor.task_runner.plugins.list_plugins()

    def _transcribe_with_groq(self, audio_bytes: bytes) -> str:
        api_key = os.getenv("GROQ_API_KEY") or GROQ_API_KEY
        if not api_key or api_key.startswith("your_"):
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
            if self.stt is None and not (os.getenv("GROQ_API_KEY") or GROQ_API_KEY):
                return {
                    "status": "error",
                    "error": "Speech-to-text is unavailable (install faster-whisper or set GROQ_API_KEY).",
                }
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
        groq_configured = (not offline_only) and bool(groq_key) and not groq_key.startswith("your_")

        llm_backend = "offline"
        try:
            if groq_configured:
                llm_backend = "groq"
            elif self.brain._ollama_available():
                llm_backend = "ollama"
        except Exception:
            pass

        stt_available = self.stt is not None or groq_configured

        return {
            "cpu_percent": cpu_percent,
            "memory_used_gb": mem_used_gb,
            "memory_total_gb": mem_total_gb,
            "memory_percent": mem_percent,
            "battery_percent": battery_percent,
            "battery_plugged": battery_plugged,
            "uptime_seconds": int(time.time() - self.started_at),
            "llm_backend": llm_backend,
            "offline_mode": offline_only,
            "owner": OWNER,
            "stt_available": stt_available,
            "stt_backends": self.stt.available_backends if self.stt else [],
            "personality_mode": self.personality.mode if self.personality else "companion",
            "lan_ips": get_lan_ips(),
            "autostart_enabled": autostart.is_installed(),
        }

    def get_greeting(self) -> str:
        import datetime

        hour = datetime.datetime.now().hour
        return self.personality.greet(hour) if self.personality else "Hello."


jarvis_core = JarvisService()
