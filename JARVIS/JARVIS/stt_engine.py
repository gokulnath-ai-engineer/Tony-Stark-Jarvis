import io
import logging
import os
import re
import subprocess
import tempfile
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger("JARVIS.STT")

# ─── Phrases Whisper/STT produces on silence / noise (misfire list) ───────────
_NOISE_PHRASES = {
    "thank you", "thanks for watching", "you", ".", " ", "",
    "bye", "bye bye", "okay", "ok", "hmm", "um", "uh",
    "subtitles by", "amara.org", "♪", "music", "[music]",
    "www.", ".com", "subscribe", "please subscribe",
    "thank you.", "okay.", "ok.", "thanks", "thanks.",
}

_MIN_LEN = 2
_SINGLE_GARBAGE = {"the", "a", "an", "i", "oh", "ah", "uh", "um"}
_WEAK_PATTERNS = (
    re.compile(r"^(okay|ok|thank you|thanks)[\W_]*$", re.IGNORECASE),
    re.compile(r"^[a-z]{1,2}(?:\s+[a-z]{1,2}){0,1}$", re.IGNORECASE),
)


@dataclass
class STTConfig:
    model: str = "tiny.en"
    language: str = "en"
    confidence_threshold: float = 0.45
    max_retries: int = 2
    retry_delay_s: float = 0.8
    use_local: bool = True


@dataclass
class STTResult:
    text: str
    confidence: float
    low_confidence: bool
    latency_ms: int
    engine: str = "none"


class FasterWhisperSTT:
    """Local STT via faster-whisper (no internet required)."""

    def __init__(self, model_size: str = "tiny.en"):
        from faster_whisper import WhisperModel
        import torch

        device = "cuda" if torch.cuda.is_available() else "cpu"
        compute_type = "float16" if device == "cuda" else "int8"
        self._model = WhisperModel(model_size, device=device, compute_type=compute_type)

    def transcribe(self, wav_bytes: bytes) -> str:
        file_like = io.BytesIO(wav_bytes)
        segments, _ = self._model.transcribe(
            file_like,
            beam_size=3,
            vad_filter=True,
            hallucination_silence_threshold=1.2,
            language="en",
        )
        return " ".join(s.text for s in segments).strip()


class GroqWhisperSTT:
    """Cloud STT via Groq Whisper API."""

    def __init__(self, api_key: str):
        from groq import Groq

        self._client = Groq(api_key=api_key)

    def transcribe(self, audio_bytes: bytes, filename: str = "audio.wav") -> str:
        transcript = self._client.audio.transcriptions.create(
            file=(filename, audio_bytes),
            model="whisper-large-v3-turbo",
        )
        return (getattr(transcript, "text", "") or "").strip()


class SpeechRecognitionSTT:
    """WAV-backed STT using SpeechRecognition (Google Web Speech, no PyAudio needed)."""

    def __init__(self, language: str = "en-US"):
        import speech_recognition as sr

        self._sr = sr
        self._recognizer = sr.Recognizer()
        self._language = language

    def transcribe(self, wav_bytes: bytes) -> str:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            sample_rate = wf.getframerate()
            sample_width = wf.getsampwidth()
            frames = wf.readframes(wf.getnframes())
        audio_data = self._sr.AudioData(frames, sample_rate, sample_width)
        return self._recognizer.recognize_google(audio_data, language=self._language).strip()


class WindowsSapiSTT:
    """Offline Windows System.Speech dictation fallback on WAV files."""

    def transcribe(self, wav_bytes: bytes) -> str:
        if os.name != "nt":
            return ""
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp.write(wav_bytes)
                tmp_path = tmp.name

            escaped = tmp_path.replace("'", "''")
            ps_script = (
                "Add-Type -AssemblyName System.Speech; "
                "$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine; "
                "$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
                f"$r.SetInputToWaveFile('{escaped}'); "
                "$res = $r.Recognize(); "
                "if ($res -and $res.Text) { Write-Output $res.Text }"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=8,
            )
            return (proc.stdout or "").strip()
        finally:
            if tmp_path:
                Path(tmp_path).unlink(missing_ok=True)


