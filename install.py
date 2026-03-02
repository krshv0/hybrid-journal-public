#!/usr/bin/env python3
"""
install.py — One-time setup for Hybrid Journal RAG Engine

Works on macOS, Linux, and Windows.
Requires Python 3.10+ (no other pre-installed dependencies).

Usage:
    python install.py              # interactive setup + service install
    python install.py --uninstall  # remove service and deregister from OS
    python install.py --no-service # set up env/venv only, skip service install
"""

from __future__ import annotations

import argparse
import getpass
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"

# ── Constants ────────────────────────────────────────────────────────────────

PROJECT_DIR  = Path(__file__).parent.resolve()
VENV_DIR     = PROJECT_DIR / ".venv"
ENV_FILE     = PROJECT_DIR / ".env"
ENV_EXAMPLE  = PROJECT_DIR / ".env.example"
DATA_DIR     = PROJECT_DIR / "data"            # default; may be overridden in .env
DEPLOY_DIR   = PROJECT_DIR / "deploy"

SERVICE_LABEL     = "com.hybrid-journal.rag"    # macOS launchd label
SERVICE_NAME      = "hybrid-journal"            # Linux systemd / Windows task name
WIN_TASK_NAME     = "HybridJournalRAG"

PLIST_TEMPLATE    = DEPLOY_DIR / "hybrid-journal.plist.template"
SERVICE_TEMPLATE  = DEPLOY_DIR / "hybrid-journal.service.template"

PLIST_DEST        = Path.home() / "Library" / "LaunchAgents" / f"{SERVICE_LABEL}.plist"
SYSTEMD_DEST      = Path.home() / ".config" / "systemd" / "user" / f"{SERVICE_NAME}.service"
WIN_WRAPPER       = PROJECT_DIR / "deploy" / "start_service.bat"

MIN_PYTHON = (3, 10)

# ── Helpers ──────────────────────────────────────────────────────────────────

def _print(msg: str, *, prefix: str = "  ") -> None:
    print(prefix + msg)

def _ok(msg: str)    -> None: _print(f"✓ {msg}", prefix="")
def _info(msg: str)  -> None: _print(f"  {msg}", prefix="")
def _warn(msg: str)  -> None: _print(f"⚠ {msg}", prefix="")
def _error(msg: str) -> None: _print(f"✗ {msg}", prefix=""); sys.exit(1)

def _ask(prompt: str, default: str = "") -> str:
    hint = f" [{default}]" if default else ""
    try:
        value = input(f"  ? {prompt}{hint}: ").strip()
    except (KeyboardInterrupt, EOFError):
        print(); sys.exit(0)
    return value or default

def _ask_secret(prompt: str) -> str:
    try:
        return getpass.getpass(f"  ? {prompt}: ").strip()
    except (KeyboardInterrupt, EOFError):
        print(); sys.exit(0)

def _run(*args, **kwargs) -> subprocess.CompletedProcess:
    """Run a command and raise on failure with a clean error message."""
    kwargs.setdefault("check", True)
    kwargs.setdefault("capture_output", True)
    kwargs.setdefault("text", True)
    try:
        return subprocess.run(list(args), **kwargs)
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.strip() if exc.stderr else ""
        _error(f"Command failed: {' '.join(str(a) for a in args)}\n  {stderr}")
        raise  # unreachable — _error calls sys.exit

def _fill_template(template_path: Path, substitutions: dict[str, str]) -> str:
    content = template_path.read_text(encoding="utf-8")
    for key, value in substitutions.items():
        content = content.replace(f"{{{{{key}}}}}", value)
    return content

def _read_env() -> dict[str, str]:
    """Parse existing .env into a dict (key=value, ignoring comments)."""
    if not ENV_FILE.exists():
        return {}
    result: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            k, _, v = line.partition("=")
            result[k.strip()] = v.strip()
    return result

