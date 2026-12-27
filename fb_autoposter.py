"""Self-contained Facebook Page Auto-Post generator, Pillow card renderer & Graph API publisher."""

from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import re
import sys
import textwrap
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ig_autoposter import (
    AiinstConfig,
    InstagramConfig,
    InstagramPublishError,
    PKT_TZ,
    _clean_caption_text,
    _extract_aiinst_text,
    _graph_request,
    extract_hashtags,
    find_matching_srt,
    is_within_schedule_window_pkt,
    parse_srt_to_transcript,
)

REELS_HOME = Path(__file__).resolve().parent
FB_POSTS_DIR = REELS_HOME / "fb_posts"
FB_QUEUE_STATE_PATH = REELS_HOME / "fb_queue_state.json"
FB_HISTORY_PATH = REELS_HOME / "fb_published_history.json"
VALID_FB_STATUSES = ("pending", "approved", "auto_post", "uploading", "uploaded", "upload_failed", "published", "rejected")

TOPIC_ROTATION = [
    "AI Workflow Automation: how solo developers ship faster with custom Python & AI agents",
    "Zero-Knowledge Privacy & Security in modern messaging and web apps",
    "Developer Productivity Tip: automating repetitive daily tasks instead of doing them manually",
    "Building Full-Stack AI Products in Public: architecture lessons & real trade-offs",
    "Cloud vs Local Execution: designing hybrid automation with GitHub Actions & mobile PWAs",
    "Behind the Stack: turning side-project ideas into daily tools",
]


@dataclass
class FacebookPublishResult:
    """Outcome of publishing a Facebook Page post or Reel."""

    post_id: str
    post_type: str
    caption: str
    image_path: str = ""
    dry_run: bool = False


