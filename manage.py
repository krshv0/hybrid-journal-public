#!/usr/bin/env python3
"""
manage.py — Day-to-day control for the Hybrid Journal RAG Engine service

Works on macOS, Linux, and Windows with a single consistent interface.
No dependencies beyond Python stdlib.

Commands:
    python manage.py status     Show service state and PID
    python manage.py start      Start the service
    python manage.py stop       Stop the service
    python manage.py restart    Stop then start
    python manage.py logs       Tail live logs (Ctrl-C to exit)
    python manage.py uninstall  Remove service from OS (keeps data + .env)
"""

from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

# ── Constants ────────────────────────────────────────────────────────────────

PROJECT_DIR   = Path(__file__).parent.resolve()
DATA_DIR      = PROJECT_DIR / "data"
LOG_FILE      = DATA_DIR / "service.stderr.log"

SERVICE_LABEL = "com.hybrid-journal.rag"
SERVICE_NAME  = "hybrid-journal"
WIN_TASK_NAME = "HybridJournalRAG"

PLIST_DEST    = Path.home() / "Library" / "LaunchAgents" / f"{SERVICE_LABEL}.plist"
SYSTEMD_DEST  = Path.home() / ".config" / "systemd" / "user" / f"{SERVICE_NAME}.service"

# ── Helpers ──────────────────────────────────────────────────────────────────

def _run(*args, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(list(args), capture_output=True, text=True, check=check)

def _ok(msg: str)   -> None: print(f"✓ {msg}")
def _info(msg: str) -> None: print(f"  {msg}")
def _warn(msg: str) -> None: print(f"⚠ {msg}")
def _err(msg: str)  -> None: print(f"✗ {msg}"); sys.exit(1)

PLAT = platform.system()  # "Darwin" | "Linux" | "Windows"

# ── macOS ─────────────────────────────────────────────────────────────────────

def _macos_status() -> None:
    if not PLIST_DEST.exists():
        _warn("Service not installed. Run: python install.py")
        return
    result = _run("launchctl", "list", SERVICE_LABEL)
    if result.returncode != 0 or "Could not find service" in result.stderr:
        _warn("Service is not loaded.")
        return
    # Parse PID from output like: <pid>\t<status>\t<label>
    line = result.stdout.strip().split("\n")[0] if result.stdout.strip() else ""
    parts = line.split("\t")
    pid = parts[0].strip() if parts else "-"
    status_code = parts[1].strip() if len(parts) > 1 else "-"
    if pid == "-" or pid == "0":
        _warn(f"Service is stopped (last exit code: {status_code})")
    else:
        _ok(f"Service is RUNNING  (PID {pid})")

def _macos_start() -> None:
    if not PLIST_DEST.exists():
        _err("Service not installed. Run: python install.py")
    _run("launchctl", "load", str(PLIST_DEST))
    _run("launchctl", "start", SERVICE_LABEL)
    time.sleep(1)
    _macos_status()

def _macos_stop() -> None:
    _run("launchctl", "stop", SERVICE_LABEL)
    _ok("Stop signal sent")

# ── Linux ─────────────────────────────────────────────────────────────────────

def _linux_status() -> None:
    if not SYSTEMD_DEST.exists():
        _warn("Service not installed. Run: python install.py")
        return
    result = _run("systemctl", "--user", "status", SERVICE_NAME)
    # Print a clean subset of systemctl output
    for line in result.stdout.splitlines()[:10]:
        print(f"  {line}")

def _linux_start() -> None:
    _run("systemctl", "--user", "start", SERVICE_NAME, check=True)
    _ok("Service started")

def _linux_stop() -> None:
    _run("systemctl", "--user", "stop", SERVICE_NAME, check=True)
    _ok("Service stopped")

# ── Windows ───────────────────────────────────────────────────────────────────

def _windows_status() -> None:
    result = _run("schtasks", "/Query", "/TN", WIN_TASK_NAME, "/FO", "LIST")
    if result.returncode != 0:
        _warn("Service not installed. Run: python install.py")
        return
    for line in result.stdout.splitlines():
        if any(k in line for k in ("TaskName", "Status", "Next Run", "Last Run")):
            _info(line.strip())

def _windows_start() -> None:
    result = _run("schtasks", "/Run", "/TN", WIN_TASK_NAME)
    if result.returncode == 0:
        _ok("Service started")
    else:
        _err(f"Failed to start: {result.stderr.strip()}")

def _windows_stop() -> None:
    result = _run("schtasks", "/End", "/TN", WIN_TASK_NAME)
    if result.returncode == 0:
        _ok("Service stopped")
    else:
        _warn("Could not stop task (may not be running)")

# ── Cross-platform dispatch ───────────────────────────────────────────────────

def cmd_status() -> None:
    _info(f"Service: Hybrid Journal RAG Engine")
    _info(f"Log    : {LOG_FILE}")
    print()
    if   PLAT == "Darwin":  _macos_status()
    elif PLAT == "Linux":   _linux_status()
    elif PLAT == "Windows": _windows_status()
    else: _warn(f"Unknown platform: {PLAT}")

def cmd_start() -> None:
    if   PLAT == "Darwin":  _macos_start()
    elif PLAT == "Linux":   _linux_start()
    elif PLAT == "Windows": _windows_start()
    else: _err(f"Unsupported platform: {PLAT}")

def cmd_stop() -> None:
    if   PLAT == "Darwin":  _macos_stop()
    elif PLAT == "Linux":   _linux_stop()
    elif PLAT == "Windows": _windows_stop()
    else: _err(f"Unsupported platform: {PLAT}")

def cmd_restart() -> None:
    cmd_stop()
    time.sleep(2)
    cmd_start()

def cmd_logs() -> None:
    """Tail the stderr log file live (Ctrl-C to stop)."""
    if not LOG_FILE.exists():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        LOG_FILE.touch()
        _info("Log file was empty — waiting for output…")

    _info(f"Tailing: {LOG_FILE}  (Ctrl-C to stop)\n")
    if PLAT == "Windows":
        # Windows doesn't have tail — use a Python implementation
        try:
            with LOG_FILE.open("r", encoding="utf-8", errors="replace") as f:
                f.seek(0, 2)  # seek to end
                while True:
                    line = f.readline()
                    if line:
                        print(line, end="")
                    else:
                        time.sleep(0.3)
        except KeyboardInterrupt:
            print()
    else:
        try:
            subprocess.run(["tail", "-n", "50", "-f", str(LOG_FILE)])
        except KeyboardInterrupt:
            print()

def cmd_uninstall() -> None:
    _info("Running uninstaller…")
    subprocess.run(
        [sys.executable, str(PROJECT_DIR / "install.py"), "--uninstall"],
        check=True,
    )

# ── Entry point ───────────────────────────────────────────────────────────────

COMMANDS = {
    "status":    cmd_status,
    "start":     cmd_start,
    "stop":      cmd_stop,
    "restart":   cmd_restart,
    "logs":      cmd_logs,
    "uninstall": cmd_uninstall,
}

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Manage the Hybrid Journal RAG Engine background service",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="\n".join(f"  {k:<12} {v.__doc__ or ''}" for k, v in COMMANDS.items()),
    )
    parser.add_argument(
        "command",
        choices=list(COMMANDS),
        help="Command to run",
    )
    args = parser.parse_args()
    COMMANDS[args.command]()


if __name__ == "__main__":
    main()
