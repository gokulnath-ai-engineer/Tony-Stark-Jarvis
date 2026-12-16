"""
Windows Auto-Start Manager for JARVIS ("Hey Dude" Always-On Assistant)
======================================================================
Installs or removes a Windows Startup launcher in the user's Startup folder
so JARVIS (Backend API + Mobile Web HUD + 'Hey Dude' Voice Wake Daemon)
launches automatically whenever the laptop boots and logs in.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
REPO_ROOT = BACKEND_DIR.parent.parent
STARTUP_DIR = (
    Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    / "Microsoft"
    / "Windows"
    / "Start Menu"
    / "Programs"
    / "Startup"
)
VBS_PATH = STARTUP_DIR / "JARVIS_AutoStart.vbs"
RUNNER_BAT = REPO_ROOT / "Start_BACKGROUND_JARVIS.bat"


def install_autostart() -> Path:
    STARTUP_DIR.mkdir(parents=True, exist_ok=True)
    bat_escaped = str(RUNNER_BAT).replace('"', '""')
    vbs_content = (
        'Set WshShell = CreateObject("WScript.Shell")\n'
        f'WshShell.Run """{bat_escaped}""", 0, False\n'
    )
    VBS_PATH.write_text(vbs_content, encoding="utf-8")
    return VBS_PATH


def remove_autostart() -> bool:
    if VBS_PATH.exists():
        VBS_PATH.unlink()
        return True
    return False


def is_installed() -> bool:
    return VBS_PATH.exists()


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage JARVIS Windows boot auto-start.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--install", action="store_true", help="Enable auto-start on Windows login")
    group.add_argument("--remove", action="store_true", help="Disable auto-start on Windows login")
    group.add_argument("--status", action="store_true", help="Check auto-start status")
    args = parser.parse_args()

    if args.install:
        target = install_autostart()
        print(f"[OK] JARVIS Auto-Start installed at: {target}")
    elif args.remove:
        removed = remove_autostart()
        print("[OK] JARVIS Auto-Start removed." if removed else "[INFO] Auto-Start was not installed.")
    else:
        print(f"[STATUS] Enabled={is_installed()} ({VBS_PATH})")


if __name__ == "__main__":
    main()
