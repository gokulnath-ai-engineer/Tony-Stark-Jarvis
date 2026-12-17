"""
JARVIS Auto-Connect Background Monitor
====================================
Checks internet connectivity every 5 seconds in a background thread.
Automatically switches BrainOrchestrator between Groq (online) and Ollama (offline)
with zero restarts and zero user clicks, and emits voice announcements:
  - "Internet connected, Mr. Red"
  - "Going offline, Mr. Red"
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from datetime import datetime
from typing import Callable, List, Optional, Tuple

logger = logging.getLogger("JARVIS.Connectivity")


def probe_internet(timeout: float = 2.0) -> bool:
    """Fast, lightweight internet reachability probe."""
    targets: Tuple[Tuple[str, int], ...] = (
        ("api.groq.com", 443),
        ("1.1.1.1", 443),
        ("8.8.8.8", 53),
    )
    for host, port in targets:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


class ConnectivityMonitor:
    """Polls internet every 5 seconds and triggers seamless LLM switching."""

    def __init__(
        self,
        interval_s: float = 5.0,
        probe_fn: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.interval_s = interval_s
        self._probe_fn = probe_fn or probe_internet
        self._override: Optional[bool] = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._callbacks: List[Callable[[bool, str], None]] = []

        # Initial probe
        self.online: bool = self._check_once()
        self.last_checked_at: str = datetime.now().isoformat(timespec="seconds")
        self.last_transition_at: Optional[str] = None
        self.last_announcement: str = ""

    def _check_once(self) -> bool:
        if self._override is not None:
            return self._override
        return bool(self._probe_fn())

    def set_override(self, online: Optional[bool]) -> bool:
        """Override connectivity state (useful for testing/simulation) and trigger transition immediately."""
        self._override = online
        return self.check_now()

    def register_callback(self, cb: Callable[[bool, str], None]) -> None:
        with self._lock:
            self._callbacks.append(cb)

    def check_now(self) -> bool:
        """Run an immediate connectivity check and fire transition callbacks if state changed."""
        new_online = self._check_once()
        self.last_checked_at = datetime.now().isoformat(timespec="seconds")
        announcement = ""
        changed = False

        with self._lock:
            if new_online != self.online:
                self.online = new_online
                changed = True
                self.last_transition_at = self.last_checked_at
                announcement = (
                    "Internet connected, Mr. Red"
                    if new_online
                    else "Going offline, Mr. Red"
                )
                self.last_announcement = announcement
                callbacks = list(self._callbacks)
            else:
                callbacks = []

        if changed:
            logger.info("[AutoConnect] State changed -> %s (%s)", "ONLINE" if new_online else "OFFLINE", announcement)
            for cb in callbacks:
                try:
                    cb(new_online, announcement)
                except Exception as exc:
                    logger.warning("[AutoConnect] Callback error: %s", exc)

        return new_online

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name="JARVIS-AutoConnect",
        )
        self._thread.start()
        logger.info("[AutoConnect] Background monitor started (interval=%.1fs, initial=%s)",
                    self.interval_s, "ONLINE" if self.online else "OFFLINE")

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run_loop(self) -> None:
        while not self._stop_event.wait(self.interval_s):
            try:
                self.check_now()
            except Exception as exc:
                logger.debug("[AutoConnect] Loop check error: %s", exc)

    def status(self) -> dict:
        return {
            "online": self.online,
            "state": "ONLINE" if self.online else "OFFLINE",
            "interval_seconds": self.interval_s,
            "last_checked_at": self.last_checked_at,
            "last_transition_at": self.last_transition_at,
            "last_announcement": self.last_announcement,
        }


__all__ = ["ConnectivityMonitor", "probe_internet"]
