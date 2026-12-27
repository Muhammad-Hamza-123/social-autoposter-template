"""Self-contained Instagram Reels autoposter, approval queue & aiinst.dev caption generator."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


REELS_HOME = Path(__file__).resolve().parent
DEFAULT_API_VERSION = "v27.0"
DEFAULT_AIINST_URL = "https://aiinst-backend.onrender.com/api/v1/compute/stream"
DEFAULT_RELEASE_TAG = "reels-media"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
PUBLISHED_LOG_PATH = REELS_HOME / "ig_published.json"
QUEUE_STATE_PATH = REELS_HOME / "ig_queue_state.json"
PKT_TZ = timezone(timedelta(hours=5))
_SRT_TIMECODE_RE = re.compile(r"^\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}[,.]\d{3}")
_HASHTAG_RE = re.compile(r"#[A-Za-z0-9_]+")
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VALID_STATUSES = ("pending", "approved", "auto_post", "uploading", "uploaded", "upload_failed", "published", "rejected", "posted")


def is_photo_filename(name: str) -> bool:
    """Return True if filename has a supported Instagram Feed photo extension."""
    return Path(name).suffix.lower() in PHOTO_EXTS


def is_photo_item(item: dict[str, Any]) -> bool:
    """Return True if a queue entry represents an Instagram photo rather than a video Reel."""
    return item.get("media_type") == "photo" or is_photo_filename(str(item.get("filename") or item.get("image_path") or ""))


class InstagramPublishError(RuntimeError):
    """Raised when Meta Graph API returns an error or container fails processing."""


@dataclass
class InstagramConfig:
    """Configuration loaded from environment variables for Instagram Graph API."""

    ig_user_id: str
    access_token: str
    api_version: str = DEFAULT_API_VERSION
    page_id: str = ""

    @classmethod
    def from_env(cls) -> "InstagramConfig":
        """Load Instagram Graph API settings from environment variables."""
        ig_user_id = os.getenv("IG_USER_ID", "").strip()
        access_token = os.getenv("IG_ACCESS_TOKEN", "").strip()
        api_version = os.getenv("IG_API_VERSION", DEFAULT_API_VERSION).strip() or DEFAULT_API_VERSION
        page_id = os.getenv("IG_PAGE_ID", "").strip()

        if not ig_user_id:
            raise InstagramPublishError("IG_USER_ID is missing. Set it in .env or GitHub Secrets.")
        if not access_token:
            raise InstagramPublishError("IG_ACCESS_TOKEN is missing. Set it in .env or GitHub Secrets.")
        return cls(
            ig_user_id=ig_user_id,
            access_token=access_token,
            api_version=api_version,
            page_id=page_id,
        )


@dataclass
class AiinstConfig:
    """Configuration for the aiinst.dev serverless AI caption agent."""

    api_url: str
    instance_id: str
    api_key: str

    @classmethod
    def from_env(cls) -> "AiinstConfig | None":
        """Return AiinstConfig if credentials are present, else None."""
        api_key = os.getenv("AIINST_API_KEY", "").strip()
        instance_id = os.getenv("AIINST_INSTANCE_ID", "").strip()
        api_url = os.getenv("AIINST_API_URL", DEFAULT_AIINST_URL).strip() or DEFAULT_AIINST_URL
        if not api_key or not instance_id or api_key == "your_aiinst_api_key":
            return None
        return cls(api_url=api_url, instance_id=instance_id, api_key=api_key)


@dataclass
class PublishResult:
    """Outcome of publishing (or dry-running) an Instagram Reel."""

    media_id: str
    container_id: str
    video_path: str
    caption: str
    srt_path: str = ""
    caption_source: str = "manual"
    dry_run: bool = False


def _graph_request(
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: int = 120,
) -> dict[str, Any]:
    """Send an HTTP request to Meta Graph / rupload endpoints and parse JSON."""
    full_url = url
    if params:
        encoded = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        full_url = f"{url}?{encoded}"

    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)

    req = urllib.request.Request(full_url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            err_json = json.loads(body)
            err = err_json.get("error", {})
            msg = err.get("message") or body
            code = err.get("code")
            subcode = err.get("error_subcode")
            detail = f"HTTP {exc.code} (code={code}, subcode={subcode}): {msg}"
        except json.JSONDecodeError:
            detail = f"HTTP {exc.code}: {body}"
        raise InstagramPublishError(detail) from exc
    except urllib.error.URLError as exc:
        raise InstagramPublishError(f"Network error contacting Meta API: {exc.reason}") from exc


def parse_srt_to_transcript(srt_path: Path) -> str:
    """Extract clean spoken text from an .srt subtitle file."""
    if not srt_path.exists():
        return ""
    lines: list[str] = []
    for raw_line in srt_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.isdigit() or _SRT_TIMECODE_RE.match(line):
            continue
        clean = re.sub(r"<[^>]+>", "", line).strip()
        if clean:
            lines.append(clean)
    return " ".join(lines)


def find_matching_srt(
    video_path: Path,
    *,
    export_dir: Path | None = None,
    reels_dir: Path = REELS_HOME,
) -> Path | None:
    """Locate a matching .srt transcript next to the video or in Export/."""
    candidates = [
        video_path.with_suffix(".srt"),
        reels_dir / f"{video_path.stem}.srt",
    ]
    if export_dir is not None:
        candidates.append(export_dir / f"{video_path.stem}.srt")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def extract_hashtags(caption: str) -> list[str]:
    """Extract unique hashtags from a caption while preserving order."""
    seen: set[str] = set()
    tags: list[str] = []
    for tag in _HASHTAG_RE.findall(caption or ""):
        low = tag.lower()
        if low not in seen:
            seen.add(low)
            tags.append(tag)
    return tags


def _clean_caption_text(raw_caption: str) -> str:
    """Normalize AI-generated caption text and enforce Instagram's 2,200-char limit."""
    text = raw_caption.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        text = text[1:-1].strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    if len(text) > 2200:
        text = text[:2197].rstrip() + "..."
    return text


def _extract_aiinst_text(payload: Any) -> str:
    """Extract text output from aiinst.dev response (plain string or JSON object)."""
    if isinstance(payload, str):
        return payload
    if isinstance(payload, dict):
        for key in ("output", "response", "reply", "message", "text", "content", "result"):
            val = payload.get(key)
            if isinstance(val, str) and val.strip():
                return val
    return str(payload)


