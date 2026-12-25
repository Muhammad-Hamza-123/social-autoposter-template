"""Interactive local setup helper for social-autoposter-template.

Opens a visual Windows Folder Picker so you choose where your exported .mp4 + .srt
Reels arrive, writes .env cleanly, and installs a silent Windows Task Scheduler
background watcher (using pythonw.exe) so zero console popups ever appear.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
ENV_PATH = REPO_ROOT / ".env"


def pick_export_folder(default_dir: Path) -> Path:
    """Open a native folder picker dialog (fallback to console prompt if unavailable)."""
    print("\n[Step 1] Choose the laptop folder where you save finished Reels (.mp4 + .srt)...")
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askdirectory(
            title="Select the folder where your Reels (.mp4 + .srt) are saved",
            initialdir=str(default_dir),
        )
        root.destroy()
        if selected:
            chosen = Path(selected).resolve()
            print(f"Selected folder: {chosen}")
            return chosen
    except Exception:
        pass

    manual = input(f"Paste folder path (press Enter for default: {default_dir}): ").strip()
    return Path(manual).resolve() if manual else default_dir


def load_env_map(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    src = path if path.exists() else (REPO_ROOT / ".env.example")
    if not src.exists():
        return data
    for line in src.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        data[k.strip()] = v.strip()
    return data


def save_env_map(path: Path, data: dict[str, str]) -> None:
    lines = [f"{k}={v}" for k, v in data.items()]
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def register_windows_watcher() -> None:
    if os.name != "nt":
        print("Run `python watch_reels.py` in the background on macOS/Linux.")
        return
    py_dir = Path(sys.executable).parent
    pythonw = py_dir / "pythonw.exe"
    exe = str(pythonw if pythonw.exists() else sys.executable)
    cmd = f'"{exe}" "{REPO_ROOT / "watch_reels.py"}" --poll 30'
    res = subprocess.run(
        [
            "schtasks",
            "/Create",
            "/TN",
            "SocialAutoposterWatcher",
            "/TR",
            cmd,
            "/SC",
            "ONLOGON",
            "/F",
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode == 0:
        subprocess.run(["schtasks", "/Run", "/TN", "SocialAutoposterWatcher"], capture_output=True)
        print("Registered & started silent Windows background watcher (`SocialAutoposterWatcher`).")
    else:
        print(f"Could not register scheduled task automatically: {res.stderr.strip()}")
        print(f"You can start the watcher manually anytime with: {exe} watch_reels.py")


def main() -> int:
    print("=== Social Autoposter — Local Watcher Setup ===")
    default_export = REPO_ROOT / "Export"
    default_export.mkdir(exist_ok=True)
    chosen_folder = pick_export_folder(default_export)

    env_map = load_env_map(ENV_PATH)
    env_map["WATCH_EXPORT_DIR"] = str(chosen_folder)

    # Detect GitHub repo slug automatically if cloned
    proc = subprocess.run(
        ["git", "config", "--get", "remote.origin.url"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    remote = proc.stdout.strip()
    if "github.com" in remote and not env_map.get("GITHUB_REPOSITORY"):
        slug = remote.split("github.com")[-1].lstrip(":/").removesuffix(".git")
        env_map["GITHUB_REPOSITORY"] = slug

    print("\n[Step 2] Brand & Local Caption Env (press Enter to keep defaults / skip if using PWA Setup):")
    for key, label in (
        ("BRAND_NAME", "Brand / Page Name"),
        ("BRAND_HANDLE", "Social Handle (e.g. @yourbrand)"),
        ("AIINST_INSTANCE_ID", "AIINST Instance ID (optional if already set in PWA)"),
        ("AIINST_API_KEY", "AIINST API Key (optional if already set in PWA)"),
    ):
        cur = env_map.get(key, "")
        val = input(f"  {label} [{cur or 'blank'}]: ").strip()
        if val:
            env_map[key] = val

    save_env_map(ENV_PATH, env_map)
    print(f"\nSaved configuration to {ENV_PATH}")

    print("\n[Step 3] Ensuring Python `pillow` & GitHub CLI (`gh`) readiness...")
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "pillow"], check=False)

    gh_check = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True)
    if gh_check.returncode != 0:
        print("Notice: GitHub CLI (`gh`) is not signed in yet. Run `gh auth login` so MP4 uploads to GitHub Releases work smoothly.")

    ans = input("\nRegister silent background folder watcher to run automatically on login? [Y/n]: ").strip().lower()
    if ans in ("", "y", "yes"):
        register_windows_watcher()

    print("\nSetup complete! Drop any .mp4 (+ optional .srt) into:")
    print(f"  {chosen_folder}")
    print("It will auto-sync to your private GitHub repo and show up in your PWA Instagram tab!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
