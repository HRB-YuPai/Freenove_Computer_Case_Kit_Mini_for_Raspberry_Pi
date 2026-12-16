#!/usr/bin/env python3
"""One-click setup for Freenove Computer Case Kit Mini (FNK0108 / FNK0113).

1) Fetch Freenove/utils (provides freenove_ws2812 / freenove_pwm sources)
2) Overlay piolib from official raspberrypi/utils (RP1/DMA-compatible core)
3) Keep Freenove-only example files, then apply product WS2812 patches
4) Build and install shared libraries

Usage:
  cd ~/Freenove_Computer_Case_Kit_Mini_for_Raspberry_Pi
  sudo python3 setup.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path


FREENOVE_REPO = ("Freenove", "utils", "master")
RPI_REPO = ("raspberrypi", "utils", "master")

FREENOVE_KEEP_RELATIVE = (
    "examples/freenove_ws2812.c",
    "examples/freenove_ws2812.h",
    "examples/freenove_pwm.c",
    "examples/freenove_pwm.h",
    "examples/test_freenove_ws2812.c",
    "examples/test_freenove_pwm.c",
    "examples/CMakeLists.txt",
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
        return Path("/home/pi")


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


def _zip_candidates(owner: str, repo: str, branch: str) -> list[str]:
    path = f"{owner}/{repo}/archive/refs/heads/{branch}.zip"
    return [
        f"https://github.com/{path}",
        f"https://ghproxy.net/https://github.com/{path}",
        f"https://mirror.ghproxy.com/https://github.com/{path}",
        f"https://gitclone.com/github.com/{path}",
    ]


def _extract_repo_zip(zip_path: Path, dest: Path) -> None:
    extract_root = zip_path.parent / "extracted"
    if extract_root.exists():
        shutil.rmtree(extract_root, ignore_errors=True)
    extract_root.mkdir(parents=True, exist_ok=True)
    _run_quiet(f'unzip -q "{zip_path}" -d "{extract_root}"')

    children = [p for p in extract_root.iterdir() if p.is_dir()]
    if len(children) != 1:
        raise Exception(f"Unexpected zip layout under {extract_root}")
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    shutil.move(str(children[0]), str(dest))


def fetch_github_repo(owner: str, repo: str, branch: str, dest: Path, max_retries: int = 3) -> None:
    git_url = f"https://github.com/{owner}/{repo}.git"
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)

    for attempt in range(1, max_retries + 1):
        try:
            print(f"Attempting to clone repository (attempt {attempt}/{max_retries})")
            print(f"Running: git clone {git_url}")

            with tempfile.TemporaryDirectory(prefix=f"{owner}-{repo}-") as tmp:
                zip_path = Path(tmp) / f"{repo}.zip"
                last_error = None
                for url in _zip_candidates(owner, repo, branch):
                    try:
                        if zip_path.exists():
                            zip_path.unlink()
                        _run_quiet(
                            "curl -L --fail --silent --show-error "
                            "--connect-timeout 15 --max-time 180 "
                            f'-o "{zip_path}" "{url}"'
                        )
                        _extract_repo_zip(zip_path, dest)
                        if not (dest / "piolib").is_dir():
                            raise Exception("Downloaded archive missing piolib/")
                        print("Repository cloned successfully")
                        return
                    except Exception as exc:
                        last_error = exc
                        if dest.exists():
                            shutil.rmtree(dest, ignore_errors=True)

                # Fallback if zip mirrors all fail.
                _run_quiet(
                    f"timeout 120 git clone --depth 1 --branch {branch} {git_url} {dest}"
                )
                if not (dest / "piolib").is_dir():
                    raise Exception(last_error or "Clone missing piolib/")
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


def _copy_tree_overwrite(src: Path, dst: Path) -> None:
    if not src.is_dir():
        raise Exception(f"Missing directory: {src}")
    dst.mkdir(parents=True, exist_ok=True)
    for root, dirs, files in os.walk(src):
        rel = Path(root).relative_to(src)
        target_root = dst / rel
        target_root.mkdir(parents=True, exist_ok=True)
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            shutil.copy2(Path(root) / name, target_root / name)


def overlay_official_piolib(freenove_utils: Path, rpi_utils: Path) -> None:
    freenove_piolib = freenove_utils / "piolib"
    rpi_piolib = rpi_utils / "piolib"
    if not freenove_piolib.is_dir():
        raise Exception(f"Freenove utils missing piolib: {freenove_piolib}")
    if not rpi_piolib.is_dir():
        raise Exception(f"raspberrypi utils missing piolib: {rpi_piolib}")

    backup: dict[str, bytes] = {}
    for rel in FREENOVE_KEEP_RELATIVE:
        path = freenove_piolib / rel
        if path.is_file():
            backup[rel] = path.read_bytes()

    _copy_tree_overwrite(rpi_piolib, freenove_piolib)

    for rel, data in backup.items():
        path = freenove_piolib / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def apply_ws2812_patches(project_root: Path, utils_dir: Path) -> None:
    patch_dir = project_root / "patches"
    examples_dir = utils_dir / "piolib" / "examples"
    for name in ("freenove_ws2812.c", "freenove_ws2812.h"):
        src = patch_dir / name
        dst = examples_dir / name
        if not src.is_file():
            raise Exception(f"Missing patch file: {src}")
        shutil.copy2(src, dst)


def fix_piolib_cmake_order(piolib_dir: Path) -> None:
    """Ensure examples are configured after the local pio library target exists."""
    cmake_path = piolib_dir / "CMakeLists.txt"
    text = cmake_path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    kept = []
    examples_lines = []
    for line in lines:
        if "add_subdirectory(examples)" in line.replace(" ", ""):
            examples_lines.append(line if line.endswith("\n") else line + "\n")
            continue
        kept.append(line if line.endswith("\n") else line + "\n")
    if not examples_lines:
        examples_lines = ["add_subdirectory(examples)\n"]
    if kept and not kept[-1].endswith("\n"):
        kept[-1] += "\n"
    kept.extend(examples_lines)
    cmake_path.write_text("".join(kept), encoding="utf-8")


def install_piolib(project_root: Path, home: Path) -> None:
    run_command(
        "sudo apt install -y build-essential cmake device-tree-compiler "
        "libfdt-dev libgnutls28-dev libpio-dev git curl unzip"
    )

    utils_dir = home / "utils"
    if utils_dir.exists():
        print("Repository directory already exists, removing for clean install")
        shutil.rmtree(utils_dir, ignore_errors=True)

    fetch_github_repo(*FREENOVE_REPO, utils_dir)

    with tempfile.TemporaryDirectory(prefix="rpi-utils-") as tmp:
        rpi_utils = Path(tmp) / "utils"
        fetch_github_repo(*RPI_REPO, rpi_utils)
        overlay_official_piolib(utils_dir, rpi_utils)

    apply_ws2812_patches(project_root, utils_dir)
    # Official CMakeLists adds examples before the pio target exists, so freenove
    # accidentally links the system libpio while compiling against local headers.
    fix_piolib_cmake_order(utils_dir / "piolib")

    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user and sudo_user != "root":
        run_command(f"chown -R {sudo_user}:{sudo_user} {utils_dir}")

    piolib_dir = utils_dir / "piolib"
    build_dir = piolib_dir / "build"
    if build_dir.exists():
        shutil.rmtree(build_dir, ignore_errors=True)

    print(f"Changed to directory: {piolib_dir}")
    run_command("cmake -S . -B build -DBUILD_SHARED_LIBS=1", cwd=str(piolib_dir))
    run_command("cmake --build build -j$(nproc)", cwd=str(piolib_dir))
    run_command("cmake --install build", cwd=str(piolib_dir))
    run_command("ldconfig")


def main() -> int:
    print("Starting setup...")

    project_root = Path(__file__).resolve().parent
    home = detect_home()

    try:
        run_command("sudo apt update")
        if "Pi 5" in get_raspberry_pi_model():
            install_piolib(project_root, home)
        else:
            print("Sorry, this Led is only compatible with Raspberry Pi 5")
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