def _write_env(updates: dict[str, str]) -> None:
    """Merge updates into .env without clobbering existing keys."""
    existing = _read_env()
    existing.update(updates)

    # Start from .env.example comments if .env doesn't exist yet
    if not ENV_FILE.exists() and ENV_EXAMPLE.exists():
        base = ENV_EXAMPLE.read_text(encoding="utf-8")
        # Replace placeholder values with real ones
        for k, v in existing.items():
            base = re.sub(rf"^{k}=.*$", f"{k}={v}", base, flags=re.MULTILINE)
        ENV_FILE.write_text(base, encoding="utf-8")
    else:
        lines = []
        written = set()
        if ENV_FILE.exists():
            for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if "=" in stripped and not stripped.startswith("#"):
                    k = stripped.split("=", 1)[0].strip()
                    if k in existing:
                        lines.append(f"{k}={existing[k]}")
                        written.add(k)
                        continue
                lines.append(line)
        for k, v in existing.items():
            if k not in written:
                lines.append(f"{k}={v}")
        ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")

# ── Step 1: Check Python version ─────────────────────────────────────────────

def check_python() -> None:
    v = sys.version_info[:2]
    if v < MIN_PYTHON:
        _error(
            f"Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ required. "
            f"You are running {v[0]}.{v[1]}.\n"
            "  Download: https://www.python.org/downloads/"
        )
    _ok(f"Python {v[0]}.{v[1]}.{sys.version_info[2]} OK")

# ── Step 2: Resolve Python interpreter ──────────────────────────────────────

def find_python() -> str:
    """
    Resolve the correct Python interpreter in priority order:
      1. Active pyenv virtualenv  (PYENV_VERSION / .python-version)
      2. pyenv which python       (explicit lookup)
      3. sys.executable           (whatever launched install.py)

    Always returns an absolute path — safe to hardcode into service files
    so launchd/systemd/Task Scheduler never need a shell profile.
    """
    pyenv_root = os.environ.get("PYENV_ROOT", str(Path.home() / ".pyenv"))
    pyenv_bin  = Path(pyenv_root) / "bin" / "pyenv"

    if pyenv_bin.exists():
        try:
            result = subprocess.run(
                [str(pyenv_bin), "which", "python"],
                capture_output=True, text=True, check=True,
            )
            python = result.stdout.strip()
            if python and Path(python).exists():
                _ok(f"pyenv Python detected : {python}")
                return python
        except subprocess.CalledProcessError:
            pass

    _info(f"Python (fallback)     : {sys.executable}")
    return sys.executable


# ── Step 3: Set up environment (reuse existing or create .venv) ───────────────

def setup_env(python: str) -> tuple[Path, Path]:
    """
    If the resolved Python already has all runtime dependencies (e.g. a pyenv
    virtualenv like ml-env is active), reuse it directly — no venv creation,
    no pip download.

    Otherwise create a project-local .venv and pip-install requirements.txt.

    Returns (python_exe, bin_dir) as absolute Paths.
    """
    probe = subprocess.run(
        [python, "-c",
         "import langchain_google_genai, chromadb, watchdog, sentence_transformers"],
        capture_output=True,
    )
    if probe.returncode == 0:
        _ok("All dependencies already present — skipping venv creation")
        bin_dir    = Path(python).parent
        python_exe = Path(python)
        return python_exe, bin_dir

    # ── need to build a fresh .venv ──────────────────────────────────────
    req = PROJECT_DIR / "requirements.txt"
    if not req.exists():
        _error("requirements.txt not found — is this the right directory?")

    bin_dir    = VENV_DIR / ("Scripts" if IS_WINDOWS else "bin")
    python_exe = bin_dir  / ("python.exe" if IS_WINDOWS else "python")

    if not python_exe.exists():
        _info("Creating virtual environment…")
        subprocess.run([python, "-m", "venv", str(VENV_DIR)], check=True)
        _ok("Virtual environment created")
    else:
        _info("Virtual environment already exists — reusing")

    _info("Installing dependencies (first run downloads ~1.5 GB embedding model)…")
    subprocess.run(
        [str(python_exe), "-m", "pip", "install", "--quiet",
         "--upgrade", "pip"], check=True,
    )
    subprocess.run(
        [str(python_exe), "-m", "pip", "install", "--quiet",
         "-r", str(req)], check=True,
    )
    _ok("Dependencies installed")
    return python_exe, bin_dir

