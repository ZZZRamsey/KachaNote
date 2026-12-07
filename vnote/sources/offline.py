from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class VideoInfo:
    path: Path
    width: int
    height: int
    duration: float
    fps: float
    title: str | None = None
    webpage_url: str | None = None


def probe_video(video_path: str | Path) -> VideoInfo:
    """Probe video dimensions, duration, and fps using ffprobe."""
    path = Path(video_path)
    if not path.exists():
        raise FileNotFoundError(f"Video file not found: {path}")

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(res.stdout)

    video_stream = next(
        (s for s in data.get("streams", []) if s.get("codec_type") == "video"),
        None,
    )
    if video_stream is None:
        raise ValueError(f"No video stream found in {path}")

    width = int(video_stream["width"])
    height = int(video_stream["height"])

    duration_raw = data.get("format", {}).get("duration") or video_stream.get("duration") or 0.0
    duration = float(duration_raw)

    r_frame_rate = video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate") or "30/1"
    num, _, den = r_frame_rate.partition("/")
    fps = float(num) / float(den) if den and float(den) != 0 else float(num)

    # Check if sibling .meta.json exists (created by vnote download)
    title: str | None = None
    webpage_url: str | None = None
    meta_path = path.with_suffix(".meta.json")
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            title = meta.get("title")
            webpage_url = meta.get("webpage_url")
        except Exception:
            logger.debug("Failed to parse sibling metadata %s", meta_path)

    return VideoInfo(
        path=path,
        width=width,
        height=height,
        duration=duration,
        fps=fps,
        title=title,
        webpage_url=webpage_url,
    )


def extract_audio_wav(video_path: str | Path, output_wav: str | Path, sample_rate: int = 16000) -> Path:
    """Extract 16kHz mono 16-bit PCM WAV file via ffmpeg."""
    out = Path(output_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-acodec",
        "pcm_s16le",
        str(out),
    ]
    subprocess.run(cmd, check=True)
    return out


def extract_audio_pcm_float32(video_path: str | Path, sample_rate: int = 16000) -> np.ndarray:
    """Extract 16kHz mono float32 PCM array [-1.0, 1.0] directly from ffmpeg pipe."""
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "s16le",
        "-",
    ]
    res = subprocess.run(cmd, capture_output=True, check=True)
    pcm_i16 = np.frombuffer(res.stdout, dtype=np.int16)
    return pcm_i16.astype(np.float32) / 32768.0


def iter_video_frames(
    video_path: str | Path,
    info: VideoInfo,
    fps: float = 2.0,
    max_width: int = 1920,
) -> Iterator[tuple[float, np.ndarray]]:
    """Stream BGR frames sampled at `fps` using ffmpeg (VFR-safe, exact timestamps)."""
    out_w = info.width
    out_h = info.height
    vf_parts = [f"fps={fps}"]
    if max_width > 0 and out_w > max_width:
        scale = max_width / float(out_w)
        out_w = max_width
        out_h = max(2, int(round(info.height * scale)) & ~1)
        vf_parts.append(f"scale={out_w}:{out_h}")

    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(video_path),
        "-vf",
        ",".join(vf_parts),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-",
    ]

    frame_bytes = out_w * out_h * 3
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout is not None

    idx = 0
    try:
        while True:
            raw = proc.stdout.read(frame_bytes)
            if len(raw) < frame_bytes:
                break
            frame = np.frombuffer(raw, dtype=np.uint8).reshape((out_h, out_w, 3)).copy()
            media_time = idx / float(fps)
            yield media_time, frame
            idx += 1
    finally:
        proc.stdout.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="ignore") if proc.stderr else ""
        proc.wait()
        if proc.returncode not in (0, None) and idx == 0:
            raise RuntimeError(f"ffmpeg frame extraction failed: {stderr_out}")
