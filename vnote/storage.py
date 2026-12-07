from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import TypeVar

import cv2
import numpy as np
from pydantic import BaseModel

from vnote.models import MediaEvent, Screenshot, Session, TranscriptSegment
from vnote.timeline import format_timestamp_hms

T = TypeVar("T", bound=BaseModel)


def slugify(text: str, max_len: int = 40) -> str:
    """Create a filesystem-safe slug keeping CJK characters and alphanumerics."""
    cleaned = re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", text.strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return (cleaned[:max_len] or "session").strip("_")


def make_session_id(title: str, now: datetime | None = None) -> str:
    dt = now or datetime.now()
    return f"{dt.strftime('%Y%m%d-%H%M')}_{slugify(title)}"


class SessionStorage:
    """Manages session directory, incremental JSONL persistence, and image files."""

    def __init__(self, session_dir: str | Path) -> None:
        self.root = Path(session_dir)
        self.data_dir = self.root / "data"
        self.images_dir = self.root / "images"
        self.root.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.images_dir.mkdir(parents=True, exist_ok=True)

        self.session_json_path = self.data_dir / "session.json"
        self.segments_path = self.data_dir / "segments.jsonl"
        self.screenshots_path = self.data_dir / "screenshots.jsonl"
        self.events_path = self.data_dir / "events.jsonl"

    def save_session(self, session: Session) -> None:
        self.session_json_path.write_text(
            session.model_dump_json(indent=2),
            encoding="utf-8",
        )

    def load_session(self) -> Session:
        return Session.model_validate_json(self.session_json_path.read_text(encoding="utf-8"))

    def append_segment(self, seg: TranscriptSegment) -> None:
        with self.segments_path.open("a", encoding="utf-8") as f:
            f.write(seg.model_dump_json() + "\n")
            f.flush()

    def write_segments(self, segments: list[TranscriptSegment]) -> None:
        with self.segments_path.open("w", encoding="utf-8") as f:
            for seg in segments:
                f.write(seg.model_dump_json() + "\n")

    def append_screenshot(self, shot: Screenshot) -> None:
        with self.screenshots_path.open("a", encoding="utf-8") as f:
            f.write(shot.model_dump_json() + "\n")
            f.flush()

    def write_screenshots(self, shots: list[Screenshot]) -> None:
        with self.screenshots_path.open("w", encoding="utf-8") as f:
            for shot in shots:
                f.write(shot.model_dump_json() + "\n")

    def append_event(self, event: MediaEvent) -> None:
        with self.events_path.open("a", encoding="utf-8") as f:
            f.write(event.model_dump_json() + "\n")
            f.flush()

    def load_segments(self) -> list[TranscriptSegment]:
        return self._load_jsonl(self.segments_path, TranscriptSegment)

    def load_screenshots(self) -> list[Screenshot]:
        return self._load_jsonl(self.screenshots_path, Screenshot)

    def load_events(self) -> list[MediaEvent]:
        return self._load_jsonl(self.events_path, MediaEvent)

    @staticmethod
    def _load_jsonl(path: Path, model_cls: type[T]) -> list[T]:
        if not path.exists():
            return []
        items: list[T] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            items.append(model_cls.model_validate_json(line))
        return items

    def save_image(
        self,
        frame_bgr: np.ndarray,
        shot_id: int,
        media_time: float,
        image_format: str = "jpg",
        quality: int = 90,
        max_width: int = 1920,
        overwrite_relpath: str | None = None,
    ) -> str:
        """Save a BGR frame to images/ and return its relative path (e.g. images/s0001_00-01-23.jpg)."""
        h, w = frame_bgr.shape[:2]
        if max_width > 0 and w > max_width:
            scale = max_width / float(w)
            frame_bgr = cv2.resize(
                frame_bgr,
                (max_width, max(1, int(round(h * scale)))),
                interpolation=cv2.INTER_AREA,
            )

        if overwrite_relpath:
            rel_path = overwrite_relpath
            abs_path = self.root / rel_path
            abs_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            ext = image_format.lower().lstrip(".")
            fname = f"s{shot_id:04d}_{format_timestamp_hms(media_time)}.{ext}"
            rel_path = f"images/{fname}"
            abs_path = self.images_dir / fname

        params: list[int] = []
        if abs_path.suffix.lower() in {".jpg", ".jpeg"}:
            params = [cv2.IMWRITE_JPEG_QUALITY, int(quality)]
        elif abs_path.suffix.lower() == ".webp":
            params = [cv2.IMWRITE_WEBP_QUALITY, int(quality)]

        ok = cv2.imwrite(str(abs_path), frame_bgr, params)
        if not ok:
            raise RuntimeError(f"Failed to write screenshot image: {abs_path}")
        return rel_path
