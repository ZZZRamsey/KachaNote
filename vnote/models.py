from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class TranscriptSegment(BaseModel):
    """A single timestamped transcript utterance."""

    id: int
    start: float  # Media time in seconds
    end: float
    text: str
    text_raw: str | None = None
    words: list[tuple[str, float, float]] | None = None
    confidence: float | None = None
    slide_id: int | None = None


class Screenshot(BaseModel):
    """A captured keyframe screenshot (or revisit / build update record)."""

    id: int
    t: float  # Media time when this visual state first stabilized (insert position)
    t_captured: float  # Media time when the saved image frame was actually captured
    file: str | None = None  # Relative path under session dir, e.g. images/s0001_00-00-12.jpg
    dhash: str
    reason: Literal["new_scene", "build_update", "dynamic", "manual", "revisit"]
    replaces: int | None = None
    revisit_of: int | None = None
    ocr_text: str | None = None


class MediaEvent(BaseModel):
    """Playback / pipeline event log entry."""

    t: float
    wall: float
    kind: str
    detail: dict[str, Any] = Field(default_factory=dict)


class Session(BaseModel):
    """Top-level metadata for a recording / processing session."""

    id: str
    title: str
    mode: Literal["offline", "live"] = "offline"
    source: str
    duration: float | None = None
    created_at: datetime = Field(default_factory=datetime.now)
    covered: list[tuple[float, float]] = Field(default_factory=list)
    skipped: list[tuple[float, float]] = Field(default_factory=list)
    config_snapshot: dict[str, Any] = Field(default_factory=dict)