def load_fb_queue_state(state_path: Path = FB_QUEUE_STATE_PATH) -> dict[str, Any]:
    """Load Facebook Page queue state JSON."""
    default_state: dict[str, Any] = {
        "schedule_time_pkt": "19:00",
        "global_auto_post_pending": False,
        "auto_generate_daily": True,
        "away_dates": [],
        "items": [],
    }
    if not state_path.exists():
        return default_state
    try:
        data = json.loads(state_path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return default_state
        for k, v in default_state.items():
            data.setdefault(k, v)
        return data
    except json.JSONDecodeError:
        return default_state


def save_fb_queue_state(state: dict[str, Any], state_path: Path = FB_QUEUE_STATE_PATH) -> None:
    """Persist Facebook Page queue state JSON."""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_fb_history(history_path: Path = FB_HISTORY_PATH) -> list[dict[str, Any]]:
    """Read confirmed published Facebook Page posts history."""
    if not history_path.exists():
        return []
    try:
        data = json.loads(history_path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def get_page_access_token(user_token: str, page_id: str, api_version: str = "v27.0") -> str:
    """Exchange a User Token with pages_manage_posts for the target Facebook Page Access Token."""
    if not page_id:
        raise InstagramPublishError("IG_PAGE_ID is missing. Set it in .env or GitHub Secrets.")
    url = f"https://graph.facebook.com/{api_version}/{page_id}"
    data = _graph_request(
        "GET",
        url,
        params={"fields": "id,name,access_token", "access_token": user_token},
    )
    page_tok = data.get("access_token")
    if not page_tok:
        raise InstagramPublishError(f"Could not obtain Page access_token for page {page_id}: {data}")
    return str(page_tok)


def _resolve_fb_aiinst_config(override: AiinstConfig | None = None) -> AiinstConfig | None:
    """Resolve optional dedicated Facebook AIINST config or fall back to default AIINST_* env."""
    if override is not None:
        return override
    fb_instance = os.getenv("AIINST_FB_INSTANCE_ID", "").strip()
    fb_key = os.getenv("AIINST_FB_API_KEY", "").strip()
    fb_url = os.getenv("AIINST_FB_API_URL", "").strip() or os.getenv("AIINST_API_URL", "").strip()
    if fb_instance and (fb_key or os.getenv("AIINST_API_KEY", "").strip()):
        return AiinstConfig(
            api_url=fb_url or "https://aiinst-backend.onrender.com/api/v1/compute/stream",
            instance_id=fb_instance,
            api_key=fb_key or os.getenv("AIINST_API_KEY", "").strip(),
        )
    return AiinstConfig.from_env()


def _is_aiinst_refusal(text: str) -> bool:
    """Detect website-chatbot or filter refusals so they never leak into social copy."""
    low = (text or "").strip().lower()
    return any(
        phrase in low
        for phrase in (
            "i do not have that information",
            "listed on our website",
            "not listed on our website",
            "cannot answer questions outside",
            "[system:",
            "the ai model refused",
            "safety/repetition filter",
        )
    )


def _truncate_words(text: str, limit: int) -> str:
    """Truncate text on word boundaries without leaving half-cut words."""
    clean = re.sub(r"\s+", " ", (text or "").replace("\u2019", "'").replace("\u2018", "'")).strip()
    if len(clean) <= limit:
        return clean
    cut = clean[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return (cut + "...") if cut else clean[:limit]


def _derive_card_fields_from_caption(caption: str, topic: str) -> dict[str, Any]:
    """Build punchy card headline, subheadline & 3 non-duplicate bullets from AI-generated caption text."""
    prose = re.sub(r"#[A-Za-z0-9_]+", "", caption).replace("\u2019", "'").replace("\u2018", "'").strip()
    lines = [re.sub(r"\s+", " ", ln).strip(" -*\u2022") for ln in prose.splitlines() if ln.strip()]
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", " ".join(lines)) if s.strip()]

    def _ascii_clean(s: str) -> str:
        return re.sub(r"[^\w\s.,:;!?\-'&+/()]+", "", s).strip()

    raw_hook = (lines[0] if lines else topic).strip()
    headline = _ascii_clean(raw_hook).strip(" .!?")
    if len(headline) < 8:
        headline = re.split(r"[:\-–]", topic)[0].strip() or "Build Smarter With AI"
    words = headline.split()
    if len(words) > 9:
        headline = " ".join(words[:8])

    subheadline = ""
    if len(sentences) >= 2:
        subheadline = _truncate_words(_ascii_clean(sentences[1]), 108)
    if not subheadline:
        subheadline = _truncate_words(topic, 108)

    bullets: list[str] = []
    # Start after subheadline (index 2) so Bullet #1 does not duplicate the subheadline!
    for s in sentences[2:]:
        clean_s = _ascii_clean(s)
        low_s = clean_s.lower()
        if (
            clean_s
            and not clean_s.endswith("?")
            and low_s != headline.lower()
            and not low_s.startswith(("follow for", "link in bio", "drop a comment"))
        ):
            bullets.append(_truncate_words(clean_s, 86))
        if len(bullets) >= 3:
            break
    defaults = [
        "Eliminate manual steps with smart automation",
        "Approve or schedule cleanly from mobile PWA",
        "Run reliably in the cloud 24/7",
    ]
    while len(bullets) < 3:
        bullets.append(defaults[len(bullets)])

    cat = "AI & Builds"
    low_t = topic.lower()
    if "security" in low_t or "privacy" in low_t or "zero-knowledge" in low_t:
        cat = "Security"
    elif "workflow" in low_t or "automation" in low_t:
        cat = "Automation"
    elif "productivity" in low_t or "dev" in low_t:
        cat = "Dev Tips"

    return {
        "category": cat,
        "headline": _truncate_words(headline, 84),
        "subheadline": subheadline,
        "bullets": bullets[:3],
    }


def _craft_visual_scene_prompt(
    raw_hint: str,
    headline: str,
    subheadline: str,
    category: str,
    *,
    api_key: str | None = None,
) -> str:
    """Turn post copy + Reel story into a high-craft cinematic visual scene (text rendered cleanly via Pillow overlay)."""
    tok = (api_key if api_key is not None else os.getenv("POLLINATIONS_API_KEY", "")).strip()
    if tok:
        system_msg = (
            "Create ONE vivid 35-word visual scene prompt for a high-craft editorial technology photograph or cinematic 3D render "
            "illustrating the core story of the headline and topic. Compose the hero subject cleanly in the upper 60% of the frame "
            "with a dark, atmospheric, uncluttered lower third. "
            "STRICTLY FORBIDDEN: red/green cubes, two floating boxes, bar charts, chemistry flasks, or ANY embedded text, letters, words, or labels. "
            "Use realistic editorial scenes, architectural blueprints, glass sketchboards, precision hardware, warm amber & cool cyan studio lighting. Output ONLY the prompt."
        )
        user_msg = (
            f"User/Reel Context: {(raw_hint or 'AUTO')[:420]}\n"
            f"Headline: {headline}\n"
            f"Subheadline: {subheadline}\n"
            f"Category: {category}"
        )
        payload = json.dumps(
            {
                "model": "openai/gpt-5.4-nano",
                "messages": [
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": user_msg},
                ],
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://gen.pollinations.ai/v1/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {tok}",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (HowWeBuild-Autoposter)",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            content = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            content = re.sub(r"\s+", " ", content).strip('"\' ')
            if len(content) >= 20 and not _is_aiinst_refusal(content):
                return f"{_truncate_words(content, 320)}, photorealistic editorial lighting, zero text or letters in image"
        except Exception:
            pass

    focus = headline or raw_hint
    return (
        f"High-craft editorial technology photography depicting '{focus}': {subheadline}. "
        "Architect inspecting an illuminated glass wireframe blueprint on a dark studio desk with warm amber & cool cyan rim light, shallow depth of field, zero text"
    )[:360]


def _generate_fb_copy_with_aiinst(
    topic_hint: str = "",
    *,
    recent_headlines: list[str] | None = None,
    aiinst_config: AiinstConfig | None = None,
) -> dict[str, Any]:
    """Ask aiinst.dev to write a structured Facebook Page post (autonomous topic or user-context enrichment)."""
    has_dedicated_fb = bool(os.getenv("AIINST_FB_INSTANCE_ID", "").strip()) or aiinst_config is not None
    cfg = _resolve_fb_aiinst_config(aiinst_config)
    raw_hint = topic_hint.strip()
    topic = raw_hint or TOPIC_ROTATION[int(datetime.now(PKT_TZ).strftime("%j")) % len(TOPIC_ROTATION)]
    avoid_str = "; ".join((recent_headlines or [])[:8]) or "None yet"

    fallback = {
        "category": "Problem -> App",
        "headline": "We See Problems We Build Solutions",
        "subheadline": "Turning everyday bottlenecks into practical AI and software tools.",
        "bullets": [
            "Spot real friction that slows people or teams down",
            "Design focused applications and automation using AI and code",
            "Launch simple, useful products anyone can use daily",
        ],
        "caption": (
            f"{topic}\n\n"
            "Here is what we are building: our mission is simple: turn everyday problems into useful technology.\n\n"
            "What everyday problem do you wish someone built an app for? Tell us below!\n\n"
            "#BuildInPublic #AIAutomation #SoftwareEngineering #BuildInPublic #ProblemSolving #TechSolutions"
        ),
    }

    if cfg is None:
        return fallback

    if has_dedicated_fb:
        seed = datetime.now(PKT_TZ).strftime("%Y-%m-%d %H:%M:%S")
        if raw_hint:
            prompt = (
                f"Topic: {raw_hint}\n"
                f"Enrich and polish this idea for How We Build. Avoid repeating: {avoid_str}"
            )
        else:
            prompt = (
                f"Topic: AUTO\n"
                f"Seed: {seed}\n"
                f"Avoid repeating: {avoid_str}"
            )
    else:
        prompt = (
            "Account: @howwebuild.co (How We Build — software engineering, AI tools & automation)\n"
            "Spoken SRT transcript:\n"
            f"{topic}. Key takeaways for developers and builders: how clean automation eliminates manual repetition, "
            "speeds up product delivery, and runs reliably with smart human review.\n\n"
            "Write an engaging, crisp social post caption with a strong hook on line 1, short scannable sentences, "
            "a question CTA for comments (avoid saying 'link in bio' since this is for our Facebook Page), "
            "and 5-7 relevant #hashtags."
        )
    body = json.dumps({"message": prompt, "session_id": f"fb-{uuid.uuid4().hex[:8]}"}).encode("utf-8")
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
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
        try:
            outer = json.loads(raw)
            text = _extract_aiinst_text(outer)
        except json.JSONDecodeError:
            text = raw
        if _is_aiinst_refusal(text):
            if raw_hint:
                raise InstagramPublishError(
                    "AI prompt enricher refused this input due to content safety filters. Please try a cleaner topic."
                )
            return fallback
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            blob = match.group(0)
            parsed: Any = None
            try:
                parsed = json.loads(blob)
            except json.JSONDecodeError:
                try:
                    parsed = ast.literal_eval(blob)
                except (SyntaxError, ValueError):
                    parsed = None
            if isinstance(parsed, dict) and parsed.get("caption") and parsed.get("headline"):
                bullets = parsed.get("bullets")
                if not isinstance(bullets, list) or not bullets:
                    bullets = fallback["bullets"]
                headline = _truncate_words(str(parsed["headline"]), 84)
                subheadline = _truncate_words(str(parsed.get("subheadline") or fallback["subheadline"]), 110)
                category = str(parsed.get("category") or "Build In Public")[:32]
                img_prompt = str(parsed.get("image_prompt") or "").strip() or _craft_visual_scene_prompt(
                    raw_hint, headline, subheadline, category
                )
                return {
                    "category": category,
                    "headline": headline,
                    "subheadline": subheadline,
                    "bullets": [_truncate_words(str(b), 88) for b in bullets[:3]],
                    "caption": _clean_caption_text(str(parsed["caption"])),
                    "image_prompt": img_prompt[:440],
                }
        if text and len(text.strip()) >= 25:
            cleaned = _clean_caption_text(text)
            card_fields = _derive_card_fields_from_caption(cleaned, topic)
            return {
                **card_fields,
                "caption": cleaned,
                "image_prompt": _craft_visual_scene_prompt(
                    raw_hint, card_fields["headline"], card_fields["subheadline"], card_fields["category"]
                ),
            }
    except InstagramPublishError:
        raise
    except Exception:
        pass
    if raw_hint:
        return {
            **fallback,
            "headline": _truncate_words(raw_hint, 64),
            "image_prompt": (
                f"Photorealistic editorial visual representing {_truncate_words(raw_hint, 160)}. "
                "Cinematic lighting, sharp detail, high contrast, no text"
            ),
        }
    return {
        **fallback,
        "image_prompt": (
            "Editorial photography of a software builder at a minimalist modern workstation solving real engineering problems with AI, "
            "warm ambient light and cool screen glow, crisp 8k, no text"
        ),
    }


def _load_font(size: int, bold: bool = False) -> Any:
    """Load a clean sans-serif TrueType font across Windows & Ubuntu runners."""
    from PIL import ImageFont

    candidates = (
        [
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def render_branded_post_image(
    out_path: Path,
    *,
    category: str,
    headline: str,
    subheadline: str,
    bullets: list[str],
) -> Path:
    """Render a crisp 1080x1080 branded dark-tech Facebook card PNG via Pillow."""
    from PIL import Image, ImageDraw

    W, H = 1080, 1080
    cat_low = category.lower()
    if any(k in cat_low for k in ("launch", "product", "demo", "solution")):
        accent_top, accent_bot = (16, 185, 129, 55), (56, 189, 248, 38)
        badge_fill, badge_bd, badge_fg = (16, 185, 129, 45), (52, 211, 153, 145), (167, 243, 208)
        num_fill = (16, 185, 129, 225)
    elif any(k in cat_low for k in ("behind", "build", "architecture", "dev")):
        accent_top, accent_bot = (139, 92, 246, 55), (236, 72, 153, 35)
        badge_fill, badge_bd, badge_fg = (139, 92, 246, 45), (167, 139, 250, 145), (221, 214, 254)
        num_fill = (139, 92, 246, 225)
    elif any(k in cat_low for k in ("tip", "insight", "speed", "idea")):
        accent_top, accent_bot = (245, 158, 11, 50), (99, 102, 241, 42)
        badge_fill, badge_bd, badge_fg = (245, 158, 11, 40), (251, 191, 36, 140), (253, 230, 138)
        num_fill = (245, 158, 11, 225)
    else:
        accent_top, accent_bot = (59, 130, 246, 55), (16, 185, 129, 38)
        badge_fill, badge_bd, badge_fg = (16, 185, 129, 40), (52, 211, 153, 130), (167, 243, 208)
        num_fill = (99, 102, 241, 220)

    img = Image.new("RGB", (W, H), (7, 11, 22))
    draw = ImageDraw.Draw(img, "RGBA")

    # Subtle ambient radial accents
    draw.ellipse([620, -140, 1220, 460], fill=accent_top)
    draw.ellipse([-160, 620, 480, 1220], fill=accent_bot)

    # Outer card container
    draw.rounded_rectangle([54, 54, W - 54, H - 54], radius=36, fill=(14, 21, 38, 240), outline=(255, 255, 255, 28), width=2)

    font_tag = _load_font(26, bold=True)
    font_h1 = _load_font(58, bold=True)
    font_sub = _load_font(31, bold=False)
    font_bul = _load_font(28, bold=False)
    font_foot = _load_font(24, bold=True)

    # Top brand & category pills
    draw.rounded_rectangle([96, 98, 410, 152], radius=27, fill=(59, 130, 246, 45), outline=(96, 165, 250, 140), width=2)
    draw.text((122, 110), os.getenv("BRAND_NAME", "HOW WE BUILD").upper()[:16], fill=(191, 219, 254), font=font_tag)

    cat_text = category.upper()
    draw.rounded_rectangle([W - 390, 98, W - 96, 152], radius=27, fill=badge_fill, outline=badge_bd, width=2)
    draw.text((W - 365, 110), cat_text[:18], fill=badge_fg, font=font_tag)

    # Headline
    y = 200
    for line in textwrap.wrap(headline, width=24)[:3]:
        draw.text((96, y), line, fill=(248, 250, 252), font=font_h1)
        y += 72

    # Subheadline
    y += 18
    for line in textwrap.wrap(subheadline, width=44)[:2]:
        draw.text((96, y), line, fill=(148, 163, 184), font=font_sub)
        y += 42

    # Bullet takeaway cards
    y = max(y + 38, 520)
    for idx, b in enumerate(bullets[:3], start=1):
        box_h = 104
        draw.rounded_rectangle([96, y, W - 96, y + box_h], radius=20, fill=(9, 14, 28, 235), outline=(99, 102, 241, 75), width=2)
        draw.rounded_rectangle([120, y + 26, 172, y + 78], radius=14, fill=num_fill)
        draw.text((137, y + 36), str(idx), fill=(255, 255, 255), font=font_tag)
        wrapped = textwrap.wrap(b, width=44)[:2]
        ty = y + (36 if len(wrapped) == 1 else 20)
        for wl in wrapped:
            draw.text((196, ty), wl, fill=(226, 232, 240), font=font_bul)
            ty += 34
        y += box_h + 18

    # Footer bar
    draw.line([(96, H - 140), (W - 96, H - 140)], fill=(255, 255, 255, 26), width=2)
    draw.text((96, H - 112), f"{os.getenv('BRAND_HANDLE', '@yourbrand')}  •  {os.getenv('BRAND_TAGLINE', 'Practical AI, code & automation.')}", fill=(125, 211, 252), font=font_foot)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, format="PNG", optimize=True)
    return out_path


def generate_ai_image_pollinations(
    image_prompt: str,
    out_path: Path,
    *,
    timeout: int = 50,
    api_key: str | None = None,
    model: str | None = None,
) -> tuple[Path, str]:
    """Generate a high-res 1080x1080 AI image via Pollinations gen.pollinations.ai (API key) or legacy fallback."""
    from PIL import Image

    clean_prompt = re.sub(r"\s+", " ", (image_prompt or "").strip())[:380]
    if not clean_prompt:
        clean_prompt = "Editorial studio photography of modern software engineering workstation, warm amber & cyan light, crisp 8k, no text"

    tok = (api_key if api_key is not None else os.getenv("POLLINATIONS_API_KEY", "")).strip()
    chosen_model = (model if model is not None else os.getenv("POLLINATIONS_MODEL", "zimage")).strip() or "zimage"
    seed = int(hashlib.sha256(f"{clean_prompt}-{time.time()}".encode("utf-8")).hexdigest()[:8], 16) % 999999
    encoded = urllib.parse.quote(clean_prompt, safe="")

    raw = b""
    used_source = "pollinations"

    if tok:
        # Try authenticated gen.pollinations.ai endpoint with text-capable modern models (zimage -> klein -> flux)
        models_to_try = [chosen_model]
        for fb_m in ("zimage", "klein", "flux"):
            if fb_m not in models_to_try:
                models_to_try.append(fb_m)
        last_exc: Exception | None = None
        for m in models_to_try:
            url = (
                f"https://gen.pollinations.ai/image/{encoded}"
                f"?model={urllib.parse.quote(m)}&width=1080&height=1080&nologo=true&seed={seed}"
            )
            req = urllib.request.Request(
                url,
                headers={
                    "Authorization": f"Bearer {tok}",
                    "User-Agent": "Mozilla/5.0 (HowWeBuild-Autoposter)",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read()
                if len(raw) >= 5_000:
                    used_source = f"pollinations-{m}"
                    break
            except Exception as exc:
                last_exc = exc
                raw = b""
        if not raw and last_exc is not None:
            raise last_exc
    else:
        url = f"https://image.pollinations.ai/prompt/{encoded}?width=1080&height=1152&nologo=true&seed={seed}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (HowWeBuild-Autoposter)"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()

    if len(raw) < 5_000:
        raise RuntimeError(f"Pollinations returned small payload ({len(raw)} bytes)")

    im = Image.open(io.BytesIO(raw)).convert("RGB")
    if tok:
        final_img = im.resize((1080, 1080), Image.Resampling.LANCZOS) if im.size != (1080, 1080) else im
    else:
        w, h = im.size
        trim_h = max(int(h * 0.90), min(h, w))
        side = min(w, trim_h)
        left = max(0, (w - side) // 2)
        final_img = im.crop((left, 0, left + side, side)).resize((1080, 1080), Image.Resampling.LANCZOS)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    final_img.save(out_path, format="PNG", optimize=True)
    return out_path, used_source


def _find_todays_reel_srt(
    today_pkt: str,
    reels_dir: Path,
    used_srts: set[str] | None = None,
) -> tuple[str, str]:
    """Locate today's Reel .srt transcript from ig_queue_state / ig_published_history / ig_published."""
    used = {u for u in (used_srts or set()) if u}
    candidates: list[tuple[int, str, Path]] = []

    def _add_candidate(entry: dict[str, Any], default_tier: int) -> None:
        fname = str(entry.get("filename") or "").strip()
        srt_rel = str(entry.get("srt_path") or "").strip()
        srt_path: Path | None = (reels_dir / srt_rel) if srt_rel else None
        if (not srt_path or not srt_path.exists()) and fname:
            srt_path = find_matching_srt(reels_dir / fname, export_dir=reels_dir.parent, reels_dir=reels_dir)
        if not srt_path or not srt_path.exists():
            return

        ts_posted = (
            str(entry.get("uploaded_at_utc") or "")
            or str(entry.get("confirmed_published_at_utc") or "")
            or str(entry.get("published_at_utc") or "")
        )
        ts_picked = str(entry.get("picked_at_utc") or "")
        posted_today = False
        picked_today = False
        for raw_ts, target_flag in ((ts_posted, "posted"), (ts_picked, "picked")):
            if not raw_ts:
                continue
            try:
                dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                if dt.astimezone(PKT_TZ).strftime("%Y-%m-%d") == today_pkt:
                    if target_flag == "posted":
                        posted_today = True
                    else:
                        picked_today = True
            except ValueError:
                continue

        already_used = srt_path.name in used
        if posted_today:
            tier = 0 if not already_used else 4
        elif picked_today or entry.get("status") in ("approved", "auto_post"):
            tier = 1 if not already_used else 4
        else:
            tier = default_tier if not already_used else 5
        candidates.append((tier, ts_posted or ts_picked or "", srt_path))

    for json_name, def_tier in (
        ("ig_queue_state.json", 2),
        ("ig_published_history.json", 3),
        ("ig_published.json", 3),
    ):
        p = reels_dir / json_name
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            continue
        entries = data.get("items", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for entry in entries:
            if isinstance(entry, dict):
                _add_candidate(entry, def_tier)

    if not candidates:
        for srt_file in sorted(reels_dir.glob("*.srt")):
            tier = 3 if srt_file.name not in used else 6
            candidates.append((tier, "", srt_file))

    if not candidates:
        return "", ""

    candidates.sort(key=lambda c: (c[0], c[1]))
    chosen = candidates[0][2]
    transcript = parse_srt_to_transcript(chosen)
    return (chosen.name, transcript) if transcript else ("", "")


def _find_todays_reel_title(
    today_pkt: str,
    reels_dir: Path,
    used_videos: set[str] | None = None,
) -> str:
    """Fallback when no .srt exists: pick today's/active Reel video filename to derive title & hashtags."""
    used = {u for u in (used_videos or set()) if u}
    for json_name in ("ig_queue_state.json", "ig_published_history.json", "ig_published.json"):
        p = reels_dir / json_name
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            continue
        entries = data.get("items", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            fname = str(entry.get("filename") or "").strip()
            if fname and fname not in used:
                return fname
    for mp4 in sorted(reels_dir.glob("*.mp4")):
        if not mp4.name.startswith("_test_") and mp4.name not in used:
            return mp4.name
    return ""


def render_educational_poster(
    bg_path: Path,
    out_path: Path,
    *,
    category: str,
    headline: str,
    subheadline: str,
    bullets: list[str],
) -> Path:
    """Composite bespoke AI artwork with crisp, typo-free educational typography & @howwebuild.co branding."""
    from PIL import Image, ImageDraw

    W, H = 1080, 1080
    base = Image.open(bg_path).convert("RGBA").resize((W, H), Image.Resampling.LANCZOS)

    # Smooth vertical dark gradient scrim over lower half so educational typography pops with high contrast
    scrim = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    scrim_draw = ImageDraw.Draw(scrim)
    for row in range(340, H):
        t = min(1.0, max(0.0, (row - 340) / 360.0))
        # Smooth cubic ease-in for editorial depth
        alpha = int(248 * (t ** 1.45))
        scrim_draw.line([(0, row), (W, row)], fill=(7, 11, 22, alpha))
    # Subtle top vignette for category badge legibility
    for row in range(0, 150):
        alpha = int(145 * (1.0 - row / 150.0))
        scrim_draw.line([(0, row), (W, row)], fill=(7, 11, 22, alpha))

    canvas = Image.alpha_composite(base, scrim)
    draw = ImageDraw.Draw(canvas, "RGBA")

    font_badge = _load_font(22, bold=True)
    font_h1 = _load_font(50, bold=True)
    font_sub = _load_font(27, bold=False)
    font_bul = _load_font(22, bold=False)
    font_chk = _load_font(20, bold=True)
    font_foot = _load_font(21, bold=True)

    # Top-left frosted brand + category badge
    cat_label = f"{os.getenv('BRAND_NAME', 'HOW WE BUILD').upper()[:16]}  •  {(category or 'AI BUILD').upper()[:18]}"
    badge_w = min(620, max(320, int(draw.textlength(cat_label, font=font_badge)) + 52))
    draw.rounded_rectangle([54, 44, 54 + badge_w, 92], radius=24, fill=(10, 16, 32, 205), outline=(56, 189, 248, 165), width=2)
    draw.text((80, 56), cat_label, fill=(186, 230, 253), font=font_badge)

    # Prepare wrapped headline, subheadline & 3 concise bullets bottom-up cleanly
    h_lines = textwrap.wrap(_truncate_words(headline, 72), width=28)[:2]
    s_lines = textwrap.wrap(_truncate_words(subheadline, 110), width=54)[:2]
    bul_items = [_truncate_words(str(b), 72) for b in (bullets or [])[:3] if str(b).strip()]

    # Compute exact heights so everything anchors neatly above footer (H - 72)
    footer_y = H - 64
    bullets_h = len(bul_items) * 44 + (8 if bul_items else 0)
    sub_h = len(s_lines) * 34 + (16 if s_lines else 0)
    head_h = len(h_lines) * 58 + 14
    total_block_h = head_h + sub_h + bullets_h + 24

    y = max(470, footer_y - total_block_h)

    # Crisp emerald-cyan accent bar
    draw.rounded_rectangle([58, y, 134, y + 6], radius=3, fill=(16, 185, 129, 255))
    y += 20

    # Headline
    for hl in h_lines:
        draw.text((58, y), hl, fill=(248, 250, 252), font=font_h1)
        y += 58
    y += 8

    # Subheadline
    for sl in s_lines:
        draw.text((58, y), sl, fill=(203, 213, 225), font=font_sub)
        y += 34
    y += 14

    # Compact educational takeaway strips
    for b_txt in bul_items:
        draw.rounded_rectangle([58, y, W - 58, y + 36], radius=10, fill=(15, 23, 42, 195), outline=(52, 211, 153, 85), width=1)
        draw.rounded_rectangle([66, y + 6, 90, y + 30], radius=7, fill=(16, 185, 129, 225))
        draw.text((71, y + 6), "+", fill=(255, 255, 255), font=font_chk)
        draw.text((104, y + 5), b_txt, fill=(241, 245, 249), font=font_bul)
        y += 44

    # Subtle bottom branding bar
    draw.line([(58, footer_y - 14), (W - 58, footer_y - 14)], fill=(148, 163, 184, 55), width=1)
    draw.text((58, footer_y), f"{os.getenv('BRAND_HANDLE', '@yourbrand')}  •  {os.getenv('BRAND_TAGLINE', 'Practical AI, code & automation.')}", fill=(125, 211, 252), font=font_foot)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path, format="PNG", optimize=True)
    return out_path


def generate_and_queue_fb_post(
    *,
    topic_hint: str = "",
    source_srt: str = "",
    auto_approve_if_not_rejected: bool = False,
    status: str = "pending",
    posts_dir: Path = FB_POSTS_DIR,
    state_path: Path = FB_QUEUE_STATE_PATH,
    aiinst_config: AiinstConfig | None = None,
) -> dict[str, Any]:
    """Generate a new AI Facebook Page post + hybrid editorial educational PNG and add to fb_queue_state.json."""
    state = load_fb_queue_state(state_path)
    reels_dir = posts_dir.parent
    recent_headlines = [str(i.get("headline", "")) for i in reversed(state.get("items", [])) if i.get("headline")]
    for h in reversed(load_fb_history()):
        if h.get("headline") and h.get("headline") not in recent_headlines:
            recent_headlines.append(str(h["headline"]))

    resolved_srt = ""
    srt_transcript = ""
    source_video = ""
    no_srt_fallback = False
    if source_srt == "__AUTO_TODAY__":
        today_pkt = datetime.now(PKT_TZ).strftime("%Y-%m-%d")
        used_srts = {str(i.get("source_srt") or "") for i in state.get("items", []) if i.get("source_srt")}
        used_videos = {str(i.get("source_video") or "") for i in state.get("items", []) if i.get("source_video")}
        resolved_srt, srt_transcript = _find_todays_reel_srt(today_pkt, reels_dir, used_srts=used_srts)
        if not srt_transcript:
            source_video = _find_todays_reel_title(today_pkt, reels_dir, used_videos=used_videos)
            if source_video:
                no_srt_fallback = True
    elif source_srt.strip():
        candidate = reels_dir / Path(source_srt.strip()).name
        if not candidate.exists():
            candidate = REELS_HOME / Path(source_srt.strip()).name
        if candidate.exists():
            resolved_srt = candidate.name
            srt_transcript = parse_srt_to_transcript(candidate)

    effective_hint = topic_hint.strip()
    brand_label = os.getenv("BRAND_NAME", "How We Build").strip() or "How We Build"
    if srt_transcript:
        snippet = srt_transcript[:1600]
        if effective_hint:
            effective_hint = f"{effective_hint}\nSpoken Reel transcript ({resolved_srt}): {snippet}"
        else:
            effective_hint = (
                f"Create an original {brand_label} Facebook post inspired by today's Reel transcript ({resolved_srt}): "
                f"{snippet}"
            )
    elif source_video:
        clean_title = Path(source_video).stem.replace("_", " ").replace("-", " ").strip().title()
        no_srt_fallback = True
        if effective_hint:
            effective_hint = f"{effective_hint}\nVideo Title (no .srt transcript provided): {clean_title}"
        else:
            effective_hint = (
                f"Create an original {brand_label} Facebook post, engaging caption, and targeted #hashtags strictly from this Reel video title (no .srt transcript was provided): {clean_title}"
            )

    copy = _generate_fb_copy_with_aiinst(
        effective_hint,
        recent_headlines=recent_headlines,
        aiinst_config=aiinst_config,
    )
    now_utc = datetime.now(timezone.utc)
    post_id = f"fb_{now_utc.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}"
    img_name = f"{post_id}.png"
    img_path = posts_dir / img_name
    img_prompt = str(copy.get("image_prompt") or "")
    try:
        raw_ai_bg = posts_dir / f"{post_id}_bg_tmp.png"
        _, bg_source = generate_ai_image_pollinations(img_prompt, raw_ai_bg)
        render_educational_poster(
            raw_ai_bg,
            img_path,
            category=copy["category"],
            headline=copy["headline"],
            subheadline=copy["subheadline"],
            bullets=copy["bullets"],
        )
        raw_ai_bg.unlink(missing_ok=True)
        image_source = f"{bg_source}+poster"
    except Exception:
        image_source = "pillow"
        render_branded_post_image(
            img_path,
            category=copy["category"],
            headline=copy["headline"],
            subheadline=copy["subheadline"],
            bullets=copy["bullets"],
        )

    caption = copy["caption"]
    item = {
        "id": post_id,
        "post_type": "photo",
        "headline": copy["headline"],
        "subheadline": copy["subheadline"],
        "category": copy["category"],
        "bullets": copy["bullets"],
        "image_prompt": img_prompt,
        "image_source": image_source,
        "image_path": f"fb_posts/{img_name}",
        "source_srt": resolved_srt,
        "source_video": source_video,
        "no_srt_fallback": no_srt_fallback,
        "auto_approve_if_not_rejected": bool(auto_approve_if_not_rejected),
        "caption": caption,
        "tags": extract_hashtags(caption),
        "caption_source": "aiinst" if _resolve_fb_aiinst_config(aiinst_config) else "template",
        "status": status,
        "created_at_utc": now_utc.isoformat(),
        "approved_at_utc": now_utc.isoformat() if status in ("approved", "auto_post") else "",
        "uploaded_at_utc": "",
        "confirmed_published_at_utc": "",
        "fb_post_id": "",
        "last_error": "",
    }
    state["items"].append(item)
    save_fb_queue_state(state, state_path)
    return item


def _multipart_photo_upload(url: str, *, fields: dict[str, str], file_field: str, file_path: Path) -> dict[str, Any]:
    """Send a multipart/form-data POST request to Facebook Graph /{page_id}/photos using stdlib."""
    boundary = f"----FBPostBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))

    file_bytes = file_path.read_bytes()
    ext = file_path.suffix.lower()
    mime = "image/jpeg" if ext in (".jpg", ".jpeg") else ("image/webp" if ext == ".webp" else ("image/gif" if ext == ".gif" else "image/png"))
    chunks.append(
        (
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"{file_field}\"; filename=\"{file_path.name}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(file_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(chunks)

    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Accept": "application/json",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise InstagramPublishError(f"Facebook photo upload HTTP {exc.code}: {err_body}") from exc


def publish_fb_photo_or_text(
    *,
    caption: str,
    image_path: Path | None = None,
    config: InstagramConfig | None = None,
    dry_run: bool = False,
) -> FacebookPublishResult:
    """Publish a photo or text post to the linked Facebook Page."""
    cfg = config or InstagramConfig.from_env()
    if dry_run:
        return FacebookPublishResult(
            post_id=f"DRY_RUN:{cfg.page_id}",
            post_type="photo" if image_path and image_path.exists() else "text",
            caption=caption,
            image_path=str(image_path or ""),
            dry_run=True,
        )

    page_token = get_page_access_token(cfg.access_token, cfg.page_id, cfg.api_version)
    if image_path and image_path.exists():
        url = f"https://graph.facebook.com/{cfg.api_version}/{cfg.page_id}/photos"
        payload = _multipart_photo_upload(
            url,
            fields={"caption": caption, "published": "true", "access_token": page_token},
            file_field="source",
            file_path=image_path,
        )
        post_id = str(payload.get("post_id") or payload.get("id") or "")
        if not post_id:
            raise InstagramPublishError(f"Unexpected Facebook photo publish response: {payload}")
        return FacebookPublishResult(post_id=post_id, post_type="photo", caption=caption, image_path=str(image_path))

    url = f"https://graph.facebook.com/{cfg.api_version}/{cfg.page_id}/feed"
    payload = _graph_request("POST", url, params={"message": caption, "access_token": page_token}, data=b"")
    post_id = str(payload.get("id") or "")
    if not post_id:
        raise InstagramPublishError(f"Unexpected Facebook feed publish response: {payload}")
    return FacebookPublishResult(post_id=post_id, post_type="text", caption=caption)


def publish_fb_reel(
    *,
    caption: str,
    video_path: Path | None = None,
    video_url: str | None = None,
    config: InstagramConfig | None = None,
    dry_run: bool = False,
) -> FacebookPublishResult:
    """Publish a Reel to the linked Facebook Page via /{page_id}/video_reels 3-phase flow."""
    cfg = config or InstagramConfig.from_env()
    if dry_run:
        return FacebookPublishResult(post_id=f"DRY_RUN:{cfg.page_id}", post_type="reel", caption=caption, dry_run=True)

    page_token = get_page_access_token(cfg.access_token, cfg.page_id, cfg.api_version)
    init_url = f"https://graph.facebook.com/{cfg.api_version}/{cfg.page_id}/video_reels"
    init_resp = _graph_request(
        "POST",
        init_url,
        params={"upload_phase": "start", "access_token": page_token},
        data=b"",
    )
    video_id = str(init_resp.get("video_id") or "")
    upload_url = str(init_resp.get("upload_url") or "")
    if not video_id or not upload_url:
        raise InstagramPublishError(f"Unexpected FB video_reels init response: {init_resp}")

    if video_url:
        _graph_request(
            "POST",
            upload_url,
            headers={"Authorization": f"OAuth {page_token}", "file_url": video_url},
            data=b"",
            timeout=180,
        )
    elif video_path and video_path.exists():
        video_bytes = video_path.read_bytes()
        _graph_request(
            "POST",
            upload_url,
            headers={
                "Authorization": f"OAuth {page_token}",
                "offset": "0",
                "file_size": str(len(video_bytes)),
                "Content-Type": "application/octet-stream",
            },
            data=video_bytes,
            timeout=300,
        )
    else:
        raise InstagramPublishError("Either video_url or local video_path is required for FB Reel.")

    # Poll status briefly if processing
    for _ in range(24):
        st = _graph_request(
            "GET",
            f"https://graph.facebook.com/{cfg.api_version}/{video_id}",
            params={"fields": "status", "access_token": page_token},
        )
        phase = (st.get("status") or {}).get("uploading_phase", {}).get("status")
        if phase in (None, "complete", "ready"):
            break
        if phase == "error":
            raise InstagramPublishError(f"FB Reel upload processing error: {st}")
        time.sleep(5)

    finish_resp = _graph_request(
        "POST",
        init_url,
        params={
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": caption,
            "access_token": page_token,
        },
        data=b"",
    )
    if not finish_resp.get("success") and not finish_resp.get("id"):
        raise InstagramPublishError(f"FB Reel finish failed: {finish_resp}")
    return FacebookPublishResult(post_id=video_id, post_type="reel", caption=caption)


def has_fb_posted_today_pkt(state: dict[str, Any], *, now_utc: datetime | None = None) -> bool:
    """Return True if a Facebook post was already uploaded/published today in PKT."""
    ref = now_utc or datetime.now(timezone.utc)
    today_pkt = ref.astimezone(PKT_TZ).strftime("%Y-%m-%d")
    for item in state.get("items", []):
        if item.get("status") in ("uploaded", "published"):
            ts = item.get("uploaded_at_utc") or item.get("confirmed_published_at_utc") or ""
            if ts:
                try:
                    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                    if dt.astimezone(PKT_TZ).strftime("%Y-%m-%d") == today_pkt:
                        return True
                except ValueError:
                    continue
    return False


def _created_today_pkt(item: dict[str, Any], today_pkt: str) -> bool:
    raw = str(item.get("created_at_utc") or "")
    if not raw:
        return False
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.astimezone(PKT_TZ).strftime("%Y-%m-%d") == today_pkt
    except ValueError:
        return False


def prepare_daily_fb_post(
    *,
    state_path: Path = FB_QUEUE_STATE_PATH,
    reels_dir: Path = REELS_HOME,
    aiinst_config: AiinstConfig | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any] | None:
    """Draft today's FB post from today's Reel SRT (or AI topic) for review, auto-approving at 7:05 PM unless rejected."""
    ref = now_utc or datetime.now(timezone.utc)
    today_pkt = ref.astimezone(PKT_TZ).strftime("%Y-%m-%d")
    state = load_fb_queue_state(state_path)

    if not state.get("auto_generate_daily", True):
        return None
    if has_fb_posted_today_pkt(state, now_utc=ref):
        return None
    has_active_or_today = any(
        i.get("status") in ("pending", "approved", "auto_post", "uploading") or _created_today_pkt(i, today_pkt)
        for i in state.get("items", [])
    )
    if has_active_or_today:
        return None

    return generate_and_queue_fb_post(
        source_srt="__AUTO_TODAY__",
        auto_approve_if_not_rejected=True,
        status="pending",
        posts_dir=reels_dir / "fb_posts",
        state_path=state_path,
        aiinst_config=aiinst_config,
    )


def publish_next_fb_post(
    *,
    dry_run: bool = False,
    target_id: str = "",
    state_path: Path = FB_QUEUE_STATE_PATH,
    reels_dir: Path = REELS_HOME,
    config: InstagramConfig | None = None,
    aiinst_config: AiinstConfig | None = None,
    now_utc: datetime | None = None,
) -> FacebookPublishResult | None:
    """Auto-generate from today's SRT if enabled & empty, auto-approve unrejected drafts, and publish 1/day."""
    ref = now_utc or datetime.now(timezone.utc)
    today_pkt = ref.astimezone(PKT_TZ).strftime("%Y-%m-%d")
    state = load_fb_queue_state(state_path)

    if not target_id and not dry_run and has_fb_posted_today_pkt(state, now_utc=ref):
        return None

    unattended = bool(state.get("global_auto_post_pending")) or (today_pkt in (state.get("away_dates") or []))

    # Auto-generate from today's Reel SRT (or AI topic) if queue has no upcoming actionable post
    has_upcoming = any(i.get("status") in ("pending", "approved", "auto_post") for i in state.get("items", []))
    rejected_today_without_replacement = any(
        i.get("status") == "rejected" and _created_today_pkt(i, today_pkt) for i in state.get("items", [])
    )
    if not target_id and not has_upcoming and not rejected_today_without_replacement and state.get("auto_generate_daily", True):
        gen_status = "auto_post" if (unattended or state.get("auto_generate_daily", True)) else "pending"
        generate_and_queue_fb_post(
            source_srt="__AUTO_TODAY__",
            auto_approve_if_not_rejected=True,
            status=gen_status,
            posts_dir=reels_dir / "fb_posts",
            state_path=state_path,
            aiinst_config=aiinst_config,
        )
        state = load_fb_queue_state(state_path)

    explicit: list[tuple[str, int, dict[str, Any]]] = []
    pending_list: list[tuple[str, int, dict[str, Any]]] = []
    target_item: dict[str, Any] | None = None

    for idx, item in enumerate(state.get("items", [])):
        if target_id and item.get("id") != target_id:
            continue
        st = item.get("status", "pending")
        if st in ("uploading", "uploaded", "published", "rejected"):
            continue
        if target_id:
            target_item = item
            break
        if st in ("approved", "auto_post"):
            explicit.append((item.get("approved_at_utc") or item.get("created_at_utc") or "", idx, item))
        elif st == "pending" and (unattended or bool(item.get("auto_approve_if_not_rejected"))):
            pending_list.append((item.get("created_at_utc") or "", idx, item))

    if not target_item:
        if explicit:
            explicit.sort(key=lambda t: (t[0], t[1]))
            target_item = explicit[0][2]
        elif pending_list:
            pending_list.sort(key=lambda t: (t[0], t[1]))
            target_item = pending_list[0][2]
            if not dry_run and not target_item.get("approved_at_utc"):
                target_item["approved_at_utc"] = ref.isoformat()

    if not target_item:
        return None

    raw_img = target_item.get("image_path", "")
    img_path = (reels_dir / raw_img) if raw_img else None
    if img_path and not img_path.exists():
        img_path = None

    if not dry_run:
        target_item["status"] = "uploading"
        target_item["last_error"] = ""
        save_fb_queue_state(state, state_path)

    try:
        res = publish_fb_photo_or_text(
            caption=target_item.get("caption", ""),
            image_path=img_path,
            config=config,
            dry_run=dry_run,
        )
    except Exception as exc:
        if not dry_run:
            target_item["status"] = "upload_failed"
            target_item["last_error"] = str(exc)[:300]
            save_fb_queue_state(state, state_path)
        raise

    if not dry_run:
        target_item["status"] = "uploaded"
        target_item["fb_post_id"] = res.post_id
        target_item["uploaded_at_utc"] = ref.isoformat()
        target_item["last_error"] = ""
        save_fb_queue_state(state, state_path)
    return res


def merge_workflow_state(
    base_state: dict[str, Any],
    ours_state: dict[str, Any],
    theirs_state: dict[str, Any],
) -> dict[str, Any]:
    """3-way merge of fb_queue_state items by id so concurrent PWA edits & Actions never conflict."""
    base_by_id = {str(i.get("id")): i for i in base_state.get("items", []) if i.get("id")}
    theirs_items = [dict(i) for i in theirs_state.get("items", []) if isinstance(i, dict)]
    theirs_by_id = {str(i.get("id")): idx for idx, i in enumerate(theirs_items) if i.get("id")}

    for ours_item in ours_state.get("items", []):
        if not isinstance(ours_item, dict) or not ours_item.get("id"):
            continue
        pid = str(ours_item["id"])
        if pid not in base_by_id:
            # Newly created by this workflow run: append if not already present
            if pid not in theirs_by_id:
                theirs_items.append(dict(ours_item))
        elif ours_item != base_by_id[pid] and pid in theirs_by_id:
            # Workflow updated status/fb_post_id/uploaded_at_utc on an existing item
            theirs_items[theirs_by_id[pid]] = {**theirs_items[theirs_by_id[pid]], **ours_item}

    merged = dict(theirs_state)
    merged["items"] = theirs_items
    return merged


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--merge":
        base_p, ours_p = Path(sys.argv[2]), Path(sys.argv[3])
        base_st = load_fb_queue_state(base_p)
        ours_st = load_fb_queue_state(ours_p)
        theirs_st = load_fb_queue_state(FB_QUEUE_STATE_PATH)
        merged_st = merge_workflow_state(base_st, ours_st, theirs_st)
        save_fb_queue_state(merged_st, FB_QUEUE_STATE_PATH)
        print(f"Merged FB queue cleanly ({len(merged_st.get('items', []))} items).")
        raise SystemExit(0)

    action = os.getenv("FB_ACTION", "publish").strip()
    if action == "generate":
        hint = os.getenv("FB_TOPIC_HINT", "").strip()
        src_srt = os.getenv("FB_SOURCE_SRT", "").strip()
        auto_ok = os.getenv("FB_AUTO_APPROVE", "false").lower() == "true"
        created = generate_and_queue_fb_post(
            topic_hint=hint,
            source_srt=src_srt,
            auto_approve_if_not_rejected=auto_ok,
            status="pending",
        )
        print(f"Generated FB post: {created['id']} ({created['headline']})")
    elif action == "prepare":
        prepared = prepare_daily_fb_post()
        if prepared:
            print(f"Prepared daily FB draft for review: {prepared['id']} (srt={prepared.get('source_srt') or 'AUTO'})")
        else:
            print("Daily FB post already queued/posted/disabled today.")
    else:
        dry = os.getenv("DRY_RUN", "false").lower() == "true"
        tid = os.getenv("TARGET_POST_ID", "").strip()
        if os.getenv("GITHUB_EVENT_NAME") == "schedule" and not dry and not tid:
            cur_state = load_fb_queue_state()
            ok_win, win_msg = is_within_schedule_window_pkt(
                cur_state.get("schedule_time_pkt"),
                default_hhmm="19:05",
                window_minutes=180,
            )
            if not ok_win:
                print(win_msg)
                raise SystemExit(0)
        out = publish_next_fb_post(dry_run=dry, target_id=tid)
        if out is None:
            print("No approved/auto-post Facebook posts ready today.")
        else:
            print(f"{'DRY RUN OK' if out.dry_run else 'UPLOADED FB'}: {out.post_id} ({out.post_type})")