# ── Step 4: Interactive configuration ────────────────────────────────────────

def configure() -> dict[str, str]:
    """Ask user for required config values. Returns dict of env vars to write."""
    print("\n  ── Configuration ──────────────────────────────────────")

    existing = _read_env()

    # VAULT_DIR
    current_vault = existing.get("VAULT_DIR", "")
    while True:
        vault_raw = _ask("Path to your Obsidian vault (folder of .md files)", current_vault)
        vault_path = Path(vault_raw).expanduser().resolve()
        if vault_path.is_dir():
            _ok(f"Vault found: {vault_path}")
            break
        _warn(f"Directory not found: {vault_path}  — try again")

    # GEMINI_API_KEY
    current_key = existing.get("GEMINI_API_KEY", "")
    if current_key and current_key not in ("your_gemini_api_key_here", ""):
        _ok(f"Gemini API key already set (ends …{current_key[-4:]})")
        gemini_key = current_key
    else:
        print("  ℹ Get a free Gemini key at https://aistudio.google.com/app/apikey")
        gemini_key = _ask_secret("Gemini API key")
        if not gemini_key:
            _error("GEMINI_API_KEY is required.")

    return {
        "VAULT_DIR":       str(vault_path),
        "GEMINI_API_KEY":  gemini_key,
        "LANGSMITH_TRACING": existing.get("LANGSMITH_TRACING", "false"),
    }

# ── Step 5: Platform service installers ──────────────────────────────────────

def _ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

def install_service_macos(python_exe: Path, venv_bin: Path) -> None:
    _info("Installing macOS LaunchAgent…")
    PLIST_DEST.parent.mkdir(parents=True, exist_ok=True)
    _ensure_data_dir()

    filled = _fill_template(PLIST_TEMPLATE, {
        "PYTHON":      str(python_exe),
        "PROJECT_DIR": str(PROJECT_DIR),
        "VENV_BIN":    str(venv_bin),
    })
    PLIST_DEST.write_text(filled, encoding="utf-8")

    # Unload first in case an old version is loaded
    subprocess.run(["launchctl", "unload", str(PLIST_DEST)],
                   capture_output=True)
    _run("launchctl", "load", str(PLIST_DEST))
    _ok(f"LaunchAgent installed: {PLIST_DEST.name}")
    _ok("Service started — runs at login automatically")

def install_service_linux(python_exe: Path) -> None:
    _info("Installing systemd user service…")
    SYSTEMD_DEST.parent.mkdir(parents=True, exist_ok=True)
    _ensure_data_dir()

    filled = _fill_template(SERVICE_TEMPLATE, {
        "PYTHON":      str(python_exe),
        "PROJECT_DIR": str(PROJECT_DIR),
    })
    SYSTEMD_DEST.write_text(filled, encoding="utf-8")

    _run("systemctl", "--user", "daemon-reload")
    _run("systemctl", "--user", "enable", "--now", SERVICE_NAME)

    # Enable linger so the service starts at boot without a login session
    try:
        _run("loginctl", "enable-linger", getpass.getuser())
        _info("loginctl linger enabled (service survives logout)")
    except SystemExit:
        _warn("Could not enable linger — service will only run while logged in")

    _ok(f"systemd user service installed: {SYSTEMD_DEST.name}")
    _ok("Service started — runs at login automatically")

