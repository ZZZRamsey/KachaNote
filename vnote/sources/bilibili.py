from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yt_dlp

from vnote.storage import slugify

logger = logging.getLogger(__name__)


@dataclass
class DownloadedVideo:
    video_path: Path
    meta_path: Path
    title: str
    bvid: str | None
    uploader: str | None
    duration: float | None
    webpage_url: str


def extract_bvid(url: str) -> str | None:
    match = re.search(r"(BV[0-9A-Za-z]+)", url)
    return match.group(1) if match else None


def download_bilibili_video(
    url: str,
    output_dir: str | Path = "samples",
    cookies_from_browser: str | None = None,
    max_height: int | None = 1080,
) -> DownloadedVideo:
    """Download a Bilibili (or yt-dlp supported) video into output_dir as MP4 + metadata JSON."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    bvid = extract_bvid(url)

    # First probe metadata to construct a clean deterministic filename
    probe_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "http_headers": {
            "Referer": "https://www.bilibili.com/",
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
        },
    }
    if cookies_from_browser:
        probe_opts["cookiesfrombrowser"] = (cookies_from_browser,)

    with yt_dlp.YoutubeDL(probe_opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if info is None:
            raise RuntimeError(f"Failed to extract video info from URL: {url}")

    title = str(info.get("title") or bvid or "bilibili_video")
    video_id = bvid or str(info.get("id") or "video")
    uploader = info.get("uploader")
    duration = float(info["duration"]) if info.get("duration") is not None else None
    webpage_url = str(info.get("webpage_url") or url)

    safe_stem = f"{video_id}_{slugify(title, max_len=50)}"
    target_mp4 = out_dir / f"{safe_stem}.mp4"
    meta_path = out_dir / f"{safe_stem}.meta.json"

    if target_mp4.exists() and target_mp4.stat().st_size > 0:
        logger.info("Video already downloaded: %s", target_mp4)
    else:
        height_filter = f"[height<={max_height}]" if max_height else ""
        fmt = (
            f"bv*{height_filter}[ext=mp4]+ba[ext=m4a]/"
            f"bv*{height_filter}+ba/"
            f"b{height_filter}[ext=mp4]/b"
        )
        dl_opts: dict[str, Any] = {
            **probe_opts,
            "quiet": False,
            "format": fmt,
            "merge_output_format": "mp4",
            "outtmpl": str(out_dir / f"{safe_stem}.%(ext)s"),
            "noplaylist": True,
        }
        with yt_dlp.YoutubeDL(dl_opts) as ydl:
            ydl.download([url])

        if not target_mp4.exists():
            # Fallback: find any newly created video file with the same stem
            candidates = [
                p
                for p in out_dir.glob(f"{safe_stem}.*")
                if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".flv"}
            ]
            if not candidates:
                raise RuntimeError(f"Download finished but no video file found for {safe_stem}")
            target_mp4 = candidates[0]

    meta_payload = {
        "title": title,
        "bvid": video_id,
        "uploader": uploader,
        "duration": duration,
        "webpage_url": webpage_url,
        "video_file": target_mp4.name,
    }
    meta_path.write_text(json.dumps(meta_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return DownloadedVideo(
        video_path=target_mp4,
        meta_path=meta_path,
        title=title,
        bvid=video_id,
        uploader=uploader,
        duration=duration,
        webpage_url=webpage_url,
    )