class STTEngine:
    """Unified multi-backend STT engine with automatic fallbacks."""

    def __init__(self, cfg: Optional[STTConfig] = None):
        self._cfg = cfg or STTConfig()
        self._local: Optional[FasterWhisperSTT] = None
        self._groq: Optional[GroqWhisperSTT] = None
        self._sr_google: Optional[SpeechRecognitionSTT] = None
        self._win_sapi: Optional[WindowsSapiSTT] = None

        if self._cfg.use_local:
            try:
                self._local = FasterWhisperSTT(self._cfg.model)
                logger.info("[STT] Local engine (faster-whisper) initialized.")
            except Exception as e:
                logger.info("[STT] faster-whisper not active (%s); using available fallbacks.", e)

        groq_key = (os.getenv("GROQ_API_KEY") or "").strip()
        if groq_key and not groq_key.startswith("your_"):
            try:
                self._groq = GroqWhisperSTT(groq_key)
                logger.info("[STT] Groq Whisper engine initialized.")
            except Exception as e:
                logger.warning("[STT] Groq Whisper unavailable: %s", e)

        try:
            self._sr_google = SpeechRecognitionSTT()
            logger.info("[STT] SpeechRecognition (Google) fallback ready.")
        except Exception as e:
            logger.debug("[STT] SpeechRecognition unavailable: %s", e)

        if os.name == "nt":
            self._win_sapi = WindowsSapiSTT()
            logger.info("[STT] Windows SAPI offline dictation fallback ready.")

        if not any((self._local, self._groq, self._sr_google, self._win_sapi)):
            raise RuntimeError("No STT backend could be initialized.")

    @property
    def available_backends(self) -> list[str]:
        names = []
        if self._local:
            names.append("faster_whisper")
        if self._groq:
            names.append("groq_whisper")
        if self._sr_google:
            names.append("google_sr")
        if self._win_sapi:
            names.append("windows_sapi")
        return names

    def transcribe(self, wav_bytes: bytes, filename: str = "audio.wav") -> STTResult:
        t0 = time.perf_counter()
        text = ""
        engine_used = "none"
        is_wav = wav_bytes[:4] == b"RIFF"

        if self._local and is_wav:
            try:
                text = self._normalize_text(self._local.transcribe(wav_bytes))
                engine_used = "faster_whisper"
            except Exception as e:
                logger.warning("[STT] faster-whisper failed: %s", e)

        if not text and self._groq:
            try:
                text = self._normalize_text(self._groq.transcribe(wav_bytes, filename=filename))
                engine_used = "groq_whisper"
            except Exception as e:
                logger.warning("[STT] Groq Whisper failed: %s", e)

        if not text and self._sr_google and is_wav:
            try:
                text = self._normalize_text(self._sr_google.transcribe(wav_bytes))
                engine_used = "google_sr"
            except Exception as e:
                logger.debug("[STT] Google SR did not match speech: %s", e)

        if not text and self._win_sapi and is_wav:
            try:
                text = self._normalize_text(self._win_sapi.transcribe(wav_bytes))
                engine_used = "windows_sapi"
            except Exception as e:
                logger.debug("[STT] Windows SAPI failed: %s", e)

        latency_ms = int((time.perf_counter() - t0) * 1000)
        confidence = self._score(text)
        low_conf = confidence < self._cfg.confidence_threshold

        logger.info(
            "[STT] engine=%s text=%r conf=%.2f latency=%dms",
            engine_used,
            text,
            confidence,
            latency_ms,
        )
        return STTResult(
            text=text,
            confidence=confidence,
            low_confidence=low_conf,
            latency_ms=latency_ms,
            engine=engine_used,
        )

    def _score(self, text: str) -> float:
        """Heuristic confidence proxy."""
        if not text:
            return 0.0
        t = text.lower().strip()
        if t in _NOISE_PHRASES:
            return 0.05
        if len(t) < _MIN_LEN:
            return 0.1
        words = t.split()
        if len(words) == 1 and words[0] in _SINGLE_GARBAGE:
            return 0.15
        alpha_ratio = sum(c.isalpha() for c in t) / max(len(t), 1)
        if alpha_ratio < 0.4:
            return 0.2
        if any(p.match(t) for p in _WEAK_PATTERNS):
            return 0.2
        word_score = min(len(words) / 4, 1.0)
        return 0.6 + 0.4 * word_score

    def _normalize_text(self, text: str) -> str:
        t = re.sub(r"\s+", " ", text).strip()
        t = re.sub(r"^[,.;:!?]+|[,.;:!?]+$", "", t).strip()
        lowered = t.lower()
        if lowered in _NOISE_PHRASES:
            return ""
        if any(p.match(lowered) for p in _WEAK_PATTERNS):
            return ""
        return t


__all__ = ["STTEngine", "STTConfig", "STTResult"]