def install_service_windows(python_exe: Path) -> None:
    _info("Installing Windows Task Scheduler job…")
    _ensure_data_dir()

    # pythonw.exe runs without a console window
    pythonw = python_exe.parent / "pythonw.exe"
    if not pythonw.exists():
        pythonw = python_exe  # fallback to python.exe

    # Write a wrapper bat so we can capture stdout/stderr
    bat_content = (
        f'@echo off\n'
        f'cd /d "{PROJECT_DIR}"\n'
        f'"{pythonw}" "{PROJECT_DIR}\\run_rag.py" watch '
        f'>> "{DATA_DIR}\\service.stdout.log" '
        f'2>> "{DATA_DIR}\\service.stderr.log"\n'
    )
    WIN_WRAPPER.parent.mkdir(parents=True, exist_ok=True)
    WIN_WRAPPER.write_text(bat_content, encoding="utf-8")

    _run(
        "schtasks", "/Create", "/F",
        "/TN", WIN_TASK_NAME,
        "/TR", f'"{WIN_WRAPPER}"',
        "/SC", "ONLOGON",
        "/RL", "LIMITED",
        "/IT",
    )
    # Start it immediately without waiting for next login
    _run("schtasks", "/Run", "/TN", WIN_TASK_NAME)
    _ok(f"Task Scheduler job created: {WIN_TASK_NAME}")
    _ok("Service started — runs at login automatically")

# ── Step 5b: Uninstallers ─────────────────────────────────────────────────────

def uninstall_service_macos() -> None:
    if PLIST_DEST.exists():
        subprocess.run(["launchctl", "unload", str(PLIST_DEST)], capture_output=True)
        PLIST_DEST.unlink()
        _ok("LaunchAgent removed")
    else:
        _info("No LaunchAgent found — nothing to remove")

def uninstall_service_linux() -> None:
    if SYSTEMD_DEST.exists():
        subprocess.run(["systemctl", "--user", "disable", "--now", SERVICE_NAME],
                       capture_output=True)
        SYSTEMD_DEST.unlink()
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
        _ok("systemd service removed")
    else:
        _info("No systemd service found — nothing to remove")

def uninstall_service_windows() -> None:
    subprocess.run(["schtasks", "/End", "/TN", WIN_TASK_NAME], capture_output=True)
    result = subprocess.run(
        ["schtasks", "/Delete", "/F", "/TN", WIN_TASK_NAME],
        capture_output=True
    )
    if result.returncode == 0:
        _ok("Task Scheduler job removed")
    else:
        _info("No scheduled task found — nothing to remove")
    if WIN_WRAPPER.exists():
        WIN_WRAPPER.unlink()

# ── Main ─────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Hybrid Journal RAG Engine installer")
    parser.add_argument("--uninstall",   action="store_true", help="Remove service and deregister from OS")
    parser.add_argument("--no-service",  action="store_true", help="Set up env/venv only, skip service install")
    args = parser.parse_args()

    plat = platform.system()  # "Darwin" | "Linux" | "Windows"

    # ── Uninstall path ────────────────────────────────────────────────────
    if args.uninstall:
        print("\nUninstalling Hybrid Journal RAG Engine service…\n")
        if plat == "Darwin":
            uninstall_service_macos()
        elif plat == "Linux":
            uninstall_service_linux()
        elif plat == "Windows":
            uninstall_service_windows()
        else:
            _warn(f"Unsupported platform: {plat} — manual removal required")
        _ok("Uninstall complete. Data and .env are preserved.")
        return

    # ── Install path ──────────────────────────────────────────────────────
    print(f"\n  Hybrid Journal RAG Engine — Installer")
    print(f"  Project : {PROJECT_DIR}")
    print(f"  Platform: {plat} {platform.release()}")
    print()

    check_python()
    python = find_python()
    python_exe, venv_bin = setup_env(python)

    env_updates = configure()
    _write_env(env_updates)
    _ok(".env written")

    if args.no_service:
        _ok("Setup complete (service install skipped)")
        _info("To start manually: python run_rag.py watch")
        return

    print("\n  ── Service installation ───────────────────────────────")
    if plat == "Darwin":
        install_service_macos(python_exe, venv_bin)
    elif plat == "Linux":
        install_service_linux(python_exe)
    elif plat == "Windows":
        install_service_windows(python_exe)
    else:
        _warn(f"Unknown platform '{plat}' — skipping service install")
        _info("Start manually: python run_rag.py watch")

    print(f"""
  ✓ Installation complete.

  Logs  : tail -f {DATA_DIR}/service.stderr.log
  Manage: python manage.py status | start | stop | logs | uninstall
    """)


if __name__ == "__main__":
    main()
