"""Lightweight local folder watcher for social-autoposter-template.

Watches WATCH_EXPORT_DIR (from .env, defaulting to <repo>/Export/) for new .mp4 Reels
+ matching .srt transcripts, uploads MP4s straight to GitHub Release `reels-media`
(zero Vercel video bandwidth), commits queue state + SRTs, and optionally pings PWA.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import ig_autoposter  # noqa: E402

SEEN_PATH = REPO_ROOT / ".watcher_seen.json"
LOG_PATH = REPO_ROOT / "watcher.log"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _resolve_repo_slug() -> str:
    env_repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    if env_repo:
        return env_repo
    proc = subprocess.run(
        ["git", "config", "--get", "remote.origin.url"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        creationflags=_NO_WINDOW,
    )
    url = proc.stdout.strip()
    m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", url)
    return m.group(1) if m else ""


def _wait_stable(path: Path, wait_sec: float = 3.0) -> bool:
    if not path.exists():
        return False
    s1 = path.stat().st_size
    if s1 <= 0:
        return False
    time.sleep(wait_sec)
    return path.exists() and path.stat().st_size == s1


def _notify_pwa(filenames: list[str]) -> None:
    url = os.getenv("JARVIS_REELS_NOTIFY_URL", "").strip()
    token = os.getenv("JARVIS_REELS_NOTIFY_TOKEN", "").strip()
    if not url or not token or not filenames:
        return
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps({"filenames": filenames}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15):
            pass
    except Exception:
        pass


def process_once() -> list[str]:
    _load_dotenv(REPO_ROOT / ".env")
    export_dir_raw = os.getenv("WATCH_EXPORT_DIR", "").strip()
    export_dir = Path(export_dir_raw) if export_dir_raw else (REPO_ROOT / "Export")
    export_dir.mkdir(parents=True, exist_ok=True)

    seen: dict[str, Any] = {}
    if SEEN_PATH.exists():
        try:
            seen = json.loads(SEEN_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            seen = {}

    if (REPO_ROOT / ".git").exists():
        subprocess.run(
            ["git", "pull", "--rebase", "--autostash", "origin", "main"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            creationflags=_NO_WINDOW,
        )

    state_path = REPO_ROOT / "ig_queue_state.json"
    state = ig_autoposter.load_queue_state(state_path)
    ignored = set(state.get("ignored_files") or [])
    queued_names = {i.get("filename") for i in state.get("items", []) if i.get("filename")}

    active_unposted = [
        i
        for i in (state.get("items") or [])
        if i.get("status") in ("pending", "approved", "auto_post", "uploading", "uploaded")
    ]
    auto_pick_daily = bool(state.get("auto_pick_daily")) or os.getenv("WATCH_DAILY_PICK_ONE", "").lower() == "true"
    auto_approve_picked = bool(state.get("auto_approve_picked")) or os.getenv("WATCH_AUTO_APPROVE_NEW", "").lower() == "true"
    max_buffer = 1 if auto_pick_daily else max(1, int(os.getenv("WATCH_MAX_ACTIVE_BUFFER", "15")))

    if auto_pick_daily and active_unposted:
        return []

    remaining_slots = max_buffer - len(active_unposted)
    if remaining_slots <= 0:
        return []
    batch_limit = min(remaining_slots, 1 if auto_pick_daily else 5)

    candidates: list[Path] = []
    for mp4 in sorted(export_dir.glob("*.mp4")):
        if mp4.name.startswith("_test_") or mp4.name in ignored or mp4.name in queued_names:
            continue
        st = mp4.stat()
        prev = seen.get(mp4.name)
        in_repo_copy = (REPO_ROOT / mp4.name).exists()
        if (
            prev
            and prev.get("size") == st.st_size
            and abs(float(prev.get("mtime", 0)) - st.st_mtime) < 1e-3
            and in_repo_copy
        ):
            continue
        candidates.append(mp4)
        if len(candidates) >= batch_limit:
            break

    if not candidates:
        return []

    ready = [p for p in candidates if _wait_stable(p)]
    if not ready:
        return []

    selected_names = {p.name for p in ready}
    ig_autoposter.prepare_ig_queue(
        sync_from_export=True,
        generate_captions=True,
        export_dir=export_dir,
        reels_dir=REPO_ROOT,
        state_path=state_path,
        log_path=REPO_ROOT / "ig_published.json",
        only_filenames=selected_names,
        auto_approve_picked=auto_approve_picked,
    )

    repo_slug = _resolve_repo_slug()
    dest_mp4s = [REPO_ROOT / p.name for p in ready if (REPO_ROOT / p.name).exists()]
    ig_autoposter.sync_cloud_repo(dest_mp4s, reels_dir=REPO_ROOT, repo=repo_slug)

    # Remove temporary local copy in REPO_ROOT if source exists safely in WATCH_EXPORT_DIR
    if export_dir.resolve() != REPO_ROOT.resolve():
        for p in ready:
            copy_in_repo = REPO_ROOT / p.name
            if copy_in_repo.exists() and p.exists():
                copy_in_repo.unlink(missing_ok=True)

    for p in ready:
        st = p.stat()
        seen[p.name] = {"size": st.st_size, "mtime": st.st_mtime}
    SEEN_PATH.write_text(json.dumps(seen, indent=2), encoding="utf-8")

    synced = [p.name for p in ready]
    _notify_pwa(synced)
    return synced


def main() -> int:
    parser = argparse.ArgumentParser(description="Watch laptop Reels folder & sync to GitHub Release.")
    parser.add_argument("--once", action="store_true", help="Scan once and exit")
    parser.add_argument("--poll", type=float, default=30.0, help="Seconds between folder checks (default: 30)")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler()],
    )
    if args.once:
        synced = process_once()
        print(f"Synced: {synced}" if synced else "No new Reels found.")
        return 0

    logging.info("Watching for new Reels (poll=%ss)...", args.poll)
    while True:
        try:
            synced = process_once()
            if synced:
                logging.info("Synced new Reels: %s", synced)
        except Exception as exc:
            logging.error("Watcher error: %s", exc)
        time.sleep(args.poll)


if __name__ == "__main__":
    raise SystemExit(main())
