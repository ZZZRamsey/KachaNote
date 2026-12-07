from __future__ import annotations

import re
from pathlib import Path
from typing import Protocol

import numpy as np

from vnote.config import ASRConfig
from vnote.models import TranscriptSegment

_FILLER_RE = re.compile(r"(?:^|(?<=[，。！？、\s]))(?:嗯+|啊+|呃+|额+|噢+)[，、\s]*")
_CJK_TO_EN_RE = re.compile(r"([\u4e00-\u9fff])([A-Za-z0-9])")
_EN_TO_CJK_RE = re.compile(r"([A-Za-z0-9])([\u4e00-\u9fff])")


def clean_fillers(text: str) -> str:
    """Conservatively remove standalone spoken filler particles while keeping meaning intact."""
    cleaned = _FILLER_RE.sub("", text).strip()
    cleaned = re.sub(r"^[，、]+", "", cleaned).strip()
    return cleaned or text.strip()


def normalize_mixed_text(text: str, glossary: list[str] | None = None) -> str:
    """
    Polish Chinese+English code-switching text:
    1. Restore canonical capitalization for exact case-insensitive glossary hits (e.g. vla -> VLA).
    2. Normalize spacing between CJK and Latin tokens cleanly.
    """
    out = text.strip()
    if glossary:
        for term in glossary:
            if not term or not any(c.isascii() and c.isalpha() for c in term):
                continue
            # Only replace standalone ASCII tokens (avoid corrupting substrings)
            pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE)
            out = pattern.sub(term, out)

    out = _CJK_TO_EN_RE.sub(r"\1 \2", out)
    out = _EN_TO_CJK_RE.sub(r"\1 \2", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out


def load_hotwords_list(path: str | Path | None) -> list[str]:
    if not path:
        return []
    p = Path(path)
    if not p.exists():
        return []
    return [line.strip() for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


class ASREngine(Protocol):
    def transcribe(self, pcm: np.ndarray, offset: float = 0.0) -> list[TranscriptSegment]: ...

    def transcribe_file(
        self,
        audio_wav: Path,
        offset: float = 0.0,
        title: str | None = None,
        dynamic_terms: list[str] | None = None,
    ) -> list[TranscriptSegment]: ...


def create_asr_engine(config: ASRConfig) -> ASREngine:
    if config.engine == "funasr":
        from vnote.asr.funasr_engine import FunASREngine

        return FunASREngine(config)
    if config.engine == "whisper":
        from vnote.asr.whisper_engine import MLXWhisperEngine

        return MLXWhisperEngine(config)
    raise ValueError(f"Unsupported ASR engine: {config.engine}")
