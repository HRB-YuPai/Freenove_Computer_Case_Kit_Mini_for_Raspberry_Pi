#!/usr/bin/env python3
"""One-click setup for Freenove Computer Case Kit Mini (FNK0108 / FNK0113).

Clones Freenove/utils (already synced with raspberrypi/utils + Freenove WS2812),
builds piolib shared libraries, then installs Python deps and the desktop shortcut.

Usage:
  cd ~/Freenove_Computer_Case_Kit_Mini_for_Raspberry_Pi
  sudo python3 setup.py

Note:
  Freenove/utils on GitHub must contain the fixed freenove_ws2812 sources.
  Do not use the old "examples-only" build path.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path


FREENOVE_UTILS_GIT = "https://github.com/Freenove/utils.git"
FREENOVE_UTILS_ZIP = (
    "https://github.com/Freenove/utils/archive/refs/heads/master.zip"
)


def run_command(command: str, *, cwd: str | None = None) -> None:
    """Execute the specified shell command"""
    print(f"Running: {command}")
    old_cwd = os.getcwd()
    try:
        if cwd:
            os.chdir(cwd)
        result = os.system(f"GIT_TERMINAL_PROMPT=0 {command}")
    finally:
        if cwd:
            os.chdir(old_cwd)
    if result != 0:
        raise Exception(f"Command failed: {command}")


def _run_quiet(command: str) -> None:
    result = os.system(f"GIT_TERMINAL_PROMPT=0 {command} >/dev/null 2>&1")
    if result != 0:
        raise Exception(f"Command failed: {command}")


def detect_home() -> Path:
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user and sudo_user != "root":
        return Path("/home") / sudo_user
    try:
        return Path(os.path.expanduser(f"~{os.getlogin()}"))
    except Exception:
        # No login terminal (e.g. root over a non-interactive shell): use this process's home
        return Path.home()


def get_raspberry_pi_model() -> str:
    try:
        with open("/proc/cpuinfo", "r") as f:
            for line in f:
                if line.startswith("Model"):
                    return line.strip().split(":")[-1].strip()
        return "Unknown Raspberry Pi Model"
    except Exception as e:
        print(f"Error reading /proc/cpuinfo: {e}")
        return "Error Reading"


def fetch_freenove_utils(dest: Path, max_retries: int = 3) -> None:
    if dest.exists():
        print("Repository directory already exists, removing for clean install")
        shutil.rmtree(dest, ignore_errors=True)

    for attempt in range(1, max_retries + 1):
        try:
            print(f"Attempting to clone repository (attempt {attempt}/{max_retries})")
            print(f"Running: git clone {FREENOVE_UTILS_GIT}")

            with tempfile.TemporaryDirectory(prefix="freenove-utils-") as tmp:
                zip_path = Path(tmp) / "utils.zip"
                extract_root = Path(tmp) / "extracted"
                try:
                    _run_quiet(
                        "curl -L --fail --silent --show-error "
                        "--connect-timeout 15 --max-time 180 "
                        f'-o "{zip_path}" "{FREENOVE_UTILS_ZIP}"'
                    )
                    extract_root.mkdir(parents=True, exist_ok=True)
                    _run_quiet(f'unzip -q "{zip_path}" -d "{extract_root}"')
                    children = [p for p in extract_root.iterdir() if p.is_dir()]
                    if len(children) != 1:
                        raise Exception("Unexpected zip layout")
                    shutil.move(str(children[0]), str(dest))
                except Exception:
                    if dest.exists():
                        shutil.rmtree(dest, ignore_errors=True)
                    _run_quiet(
                        f"timeout 120 git clone --depth 1 {FREENOVE_UTILS_GIT} {dest}"
                    )

            if not (dest / "piolib" / "examples" / "freenove_ws2812.c").is_file():
                raise Exception("Downloaded utils missing freenove_ws2812.c")
            print("Repository cloned successfully")
            return
        except Exception as e:
            print(f"Clone attempt {attempt} failed: {e}")
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            if attempt < max_retries:
                print("Retrying...")
            else:
                print("All retry attempts failed")
                raise Exception("Failed to clone repository after multiple attempts") from e


def install_piolib(home: Path) -> None:
    run_command(
        "sudo apt install -y build-essential cmake git curl unzip "
        "device-tree-compiler libfdt-dev libgnutls28-dev libpio-dev"
    )

    utils_dir = home / "utils"
    fetch_freenove_utils(utils_dir)

    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user and sudo_user != "root":
        run_command(f"chown -R {sudo_user}:{sudo_user} {utils_dir}")

    piolib_dir = utils_dir / "piolib"
    build_dir = piolib_dir / "build"
    if build_dir.exists():
        shutil.rmtree(build_dir, ignore_errors=True)

    print(f"Changed to directory: {piolib_dir}")
    # Build only Freenove product libs (+ matching local libpio).
    # Full "cmake --build" also builds official irqtest/irqtest2 which need
    # gpiolib from pinctrl and fail when building piolib alone.
    run_command("cmake -S . -B build -DBUILD_SHARED_LIBS=1", cwd=str(piolib_dir))
    run_command(
        "cmake --build build -j$(nproc) --target freenove_ws2812_lib freenove_pwm_lib",
        cwd=str(piolib_dir),
    )
    run_command("cmake --install build", cwd=str(piolib_dir))
    run_command("ldconfig")

    so_path = Path("/usr/local/lib/libfreenove_ws2812_lib.so")
    if not so_path.exists():
        raise Exception(f"Install failed: {so_path} not found")


def main() -> int:
    print("Starting setup...")
    project_root = Path(__file__).resolve().parent
    home = detect_home()

    try:
        run_command("sudo apt update")
        if "Pi 5" in get_raspberry_pi_model():
            install_piolib(home)
        else:
            print("Sorry, this Led is only compatible with Raspberry Pi 5")
            return 1
    except Exception as e:
        print(f"Error occurred: {e}")
        return 1

    try:
        run_command("sudo apt install -y python3-pip")
    except Exception as e:
        print(f"Error occurred: {e}")

    try:
        run_command("sudo apt install -y python3-luma.oled")
    except Exception as e:
        print(f"Error occurred: {e}")

    code_dir = project_root / "Code"
    pycache = code_dir / "__pycache__"
    if pycache.exists():
        shutil.rmtree(pycache, ignore_errors=True)

    run_command(f'cd "{code_dir}" && python3 create_desktop_shortcut.py')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
