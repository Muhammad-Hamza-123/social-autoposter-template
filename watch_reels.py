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


def _notify_pwa(filenames: list[str], repo_slug: str = "", no_srt_files: list[str] | None = None) -> None:
    url = os.getenv("JARVIS_REELS_NOTIFY_URL", "").strip()
    token = os.getenv("JARVIS_REELS_NOTIFY_TOKEN", "").strip()
    if not url or not token or not filenames:
        return
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(
                {"filenames": filenames, "noSrtFiles": no_srt_files or [], "repo": repo_slug}
            ).encode("utf-8"),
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

    seen_data: dict[str, Any] = {}
    if SEEN_PATH.exists():
        try:
            seen_data = json.loads(SEEN_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            seen_data = {}
    if not isinstance(seen_data, dict):
        seen_data = {}
    daily_picks: dict[str, int] = seen_data.get("__daily_picks__") if isinstance(seen_data.get("__daily_picks__"), dict) else {}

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

    today_pkt = ig_autoposter.datetime.now(ig_autoposter.PKT_TZ).strftime("%Y-%m-%d")

    def _picked_today_pkt(item: dict[str, Any]) -> bool:
        ts = item.get("picked_at_utc") or ""
        if not ts:
            return False
        try:
            dt = ig_autoposter.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            return dt.astimezone(ig_autoposter.PKT_TZ).strftime("%Y-%m-%d") == today_pkt
        except ValueError:
            return False

    active_unposted = [
        i
        for i in (state.get("items") or [])
        if i.get("status") in ("pending", "approved", "auto_post", "uploading", "uploaded")
    ]
    auto_pick_daily = bool(state.get("auto_pick_daily")) or os.getenv("WATCH_DAILY_PICK_ONE", "").lower() == "true"
    auto_approve_picked = bool(state.get("auto_approve_picked")) or os.getenv("WATCH_AUTO_APPROVE_NEW", "").lower() == "true"
    max_stacked = 1 if auto_pick_daily else max(1, int(state.get("max_stacked_queue") or os.getenv("WATCH_MAX_ACTIVE_BUFFER", "100")))
    state_daily = int(state.get("daily_pick_limit") or os.getenv("WATCH_DAILY_PICK_LIMIT", "15"))
    daily_limit = 1 if auto_pick_daily else max(1, min(30, state_daily))

    # Count only videos ACTUALLY synced to GitHub today (survives mid-batch crashes without dropping #8..#15)
    picked_today = sum(
        1
        for i in (state.get("items") or [])
        if i.get("status") != "rejected" and _picked_today_pkt(i)
    )

    if auto_pick_daily and active_unposted:
        return []

    remaining_stack_slots = max_stacked - len(active_unposted)
    remaining_today_slots = daily_limit - picked_today
    if remaining_stack_slots <= 0 or remaining_today_slots <= 0:
        return []

    batch_limit = min(remaining_stack_slots, remaining_today_slots, 1 if auto_pick_daily else 5)

    # Sort strictly by earliest added/modified timestamp so videos pick & post 1-by-1 in order added
    all_mp4s = [p for p in export_dir.glob("*.mp4") if not p.name.startswith("_test_") and p.name not in ignored]
    all_mp4s.sort(key=lambda p: (p.stat().st_mtime, p.name))

    candidates: list[Path] = []
    for mp4 in all_mp4s:
        if mp4.name in queued_names:
            continue
        st = mp4.stat()
        prev = seen_data.get(mp4.name) if isinstance(seen_data.get(mp4.name), dict) else None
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

    ordered_names = [p.name for p in ready]
    selected_names = set(ordered_names)
    ig_autoposter.prepare_ig_queue(
        sync_from_export=True,
        generate_captions=True,
        export_dir=export_dir,
        reels_dir=REPO_ROOT,
        state_path=state_path,
        log_path=REPO_ROOT / "ig_published.json",
        only_filenames=selected_names,
        ordered_filenames=ordered_names,
        auto_approve_picked=auto_approve_picked,
    )

    repo_slug = _resolve_repo_slug()
    dest_mp4s = [REPO_ROOT / p.name for p in ready if (REPO_ROOT / p.name).exists()]
    ig_autoposter.sync_cloud_repo(dest_mp4s, reels_dir=REPO_ROOT, repo=repo_slug)

    # Remove temporary duplicate local copy in REPO_ROOT if source stays safely in WATCH_EXPORT_DIR
    if export_dir.resolve() != REPO_ROOT.resolve():
        for p in ready:
            copy_in_repo = REPO_ROOT / p.name
            if copy_in_repo.exists() and p.exists():
                copy_in_repo.unlink(missing_ok=True)

    for p in ready:
        st = p.stat()
        seen_data[p.name] = {"size": st.st_size, "mtime": st.st_mtime}
    daily_picks = {today_pkt: picked_today + len(ready)}
    seen_data["__daily_picks__"] = daily_picks
    SEEN_PATH.write_text(json.dumps(seen_data, indent=2), encoding="utf-8")

    synced = [p.name for p in ready]
    final_state = ig_autoposter.load_queue_state(state_path)
    no_srt_files = [
        i.get("filename")
        for i in final_state.get("items", [])
        if i.get("filename") in selected_names and not i.get("srt_path")
    ]
    _notify_pwa(synced, repo_slug, no_srt_files)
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
