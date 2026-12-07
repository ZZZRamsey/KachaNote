from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator


SENSITIVITY_PRESETS: dict[str, dict[str, Any]] = {
    "low": {
        "t_change": 0.06,
        "t_slide": 0.35,
        "stable_secs": 1.5,
        "build_update": True,
    },
    "mid": {
        "t_change": 0.04,
        "t_slide": 0.25,
        "stable_secs": 1.0,
        "build_update": True,
    },
    "high": {
        "t_change": 0.02,
        "t_slide": 0.15,
        "stable_secs": 0.6,
        "build_update": False,
    },
}


class ASRConfig(BaseModel):
    engine: Literal["funasr", "whisper"] = "whisper"
    language: str = "zh"
    whisper_model: str = "mlx-community/whisper-large-v3-turbo"
    hotwords_file: str | None = None
    auto_glossary: bool = True
    remove_fillers: bool = True
    vad_max_segment_sec: float = 20.0


class VisionConfig(BaseModel):
    fps: float = 2.0
    sensitivity: Literal["low", "mid", "high"] = "mid"
    roi: list[float] | None = None  # [x, y, w, h] in 0..1
    masks: list[list[float]] = Field(default_factory=list)  # [[x, y, w, h], ...]
    ocr: bool = True
    image_format: Literal["jpg", "webp", "png"] = "jpg"
    image_quality: int = 90
    max_width: int = 1920

    # Thresholds (None => filled from sensitivity preset)
    t_change: float | None = None
    t_still: float = 0.01
    t_slide: float | None = None
    stable_secs: float | None = None
    dynamic_secs: float = 15.0
    dynamic_min_interval: float = 30.0
    min_gap: float = 2.0
    dhash_revisit_threshold: int = 6
    dhash_slide_threshold: int = 12
    build_update: bool | None = None
    edge_increase_ratio: float = 0.05
    edge_retain_ratio: float = 0.90

    @model_validator(mode="after")
    def apply_sensitivity_preset(self) -> "VisionConfig":
        preset = SENSITIVITY_PRESETS[self.sensitivity]
        if self.t_change is None:
            self.t_change = preset["t_change"]
        if self.t_slide is None:
            self.t_slide = preset["t_slide"]
        if self.stable_secs is None:
            self.stable_secs = preset["stable_secs"]
        if self.build_update is None:
            self.build_update = preset["build_update"]
        return self


class RenderConfig(BaseModel):
    show_timestamps_default: bool = True
    embed_images: bool = False
    show_revisits: bool = True
    max_paragraph_chars: int = 300
    paragraph_gap_sec: float = 2.0


class LLMConfig(BaseModel):
    enabled: bool = False
    base_url: str = "https://api.openai.com/v1"
    api_key_env: str = "OPENAI_API_KEY"
    model: str = "gpt-4o-mini"
    batch_size: int = 25
    timeout_sec: float = 60.0


class VNoteConfig(BaseModel):
    output_dir: str = "./output"
    asr: ASRConfig = Field(default_factory=ASRConfig)
    vision: VisionConfig = Field(default_factory=VisionConfig)
    render: RenderConfig = Field(default_factory=RenderConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)


def load_config(config_path: str | Path | None = None) -> VNoteConfig:
    """Load configuration from a YAML file, falling back to defaults."""
    if config_path is None:
        return VNoteConfig()
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return VNoteConfig.model_validate(raw)
