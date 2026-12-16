#!/usr/bin/env python3
"""One-click uninstall for Freenove Computer Case Kit Mini (FNK0108 / FNK0113).

Stops leftover UI/task processes, removes services, desktop shortcuts,
cloned ~/utils, and installed Freenove PIO shared libraries.

Usage:
  cd ~/Freenove_Computer_Case_Kit_Mini_for_Raspberry_Pi
  sudo python3 uninstall.py
"""

from __future__ import annotations

import os
import signal
import shutil
import sys
import time
from pathlib import Path


SERVICES = (
    "task_led.service",
    "task_fan.service",
    "task_oled.service",
)

SHORTCUT_NAMES = (
    "FNK0108",
    "FNK0113",
)

FREENOVE_LIBS = (
    "libfreenove_ws2812_lib.so",
    "libfreenove_pwm_lib.so",
)

# Match cmdline fragments of product Python processes still running after stop.
PROCESS_MATCHES = (
    "app_ui.py",
    "app_ui_led.py",
    "app_ui_fan.py",
    "app_ui_monitor.py",
    "app_ui_oled.py",
    "task_led.py",
    "task_fan.py",
    "task_oled.py",
    "Freenove_Computer_Case_Kit_Mini_for_Raspberry_Pi",
)


def run(cmd: str, *, check: bool = False) -> int:
    print(f"+ {cmd}", flush=True)
    code = os.system(cmd)
    if check and code != 0:
        raise RuntimeError(f"Command failed ({code}): {cmd}")
    return code


def detect_home() -> Path:
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user and sudo_user != "root":
        return Path("/home") / sudo_user
    try:
        return Path(os.path.expanduser(f"~{os.getlogin()}"))
    except Exception:
        return Path.home() if os.geteuid() != 0 else Path("/home/pi")


def _read_cmdline(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except Exception:
        return ""
    return raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore")


def kill_product_processes(project_root: Path) -> None:
    print("\n=== Stop leftover UI / task processes ===", flush=True)
    my_pid = os.getpid()
    project_hint = str(project_root)
    matches = list(PROCESS_MATCHES) + [project_hint]

    pids: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == my_pid:
            continue
        cmdline = _read_cmdline(pid)
        if not cmdline:
            continue
        if any(token in cmdline for token in matches):
            pids.append(pid)

    if not pids:
        print("No matching product processes found", flush=True)
        return

    for pid in sorted(set(pids)):
        cmdline = _read_cmdline(pid)
        print(f"Stopping pid={pid}: {cmdline[:120]}", flush=True)
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except PermissionError as exc:
            print(f"  skip pid={pid}: {exc}", flush=True)

    time.sleep(0.8)

    for pid in sorted(set(pids)):
        if not Path(f"/proc/{pid}").exists():
            continue
        print(f"Force killing pid={pid}", flush=True)
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError as exc:
            print(f"  skip pid={pid}: {exc}", flush=True)


def remove_services() -> None:
    print("\n=== Remove systemd services ===", flush=True)
    for name in SERVICES:
        run(f"systemctl stop {name} 2>/dev/null")
        run(f"systemctl disable {name} 2>/dev/null")
        path = Path("/etc/systemd/system") / name
        if path.exists():
            path.unlink()
            print(f"Removed {path}", flush=True)
        else:
            print(f"Skip missing {path}", flush=True)
    run("systemctl daemon-reload")
    run("systemctl reset-failed 2>/dev/null")


def remove_shortcuts(home: Path) -> None:
    print("\n=== Remove desktop shortcuts ===", flush=True)
    desktop_candidates = [
        home / "Desktop",
        home / "desktop",
    ]
    apps_dir = home / ".local" / "share" / "applications"

    for name in SHORTCUT_NAMES:
        for desktop in desktop_candidates:
            path = desktop / f"{name}.desktop"
            if path.exists():
                path.unlink()
                print(f"Removed {path}", flush=True)
        app_path = apps_dir / f"{name}.desktop"
        if app_path.exists():
            app_path.unlink()
            print(f"Removed {app_path}", flush=True)


def remove_utils(home: Path) -> None:
    print("\n=== Remove ~/utils ===", flush=True)
    utils = home / "utils"
    if utils.exists():
        shutil.rmtree(utils, ignore_errors=True)
        print(f"Removed {utils}", flush=True)
    else:
        print(f"Skip missing {utils}", flush=True)


def remove_installed_libs() -> None:
    print("\n=== Remove installed Freenove PIO libraries ===", flush=True)
    lib_dirs = (
        Path("/usr/local/lib"),
        Path("/usr/lib"),
        Path("/usr/lib/aarch64-linux-gnu"),
    )
    removed = False
    for lib_dir in lib_dirs:
        if not lib_dir.is_dir():
            continue
        for name in FREENOVE_LIBS:
            path = lib_dir / name
            if path.exists() or path.is_symlink():
                path.unlink()
                print(f"Removed {path}", flush=True)
                removed = True
            for extra in lib_dir.glob(name + ".*"):
                extra.unlink()
                print(f"Removed {extra}", flush=True)
                removed = True
    if removed:
        run("ldconfig")
    else:
        print("No Freenove shared libraries found", flush=True)


def remove_runtime_cache(project_root: Path) -> None:
    print("\n=== Remove local runtime cache ===", flush=True)
    code_dir = project_root / "Code"
    targets = [
        code_dir / "__pycache__",
        code_dir / "app_config.json",
    ]
    for path in targets:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
            print(f"Removed {path}", flush=True)
        elif path.is_file():
            path.unlink()
            print(f"Removed {path}", flush=True)


def main() -> int:
    if os.geteuid() != 0:
        print("Please run with sudo: sudo python3 uninstall.py", file=sys.stderr)
        return 2

    project_root = Path(__file__).resolve().parent
    home = detect_home()
    print(f"Project: {project_root}", flush=True)
    print(f"Home: {home}", flush=True)

    try:
        remove_services()
        kill_product_processes(project_root)
        remove_shortcuts(home)
        remove_utils(home)
        remove_installed_libs()
        remove_runtime_cache(project_root)
    except Exception as exc:
        print(f"Error occurred: {exc}", file=sys.stderr, flush=True)
        return 1

    print("\nUninstall done.", flush=True)
    print("Reinstall with:", flush=True)
    print(f"  cd {project_root}", flush=True)
    print("  sudo python3 setup.py", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