def generate_caption_with_aiinst(
    media_path: Path,
    transcript: str,
    *,
    aiinst_config: AiinstConfig | None = None,
    media_type: str | None = None,
    timeout: int = 60,
) -> str | None:
    """Call aiinst.dev agent to write a viral Instagram caption for a Reel video or Feed photo."""
    cfg = aiinst_config or AiinstConfig.from_env()
    if cfg is None:
        return None

    kind = media_type or ("photo" if is_photo_filename(media_path.name) else "video")
    title = media_path.stem.replace("_", " ").replace("-", " ").strip()
    kind_label = "Instagram Feed Photo" if kind == "photo" else "Instagram Reel"
    prompt_parts = [
        f"{kind_label} filename/topic: {title}",
        f"Account: {os.getenv('BRAND_HANDLE', '@yourbrand')} ({os.getenv('BRAND_NAME', 'Your Brand')})",
    ]
    if transcript:
        prompt_parts.append(
            f"Spoken voiceover transcript (CONTEXT ONLY — DO NOT repeat or paraphrase these sentences):\n{transcript}"
        )
    elif kind == "photo":
        prompt_parts.append(f"Photo topic: {title}. Write an engaging Instagram post caption from this photo topic.")
    else:
        prompt_parts.append("No SRT transcript provided; craft an engaging caption from the Reel topic.")
    if kind == "photo":
        prompt_parts.append(
            "Write an engaging Instagram Feed Photo caption with: (1) a fresh scroll-stopping hook on line 1, "
            "(2) 2-3 concise value takeaways or behind-the-scenes context, (3) a clear comment CTA, and "
            "(4) 6-8 relevant hashtags. Return ONLY the ready-to-post caption text."
        )
    else:
        prompt_parts.append(
            "CRITICAL RULE: Viewers already hear the voiceover in the Reel. NEVER copy, quote, or lightly "
            "reword sentences from the transcript above (especially not its opening hook or closing question). "
            "Write a fresh companion Instagram Reel caption adding value beyond the audio: (1) a brand-new "
            "curiosity/contrarian hook on line 1, (2) 2-3 crisp save-worthy builder insights in fresh words, "
            "(3) an original comment-trigger question, and (4) 6-8 relevant hashtags. Return ONLY the ready-to-post caption text."
        )

    body = json.dumps(
        {
            "message": "\n\n".join(prompt_parts),
            "session_id": f"ig-{media_path.stem}-{uuid.uuid4().hex[:8]}",
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        cfg.api_url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Instance-ID": cfg.instance_id,
            "Authorization": f"Bearer {cfg.api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if not raw.strip():
                return None
            try:
                parsed = json.loads(raw)
                extracted = _extract_aiinst_text(parsed)
            except json.JSONDecodeError:
                extracted = raw
            cleaned = _clean_caption_text(extracted)
            return cleaned or None
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
        return None


def sync_export_to_ig_reels(
    *,
    export_dir: Path,
    reels_dir: Path = REELS_HOME,
    state_path: Path = QUEUE_STATE_PATH,
    only_filenames: set[str] | None = None,
) -> list[str]:
    """Copy new .mp4 Reels (root or videos/) + matching .srt and photos/* from Export/ to reels_dir."""
    reels_dir.mkdir(parents=True, exist_ok=True)
    (reels_dir / "photos").mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    if not export_dir.exists():
        return copied

    ignored = set(load_queue_state(state_path).get("ignored_files") or [])

    video_sources: list[Path] = list(sorted(export_dir.glob("*.mp4")))
    if (export_dir / "videos").is_dir():
        video_sources.extend(sorted((export_dir / "videos").glob("*.mp4")))

    for mp4 in video_sources:
        if mp4.name.startswith("_test_") or mp4.name in ignored:
            continue
        if only_filenames is not None and mp4.name not in only_filenames:
            continue
        dest_mp4 = reels_dir / mp4.name
        if not dest_mp4.exists() or mp4.stat().st_mtime > dest_mp4.stat().st_mtime:
            shutil.copy2(mp4, dest_mp4)
            copied.append(mp4.name)

        src_srt = mp4.with_suffix(".srt")
        if not src_srt.exists():
            src_srt = export_dir / f"{mp4.stem}.srt"
        if src_srt.exists():
            dest_srt = reels_dir / src_srt.name
            if not dest_srt.exists() or src_srt.stat().st_mtime > dest_srt.stat().st_mtime:
                shutil.copy2(src_srt, dest_srt)

    photos_src_dir = export_dir / "photos"
    if photos_src_dir.is_dir():
        for img in sorted(photos_src_dir.iterdir()):
            if not img.is_file() or img.name.startswith("_test_") or not is_photo_filename(img.name):
                continue
            if img.name in ignored:
                continue
            if only_filenames is not None and img.name not in only_filenames:
                continue
            dest_img = reels_dir / "photos" / img.name
            if not dest_img.exists() or img.stat().st_mtime > dest_img.stat().st_mtime:
                shutil.copy2(img, dest_img)
                copied.append(img.name)

    return copied


def is_within_schedule_window_pkt(
    schedule_time_pkt: str | None,
    *,
    default_hhmm: str = "19:00",
    window_minutes: int = 180,
    now_utc: datetime | None = None,
) -> tuple[bool, str]:
    """Return True if current PKT time is within [sched, sched + window_minutes)."""
    raw = (schedule_time_pkt or "").strip() or default_hhmm
    m = re.match(r"^([01]\d|2[0-3]):([0-5]\d)$", raw)
    if not m:
        raw = default_hhmm
        m = re.match(r"^([01]\d|2[0-3]):([0-5]\d)$", raw)
    sched_mins = int(m.group(1)) * 60 + int(m.group(2)) if m else 19 * 60
    ref = (now_utc or datetime.now(timezone.utc)).astimezone(PKT_TZ)
    now_mins = ref.hour * 60 + ref.minute
    delta = (now_mins - sched_mins) % 1440
    if delta > window_minutes:
        return (
            False,
            f"Skipped delayed GitHub schedule cron ({ref.strftime('%H:%M')} PKT is {delta}m past {raw} PKT; Vercel scheduler owns exact slot).",
        )
    return True, f"Within PKT schedule window ({ref.strftime('%H:%M')} PKT vs {raw} PKT)."


def _probe_video_duration(video_path: Path) -> float:
    """Return video duration in seconds via ffprobe/ffmpeg, or 60.0 fallback."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            creationflags=_NO_WINDOW,
        )
        if proc.returncode == 0:
            try:
                val = float(proc.stdout.strip())
                if val > 0:
                    return val
            except ValueError:
                pass
    return 60.0


def prepare_web_optimized_mp4(
    src_path: Path,
    *,
    max_mb: float = 240.0,
    work_dir: Path | None = None,
) -> tuple[Path, bool]:
    """Compress >max_mb MP4s cleanly to 1080p H.264 (<300MB Meta Reels limit); returns (path, is_temp)."""
    if not src_path.exists():
        return src_path, False
    max_bytes = int(max_mb * 1024 * 1024)
    src_size = src_path.stat().st_size
    if src_size <= max_bytes:
        return src_path, False

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        if src_size > 295 * 1024 * 1024:
            raise InstagramPublishError(
                f"{src_path.name} is {src_size / (1024 * 1024):.1f} MB (>300 MB Meta limit) and ffmpeg is unavailable to compress it."
            )
        return src_path, False

    out_dir = work_dir or Path(tempfile.mkdtemp(prefix="ig_opt_"))
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / src_path.name
    dur = _probe_video_duration(src_path)
    audio_bps = 160_000
    total_target_bps = int((max_bytes * 8 * 0.88) / max(dur, 1.0))
    video_bps = max(1_500_000, min(14_000_000, total_target_bps - audio_bps))

    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(src_path),
        "-vf",
        "scale=w='min(1080,iw)':h=-2",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "21",
        "-maxrate",
        str(video_bps),
        "-bufsize",
        str(video_bps * 2),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, creationflags=_NO_WINDOW)
    if proc.returncode != 0 or not out_path.exists():
        if src_size > 295 * 1024 * 1024:
            raise InstagramPublishError(f"FFmpeg optimization failed for {src_path.name}: {proc.stderr[-300:]}")
        return src_path, False

    if out_path.stat().st_size > 290 * 1024 * 1024:
        strict_bps = max(1_000_000, int(video_bps * 0.68))
        out_path2 = out_dir / f"strict_{src_path.name}"
        proc2 = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-i",
                str(src_path),
                "-vf",
                "scale=w='min(1080,iw)':h=-2",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "25",
                "-maxrate",
                str(strict_bps),
                "-bufsize",
                str(strict_bps * 2),
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                str(out_path2),
            ],
            capture_output=True,
            text=True,
            creationflags=_NO_WINDOW,
        )
        if proc2.returncode == 0 and out_path2.exists():
            out_path2.replace(out_path)

    return out_path, True


def sync_cloud_repo(
    mp4_files: list[Path] | None = None,
    *,
    reels_dir: Path = REELS_HOME,
    repo: str = "",
    release_tag: str = DEFAULT_RELEASE_TAG,
) -> dict[str, Any]:
    """Upload new MP4s to GitHub Release (auto-optimizing >240MB videos) and push lightweight queue/SRT changes to GitHub."""
    if not repo:
        repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    targets = mp4_files if mp4_files is not None else sorted(reels_dir.glob("*.mp4"))
    uploaded: list[str] = []
    for mp4 in targets:
        if not mp4.exists():
            continue
        upload_src, is_temp = prepare_web_optimized_mp4(mp4, max_mb=240.0)
        try:
            proc = subprocess.run(
                ["gh", "release", "upload", release_tag, str(upload_src), "--clobber", "-R", repo],
                cwd=reels_dir,
                capture_output=True,
                text=True,
                creationflags=_NO_WINDOW,
            )
            if proc.returncode != 0:
                raise InstagramPublishError(f"Release upload failed for {mp4.name}: {(proc.stderr or proc.stdout).strip()}")
            uploaded.append(mp4.name)
        finally:
            if is_temp:
                shutil.rmtree(upload_src.parent, ignore_errors=True)

    subprocess.run(["git", "add", "."], cwd=reels_dir, capture_output=True, text=True, creationflags=_NO_WINDOW)
    commit_proc = subprocess.run(
        ["git", "commit", "-m", "chore(ig): auto-sync new reel from Export/"],
        cwd=reels_dir,
        capture_output=True,
        text=True,
        creationflags=_NO_WINDOW,
    )
    committed = commit_proc.returncode == 0
    if not committed and "nothing to commit" not in (commit_proc.stdout + commit_proc.stderr).lower():
        raise InstagramPublishError((commit_proc.stderr or commit_proc.stdout).strip())

    pull_proc = subprocess.run(
        ["git", "pull", "--rebase", "--autostash", "origin", "main"],
        cwd=reels_dir,
        capture_output=True,
        text=True,
        creationflags=_NO_WINDOW,
    )
    if pull_proc.returncode != 0:
        raise InstagramPublishError(f"git pull --rebase failed: {(pull_proc.stderr or pull_proc.stdout).strip()}")

    push_proc = subprocess.run(
        ["git", "push", "origin", "main"],
        cwd=reels_dir,
        capture_output=True,
        text=True,
        creationflags=_NO_WINDOW,
    )
    if push_proc.returncode != 0:
        raise InstagramPublishError(f"git push failed: {(push_proc.stderr or push_proc.stdout).strip()}")

    # Keep reels-media Release well under GitHub's 1,000-asset cap by deleting already-published assets
    try:
        cur_state = load_queue_state(reels_dir / "ig_queue_state.json")
        done_names = [i.get("filename") for i in cur_state.get("items", []) if i.get("status") in ("published", "posted") and i.get("filename")]
        for old_name in done_names[:-25]:
            subprocess.run(
                ["gh", "release", "delete-asset", release_tag, str(old_name), "-y", "-R", repo],
                cwd=reels_dir,
                capture_output=True,
                text=True,
                creationflags=_NO_WINDOW,
            )
    except Exception:
        pass

    return {"uploaded": uploaded, "committed": committed}


def get_account_info(config: InstagramConfig) -> dict[str, Any]:
    """Fetch basic Instagram Business account metadata to verify token & ID."""
    url = f"https://graph.facebook.com/{config.api_version}/{config.ig_user_id}"
    return _graph_request(
        "GET",
        url,
        params={
            "fields": "id,username,name,followers_count,media_count",
            "access_token": config.access_token,
        },
    )


def create_reels_container(
    config: InstagramConfig,
    *,
    caption: str = "",
    share_to_feed: bool = True,
    resumable: bool = True,
    video_url: str | None = None,
    thumb_offset_ms: int | None = None,
) -> str:
    """Create an Instagram Reels media container and return its creation_id."""
    url = f"https://graph.facebook.com/{config.api_version}/{config.ig_user_id}/media"
    params: dict[str, Any] = {
        "media_type": "REELS",
        "caption": caption,
        "share_to_feed": "true" if share_to_feed else "false",
        "access_token": config.access_token,
    }
    if resumable:
        params["upload_type"] = "resumable"
    elif video_url:
        params["video_url"] = video_url
    else:
        raise InstagramPublishError("Either resumable=True or video_url must be provided.")

    if thumb_offset_ms is not None:
        params["thumb_offset"] = str(thumb_offset_ms)

    payload = _graph_request("POST", url, params=params, data=b"")
    container_id = payload.get("id")
    if not container_id:
        raise InstagramPublishError(f"Unexpected container creation response: {payload}")
    return str(container_id)


def upload_local_video(config: InstagramConfig, container_id: str, video_path: Path) -> dict[str, Any]:
    """Upload a local MP4/MOV video binary to Meta's rupload endpoint."""
    if not video_path.exists():
        raise InstagramPublishError(f"Video file not found: {video_path}")

    file_size = video_path.stat().st_size
    if file_size <= 0:
        raise InstagramPublishError(f"Video file is empty: {video_path}")
    if file_size > 300 * 1024 * 1024:
        raise InstagramPublishError(f"Video exceeds Meta's 300 MB limit ({file_size / (1024 * 1024):.1f} MB).")

    url = f"https://rupload.facebook.com/ig-api-upload/{config.api_version}/{container_id}"
    video_bytes = video_path.read_bytes()
    return _graph_request(
        "POST",
        url,
        headers={
            "Authorization": f"OAuth {config.access_token}",
            "offset": "0",
            "file_size": str(file_size),
            "Content-Type": "application/octet-stream",
        },
        data=video_bytes,
        timeout=300,
    )


def wait_for_container(
    config: InstagramConfig,
    container_id: str,
    *,
    poll_interval: float = 5.0,
    max_wait_seconds: float = 300.0,
) -> dict[str, Any]:
    """Poll container processing status until Meta finishes encoding the Reel."""
    url = f"https://graph.facebook.com/{config.api_version}/{container_id}"
    deadline = time.monotonic() + max_wait_seconds

    while True:
        payload = _graph_request(
            "GET",
            url,
            params={"fields": "status_code,status", "access_token": config.access_token},
        )
        status_code = payload.get("status_code", "")
        if status_code == "FINISHED":
            return payload
        if status_code in ("ERROR", "EXPIRED"):
            raise InstagramPublishError(f"Container {container_id} failed: {payload}")
        if time.monotonic() >= deadline:
            raise InstagramPublishError(
                f"Timed out waiting for container {container_id} after {max_wait_seconds:.0f}s (last={payload})."
            )
        time.sleep(poll_interval)


def publish_container(config: InstagramConfig, container_id: str) -> str:
    """Publish a FINISHED Reels container and return the live Instagram media ID."""
    url = f"https://graph.facebook.com/{config.api_version}/{config.ig_user_id}/media_publish"
    payload = _graph_request(
        "POST",
        url,
        params={"creation_id": container_id, "access_token": config.access_token},
        data=b"",
    )
    media_id = payload.get("id")
    if not media_id:
        raise InstagramPublishError(f"Unexpected publish response: {payload}")
    return str(media_id)


def create_photo_container(
    config: InstagramConfig,
    *,
    image_url: str,
    caption: str = "",
) -> str:
    """Create an Instagram Feed Photo media container from a public/signed HTTPS image_url."""
    url = f"https://graph.facebook.com/{config.api_version}/{config.ig_user_id}/media"
    payload = _graph_request(
        "POST",
        url,
        params={
            "image_url": image_url,
            "caption": caption,
            "access_token": config.access_token,
        },
        data=b"",
    )
    container_id = payload.get("id")
    if not container_id:
        raise InstagramPublishError(f"Unexpected photo container response: {payload}")
    return str(container_id)


def publish_photo(
    image_path: Path,
    *,
    image_url: str | None = None,
    caption: str = "",
    caption_source: str = "manual",
    dry_run: bool = False,
    config: InstagramConfig | None = None,
) -> PublishResult:
    """Publish a single photo post to Instagram via Graph API image_url."""
    cfg = config or InstagramConfig.from_env()
    src = Path(image_path)

    if dry_run:
        info = get_account_info(cfg)
        return PublishResult(
            media_id=f"DRY_RUN:{info.get('username', cfg.ig_user_id)}",
            container_id="DRY_RUN",
            video_path=str(src),
            caption=caption,
            srt_path="",
            caption_source=caption_source,
            dry_run=True,
        )

    if not image_url:
        raise InstagramPublishError(
            f"Signed Release CDN image_url missing for photo '{src.name}'. Ensure it was synced to reels-media Release."
        )

    container_id = create_photo_container(cfg, image_url=image_url, caption=caption)
    wait_for_container(cfg, container_id, poll_interval=3.0, max_wait_seconds=120.0)
    media_id = publish_container(cfg, container_id)
    return PublishResult(
        media_id=media_id,
        container_id=container_id,
        video_path=str(src),
        caption=caption,
        srt_path="",
        caption_source=caption_source,
        dry_run=False,
    )


def publish_reel(
    video_path: Path,
    *,
    caption: str = "",
    srt_path: Path | None = None,
    caption_source: str = "manual",
    share_to_feed: bool = True,
    thumb_offset_ms: int | None = None,
    dry_run: bool = False,
    config: InstagramConfig | None = None,
    video_url: str | None = None,
) -> PublishResult:
    """Upload and publish a Reel to Instagram (via video_url when available, else rupload)."""
    cfg = config or InstagramConfig.from_env()
    src = Path(video_path)
    if not video_url and not src.exists():
        raise InstagramPublishError(f"Video file not found: {src}")

    resolved_srt = str(srt_path) if srt_path else ""

    if dry_run:
        info = get_account_info(cfg)
        return PublishResult(
            media_id=f"DRY_RUN:{info.get('username', cfg.ig_user_id)}",
            container_id="DRY_RUN",
            video_path=str(src),
            caption=caption,
            srt_path=resolved_srt,
            caption_source=caption_source,
            dry_run=True,
        )

    if video_url:
        container_id = create_reels_container(
            cfg,
            caption=caption,
            share_to_feed=share_to_feed,
            resumable=False,
            video_url=video_url,
            thumb_offset_ms=thumb_offset_ms,
        )
    else:
        container_id = create_reels_container(
            cfg,
            caption=caption,
            share_to_feed=share_to_feed,
            resumable=True,
            thumb_offset_ms=thumb_offset_ms,
        )
        upload_local_video(cfg, container_id, src)

    wait_for_container(cfg, container_id)
    media_id = publish_container(cfg, container_id)
    return PublishResult(
        media_id=media_id,
        container_id=container_id,
        video_path=str(src),
        caption=caption,
        srt_path=resolved_srt,
        caption_source=caption_source,
        dry_run=False,
    )


def load_published_log(log_path: Path = PUBLISHED_LOG_PATH) -> list[dict[str, Any]]:
    """Read the record of already-published Reels."""
    if not log_path.exists():
        return []
    try:
        data = json.loads(log_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def record_published_reel(
    result: PublishResult,
    *,
    log_path: Path = PUBLISHED_LOG_PATH,
    now_utc: datetime | None = None,
) -> None:
    """Persist a published Reel entry so queue automation never double-posts."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    ref = now_utc or datetime.now(timezone.utc)
    entries = load_published_log(log_path)
    entries.append(
        {
            "filename": Path(result.video_path).name,
            "srt_name": Path(result.srt_path).name if result.srt_path else "",
            "caption": result.caption,
            "tags": extract_hashtags(result.caption),
            "caption_source": result.caption_source,
            "media_id": result.media_id,
            "container_id": result.container_id,
            "published_at_utc": ref.isoformat(),
        }
    )
    log_path.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")


def _build_default_caption(video_path: Path) -> str:
    """Generate a clean fallback promotional caption when AI and queue are unavailable."""
    title = video_path.stem.replace("_", " ").replace("-", " ").title()
    return (
        f"{title} — built & shipped in code.\n\n"
        "Follow @howwebuild.co for daily builds, AI tools & software engineering demos.\n\n"
        "#softwareengineering #aidevelopment #buildinpublic #coding #techreels"
    )


def resolve_caption_for_reel(
    video_path: Path,
    *,
    explicit_caption: str = "",
    aiinst_config: AiinstConfig | None = None,
    export_dir: Path | None = None,
    reels_dir: Path = REELS_HOME,
) -> tuple[str, Path | None, str]:
    """Determine final caption and SRT path for a Reel (manual -> aiinst.dev -> fallback)."""
    srt_path = find_matching_srt(video_path, export_dir=export_dir, reels_dir=reels_dir)
    if explicit_caption.strip():
        return _clean_caption_text(explicit_caption), srt_path, "queue"

    transcript = parse_srt_to_transcript(srt_path) if srt_path else ""
    ai_caption = generate_caption_with_aiinst(video_path, transcript, aiinst_config=aiinst_config)
    if ai_caption:
        return ai_caption, srt_path, "aiinst"

    return _build_default_caption(video_path), srt_path, "fallback"


def load_queue_state(state_path: Path = QUEUE_STATE_PATH) -> dict[str, Any]:
    """Load the Instagram Reels approval queue state JSON."""
    default_state: dict[str, Any] = {
        "schedule_time_pkt": "19:00",
        "global_auto_post_pending": False,
        "auto_pick_daily": False,
        "auto_approve_picked": False,
        "videos_per_day": 1,
        "photos_per_day": 1,
        "daily_pick_limit": 15,
        "photo_daily_pick_limit": 50,
        "max_stacked_queue": 100,
        "max_stacked_photos": 200,
        "away_dates": [],
        "ignored_files": [],
        "items": [],
    }
    if not state_path.exists():
        return default_state
    try:
        data = json.loads(state_path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return default_state
        for key, val in default_state.items():
            data.setdefault(key, val)
        return data
    except json.JSONDecodeError:
        return default_state


def save_queue_state(state: dict[str, Any], state_path: Path = QUEUE_STATE_PATH) -> None:
    """Persist the Instagram Reels approval queue state JSON."""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def prepare_ig_queue(
    *,
    sync_from_export: bool = False,
    generate_captions: bool = True,
    export_dir: Path | None = None,
    reels_dir: Path = REELS_HOME,
    state_path: Path = QUEUE_STATE_PATH,
    log_path: Path = PUBLISHED_LOG_PATH,
    aiinst_config: AiinstConfig | None = None,
    only_filenames: set[str] | None = None,
    ordered_filenames: list[str] | None = None,
    auto_approve_picked: bool | None = None,
) -> dict[str, Any]:
    """Sync Export/ -> reels_dir, detect new Reels, and generate pending/auto_post AI captions."""
    if sync_from_export and export_dir is not None:
        sync_export_to_ig_reels(
            export_dir=export_dir,
            reels_dir=reels_dir,
            state_path=state_path,
            only_filenames=only_filenames,
        )

    reels_dir.mkdir(parents=True, exist_ok=True)
    state = load_queue_state(state_path)
    auto_approve = bool(state.get("auto_approve_picked")) if auto_approve_picked is None else auto_approve_picked
    published_by_name = {entry.get("filename"): entry for entry in load_published_log(log_path)}
    existing_by_name = {item.get("filename"): item for item in state["items"] if item.get("filename")}

    now_dt = datetime.now(timezone.utc)
    added_idx = 0

    local_videos: list[Path] = list(sorted(reels_dir.glob("*.mp4")))
    local_photos: list[Path] = (
        [p for p in sorted((reels_dir / "photos").iterdir()) if p.is_file() and is_photo_filename(p.name)]
        if (reels_dir / "photos").is_dir()
        else []
    )
    all_local_media = local_videos + local_photos

    if ordered_filenames:
        by_name = {p.name: p for p in all_local_media}
        ordered_paths = [by_name[Path(n).name] for n in ordered_filenames if Path(n).name in by_name]
        seen_ordered = {p.name for p in ordered_paths}
        candidate_media = ordered_paths + [p for p in all_local_media if p.name not in seen_ordered]
    else:
        candidate_media = list(all_local_media)
        candidate_media.sort(key=lambda p: (p.stat().st_mtime, p.name))

    for media in candidate_media:
        is_photo = is_photo_filename(media.name)
        rel_media_path = f"photos/{media.name}" if is_photo else media.name
        if media.name in existing_by_name:
            item = existing_by_name[media.name]
            item["media_type"] = "photo" if is_photo else "video"
            item["video_path"] = rel_media_path
            if is_photo:
                item["image_path"] = rel_media_path
            if item.get("srt_path"):
                item["srt_path"] = Path(item["srt_path"]).name
            continue
        if only_filenames is not None and media.name not in only_filenames:
            continue

        if media.name in published_by_name:
            pub = published_by_name[media.name]
            cap = pub.get("caption", "")
            state["items"].append(
                {
                    "filename": media.name,
                    "media_type": "photo" if is_photo else "video",
                    "video_path": rel_media_path,
                    **({"image_path": rel_media_path} if is_photo else {}),
                    "srt_path": Path(pub["srt_name"]).name if pub.get("srt_name") else "",
                    "caption": cap,
                    "tags": extract_hashtags(cap),
                    "caption_source": pub.get("caption_source", "manual"),
                    "status": "posted",
                    "picked_at_utc": pub.get("published_at_utc", now_dt.isoformat()),
                    "approved_at_utc": "",
                    "published_at_utc": pub.get("published_at_utc", ""),
                    "media_id": pub.get("media_id", ""),
                    "container_id": pub.get("container_id", ""),
                }
            )
            continue

        if generate_captions:
            caption, srt_path, caption_source = resolve_caption_for_reel(
                media,
                aiinst_config=aiinst_config,
                export_dir=export_dir,
                reels_dir=reels_dir,
            )
        else:
            srt_path = None if is_photo else find_matching_srt(media, export_dir=export_dir, reels_dir=reels_dir)
            caption = _build_default_caption(media)
            caption_source = "fallback"

        init_status = "auto_post" if auto_approve else "pending"
        approved_at = (now_dt + timedelta(seconds=added_idx)).isoformat() if auto_approve else ""
        picked_ts = (now_dt + timedelta(seconds=added_idx)).isoformat()
        added_idx += 1

        state["items"].append(
            {
                "filename": media.name,
                "media_type": "photo" if is_photo else "video",
                "video_path": rel_media_path,
                **({"image_path": rel_media_path} if is_photo else {}),
                "srt_path": srt_path.name if srt_path else "",
                "caption": caption,
                "tags": extract_hashtags(caption),
                "caption_source": caption_source,
                "status": init_status,
                "picked_at_utc": picked_ts,
                "approved_at_utc": approved_at,
                "published_at_utc": "",
                "media_id": "",
                "container_id": "",
            }
        )

    save_queue_state(state, state_path)
    return state


def update_queue_item(
    filename: str,
    *,
    status: str | None = None,
    caption: str | None = None,
    state_path: Path = QUEUE_STATE_PATH,
) -> dict[str, Any]:
    """Update a Reel's approval status or edited caption in ig_queue_state.json."""
    if status is not None and status not in VALID_STATUSES:
        raise InstagramPublishError(f"Invalid status '{status}'. Must be one of {VALID_STATUSES}.")
    state = load_queue_state(state_path)
    for item in state["items"]:
        if item.get("filename") == filename:
            if caption is not None:
                cleaned = _clean_caption_text(caption)
                item["caption"] = cleaned
                item["tags"] = extract_hashtags(cleaned)
                item["caption_source"] = "edited"
            if status is not None:
                item["status"] = status
                if status in ("approved", "auto_post"):
                    item["approved_at_utc"] = datetime.now(timezone.utc).isoformat()
            save_queue_state(state, state_path)
            return item
    raise InstagramPublishError(f"Reel '{filename}' not found in queue state.")


def is_unattended_day(state: dict[str, Any], *, now_utc: datetime | None = None) -> bool:
    """Return True if global auto-post is ON or today's PKT date is in away_dates."""
    if state.get("global_auto_post_pending"):
        return True
    ref = now_utc or datetime.now(timezone.utc)
    today_pkt = ref.astimezone(PKT_TZ).strftime("%Y-%m-%d")
    return today_pkt in (state.get("away_dates") or [])


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Prevent urllib from following 302 redirect so we can capture the signed CDN URL."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


def get_release_asset_cdn_url(filename: str) -> str | None:
    """Resolve a direct signed CDN URL for a private GitHub Release asset so Meta can pull via video_url."""
    repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    token = (os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or "").strip()
    tag = os.getenv("IG_RELEASE_TAG", DEFAULT_RELEASE_TAG).strip() or DEFAULT_RELEASE_TAG
    if not repo or not token:
        return None

    release_url = f"https://api.github.com/repos/{repo}/releases/tags/{urllib.parse.quote(tag)}"
    req = urllib.request.Request(
        release_url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "ig-autoposter",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            rel = json.loads(resp.read().decode("utf-8"))
        target_name = Path(filename).name
        asset = next((a for a in rel.get("assets", []) if a.get("name") == target_name), None)
        if not asset:
            return None
        if int(asset.get("size") or 0) > 295 * 1024 * 1024:
            return None

        opener = urllib.request.build_opener(_NoRedirectHandler())
        cdn_req = urllib.request.Request(
            asset["url"],
            headers={
                "Accept": "application/octet-stream",
                "Authorization": f"Bearer {token}",
                "User-Agent": "ig-autoposter",
            },
        )
        try:
            opener.open(cdn_req, timeout=30)
        except urllib.error.HTTPError as redir:
            if redir.code in (301, 302, 303, 307, 308):
                loc = redir.headers.get("Location")
                if loc:
                    return loc
    except Exception:
        return None
    return None


def ensure_reel_video_local(filename: str, reels_dir: Path = REELS_HOME) -> Path:
    """Return local video path, downloading from GitHub Release 'reels-media' if running in Actions."""
    local_path = reels_dir / Path(filename).name
    if local_path.exists():
        return local_path

    repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    token = (os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or "").strip()
    tag = os.getenv("IG_RELEASE_TAG", DEFAULT_RELEASE_TAG).strip() or DEFAULT_RELEASE_TAG
    if not repo or not token:
        return local_path

    release_url = f"https://api.github.com/repos/{repo}/releases/tags/{urllib.parse.quote(tag)}"
    req = urllib.request.Request(
        release_url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "ig-autoposter",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            rel = json.loads(resp.read().decode("utf-8"))
        asset = next((a for a in rel.get("assets", []) if a.get("name") == local_path.name), None)
        if not asset:
            return local_path
        dl_req = urllib.request.Request(
            asset["url"],
            headers={
                "Accept": "application/octet-stream",
                "Authorization": f"Bearer {token}",
                "User-Agent": "ig-autoposter",
            },
        )
        with urllib.request.urlopen(dl_req, timeout=300) as dl_resp, local_path.open("wb") as out:
            while chunk := dl_resp.read(1024 * 256):
                out.write(chunk)
    except Exception:
        pass
    return local_path


def has_posted_today_pkt(
    log_path: Path = PUBLISHED_LOG_PATH,
    *,
    state: dict[str, Any] | None = None,
    now_utc: datetime | None = None,
) -> bool:
    """Return True if a Reel was already uploaded/published today in Asia/Karachi (PKT)."""
    ref = now_utc or datetime.now(timezone.utc)
    today_pkt = ref.astimezone(PKT_TZ).strftime("%Y-%m-%d")

    def _is_today(ts: str) -> bool:
        if not ts:
            return False
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            return dt.astimezone(PKT_TZ).strftime("%Y-%m-%d") == today_pkt
        except ValueError:
            return False

    for entry in load_published_log(log_path):
        if _is_today(entry.get("published_at_utc", "")):
            return True

    if state:
        for item in state.get("items", []):
            if item.get("status") in ("uploaded", "published", "posted"):
                if _is_today(item.get("uploaded_at_utc") or item.get("published_at_utc", "")):
                    return True
    return False


def select_due_items_today(
    state: dict[str, Any],
    *,
    reels_dir: Path = REELS_HOME,
    now_utc: datetime | None = None,
    target_filename: str = "",
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Select all due IG videos + photos sequentially (explicit targets, date-pinned batches, or daily N/day quotas)."""
    ref = now_utc or datetime.now(timezone.utc)
    ref_pkt = ref.astimezone(PKT_TZ)
    today_pkt = ref_pkt.strftime("%Y-%m-%d")
    now_mins = ref_pkt.hour * 60 + ref_pkt.minute
    unattended = is_unattended_day(state, now_utc=ref)
    has_gh_release = bool(os.getenv("GITHUB_REPOSITORY") and (os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")))

    def _is_available(item: dict[str, Any]) -> bool:
        if has_gh_release:
            return True
        rel = item.get("image_path") or item.get("video_path") or item["filename"]
        p1 = reels_dir / rel
        p2 = reels_dir / Path(rel).name
        return p1.exists() or p2.exists()

    def _parse_hhmm_mins(raw: Any, fallback: str = "19:00") -> int:
        s = str(raw or "").strip() or fallback
        m = re.match(r"^([01]\d|2[0-3]):([0-5]\d)$", s)
        if not m:
            s = fallback
            m = re.match(r"^([01]\d|2[0-3]):([0-5]\d)$", s)
        return (int(m.group(1)) * 60 + int(m.group(2))) if m else 19 * 60

    items = state.get("items", [])

    if target_filename.strip():
        requested = [t.strip() for t in target_filename.split(",") if t.strip()]
        by_name = {item.get("filename"): item for item in items if item.get("filename")}
        out: list[dict[str, Any]] = []
        for req_name in requested:
            it = by_name.get(req_name)
            if not it or it.get("status") in ("uploading", "uploaded", "published", "posted"):
                continue
            if _is_available(it):
                out.append(it)
        return out

    default_time = str(state.get("schedule_time_pkt") or "19:00")
    pinned_due: list[tuple[int, str, int, dict[str, Any]]] = []
    for idx, item in enumerate(items):
        status = item.get("status", "pending")
        if status in ("uploading", "uploaded", "published", "posted", "rejected"):
            continue
        if item.get("scheduled_date_pkt") != today_pkt:
            continue
        if status not in ("approved", "auto_post") and not (status == "pending" and unattended):
            continue
        if not _is_available(item):
            continue
        due_mins = _parse_hhmm_mins(item.get("scheduled_time_pkt"), default_time)
        delta = (now_mins - due_mins) % 1440
        if dry_run or (now_mins >= due_mins and delta <= 180):
            seq = int(item.get("sequence_order") or idx + 1)
            sort_ts = item.get("approved_at_utc") or item.get("picked_at_utc") or ""
            pinned_due.append((seq, sort_ts, idx, item))

    pinned_due.sort(key=lambda t: (t[0], t[1], t[2]))
    selected: list[dict[str, Any]] = [t[3] for t in pinned_due]
    selected_names = {i.get("filename") for i in selected}

    default_mins = _parse_hhmm_mins(default_time, "19:00")
    in_regular_window = dry_run or (now_mins >= default_mins and ((now_mins - default_mins) % 1440) <= 180)
    if in_regular_window:
        def _posted_regular_today(it: dict[str, Any]) -> bool:
            if it.get("scheduled_date_pkt"):
                return False
            if it.get("status") not in ("uploaded", "published", "posted"):
                return False
            ts = it.get("uploaded_at_utc") or it.get("published_at_utc") or ""
            if not ts:
                return False
            try:
                dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                return dt.astimezone(PKT_TZ).strftime("%Y-%m-%d") == today_pkt
            except ValueError:
                return False

        videos_per_day = max(1, min(10, int(state.get("videos_per_day") or 1)))
        photos_raw = state.get("photos_per_day")
        photos_per_day = max(0, min(25, int(photos_raw) if photos_raw is not None else 1))

        posted_reg_videos = sum(1 for it in items if not is_photo_item(it) and _posted_regular_today(it))
        posted_reg_photos = sum(1 for it in items if is_photo_item(it) and _posted_regular_today(it))

        rem_videos = max(0, videos_per_day - posted_reg_videos)
        rem_photos = max(0, photos_per_day - posted_reg_photos)

        def _eligible_regular(is_photo_target: bool) -> list[dict[str, Any]]:
            explicit_cands: list[tuple[str, int, dict[str, Any]]] = []
            pending_cands: list[tuple[str, int, dict[str, Any]]] = []
            for idx, item in enumerate(items):
                if item.get("filename") in selected_names or item.get("scheduled_date_pkt"):
                    continue
                if is_photo_item(item) != is_photo_target:
                    continue
                status = item.get("status", "pending")
                if status in ("uploading", "uploaded", "published", "posted", "rejected"):
                    continue
                if not _is_available(item):
                    continue
                if status in ("approved", "auto_post"):
                    sort_key = item.get("approved_at_utc") or item.get("picked_at_utc") or ""
                    explicit_cands.append((sort_key, idx, item))
                elif status == "pending" and unattended:
                    sort_key = item.get("picked_at_utc") or ""
                    pending_cands.append((sort_key, idx, item))
            explicit_cands.sort(key=lambda t: (t[0], t[1]))
            pending_cands.sort(key=lambda t: (t[0], t[1]))
            return [t[2] for t in explicit_cands] + [t[2] for t in pending_cands]

        if rem_videos > 0:
            selected.extend(_eligible_regular(False)[:rem_videos])
        if rem_photos > 0:
            selected.extend(_eligible_regular(True)[:rem_photos])

    return selected


def select_next_publishable_item(
    state: dict[str, Any],
    *,
    reels_dir: Path = REELS_HOME,
    now_utc: datetime | None = None,
    target_filename: str = "",
) -> dict[str, Any] | None:
    """Compatibility helper returning the first due item from select_due_items_today."""
    due = select_due_items_today(
        state,
        reels_dir=reels_dir,
        now_utc=now_utc,
        target_filename=target_filename,
        dry_run=True,
    )
    return due[0] if due else None


def _git_push_state_update(reels_dir: Path, message: str) -> None:
    """Commit and push ig_queue_state.json mid-run in GitHub Actions so PWA sees 'uploading' live."""
    if not os.getenv("GITHUB_ACTIONS") or not (reels_dir / ".git").exists():
        return
    subprocess.run(["git", "config", "user.name", "github-actions[bot]"], cwd=reels_dir, capture_output=True)
    subprocess.run(["git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"], cwd=reels_dir, capture_output=True)
    subprocess.run(["git", "add", "ig_queue_state.json"], cwd=reels_dir, capture_output=True)
    c = subprocess.run(["git", "commit", "-m", message], cwd=reels_dir, capture_output=True, text=True)
    if c.returncode == 0:
        subprocess.run(["git", "pull", "--rebase", "--autostash", "origin", "main"], cwd=reels_dir, capture_output=True)
        subprocess.run(["git", "push", "origin", "main"], cwd=reels_dir, capture_output=True)


def publish_due_from_queue(
    *,
    dry_run: bool = False,
    sync_from_export: bool = False,
    export_dir: Path | None = None,
    reels_dir: Path = REELS_HOME,
    state_path: Path = QUEUE_STATE_PATH,
    log_path: Path = PUBLISHED_LOG_PATH,
    config: InstagramConfig | None = None,
    aiinst_config: AiinstConfig | None = None,
    now_utc: datetime | None = None,
    target_filename: str = "",
) -> list[PublishResult]:
    """Sync new media, select all due Videos + Photos for this slot, and publish sequentially."""
    state = prepare_ig_queue(
        sync_from_export=sync_from_export,
        generate_captions=True,
        export_dir=export_dir,
        reels_dir=reels_dir,
        state_path=state_path,
        log_path=log_path,
        aiinst_config=aiinst_config,
    )

    due_items = select_due_items_today(
        state,
        reels_dir=reels_dir,
        now_utc=now_utc,
        target_filename=target_filename,
        dry_run=dry_run,
    )
    if not due_items:
        return []

    results: list[PublishResult] = []
    for idx, item in enumerate(due_items):
        if idx > 0 and not dry_run:
            time.sleep(4.0)

        photo_mode = is_photo_item(item)
        asset_name = Path(item.get("image_path") or item.get("video_path") or item["filename"]).name
        caption = item.get("caption") or _build_default_caption(reels_dir / asset_name)
        caption_source = item.get("caption_source", "aiinst")

        if not dry_run:
            item["status"] = "uploading"
            item["last_error"] = ""
            save_queue_state(state, state_path)
            _git_push_state_update(reels_dir, f"chore(ig): uploading {item['filename']} [skip ci]")

        optimized_temp = False
        media_local_path = reels_dir / (f"photos/{asset_name}" if photo_mode else asset_name)
        if photo_mode:
            photo_url = None if dry_run else get_release_asset_cdn_url(asset_name)
            try:
                result = publish_photo(
                    media_local_path,
                    image_url=photo_url,
                    caption=caption,
                    caption_source=caption_source,
                    dry_run=dry_run,
                    config=config,
                )
            except Exception as exc:
                if not dry_run:
                    item["status"] = "upload_failed"
                    item["last_error"] = str(exc)[:300]
                    save_queue_state(state, state_path)
                raise
        else:
            video_url = None if dry_run else get_release_asset_cdn_url(asset_name)
            raw_video_path = media_local_path if video_url else ensure_reel_video_local(asset_name, reels_dir=reels_dir)
            video_path = raw_video_path
            if not dry_run and not video_url and raw_video_path.exists():
                video_path, optimized_temp = prepare_web_optimized_mp4(raw_video_path, max_mb=240.0)
            raw_srt = item.get("srt_path", "")
            srt_path = (reels_dir / Path(raw_srt).name) if raw_srt else None

            try:
                result = publish_reel(
                    video_path,
                    caption=caption,
                    srt_path=srt_path,
                    caption_source=caption_source,
                    dry_run=dry_run,
                    config=config,
                    video_url=video_url,
                )
            except Exception as exc:
                if not dry_run:
                    item["status"] = "upload_failed"
                    item["last_error"] = str(exc)[:300]
                    save_queue_state(state, state_path)
                if optimized_temp:
                    shutil.rmtree(video_path.parent, ignore_errors=True)
                raise
            if not dry_run and optimized_temp:
                shutil.rmtree(video_path.parent, ignore_errors=True)

        if not dry_run:
            ref_now = datetime.now(timezone.utc)
            item["status"] = "uploaded"
            item["media_id"] = result.media_id
            item["container_id"] = result.container_id
            item["uploaded_at_utc"] = ref_now.isoformat()
            item["last_error"] = ""

            if item.get("cross_post_fb"):
                try:
                    if photo_mode:
                        from fb_autoposter import publish_fb_photo_or_text

                        img_for_fb = media_local_path if media_local_path.exists() else None
                        fb_res = publish_fb_photo_or_text(caption=caption, image_path=img_for_fb, config=config)
                    else:
                        from fb_autoposter import publish_fb_reel

                        v_url = get_release_asset_cdn_url(asset_name)
                        fb_res = publish_fb_reel(
                            caption=caption,
                            video_path=media_local_path if not v_url else None,
                            video_url=v_url,
                            config=config,
                        )
                    item["fb_post_id"] = fb_res.post_id
                    item["fb_cross_post_error"] = ""
                except Exception as fb_exc:
                    item["fb_cross_post_error"] = str(fb_exc)[:250]

            save_queue_state(state, state_path)
            record_published_reel(result, log_path=log_path, now_utc=ref_now)

        results.append(result)

    return results


def publish_next_from_queue(
    *,
    dry_run: bool = False,
    sync_from_export: bool = False,
    export_dir: Path | None = None,
    reels_dir: Path = REELS_HOME,
    state_path: Path = QUEUE_STATE_PATH,
    log_path: Path = PUBLISHED_LOG_PATH,
    config: InstagramConfig | None = None,
    aiinst_config: AiinstConfig | None = None,
    now_utc: datetime | None = None,
    target_filename: str = "",
) -> PublishResult | None:
    """Publish due IG item(s) and return the first PublishResult (or None if nothing is due)."""
    results = publish_due_from_queue(
        dry_run=dry_run,
        sync_from_export=sync_from_export,
        export_dir=export_dir,
        reels_dir=reels_dir,
        state_path=state_path,
        log_path=log_path,
        config=config,
        aiinst_config=aiinst_config,
        now_utc=now_utc,
        target_filename=target_filename,
    )
    return results[0] if results else None


if __name__ == "__main__":
    dry = os.getenv("DRY_RUN", "false").lower() == "true"
    target = os.getenv("TARGET_FILENAME", "").strip()
    if os.getenv("GITHUB_EVENT_NAME") == "schedule" and not dry and not target:
        cur_state = load_queue_state()
        ok_win, win_msg = is_within_schedule_window_pkt(cur_state.get("schedule_time_pkt"), default_hhmm="19:00", window_minutes=180)
        if not ok_win:
            print(win_msg)
            raise SystemExit(0)
    results = publish_due_from_queue(dry_run=dry, target_filename=target)
    if not results:
        print("No approved/auto-post Videos or Photos ready for this slot. Pending items wait for approval.")
    else:
        for res in results:
            print(f"{'DRY RUN OK' if res.dry_run else 'PUBLISHED'}: {Path(res.video_path).name} -> {res.media_id}")
