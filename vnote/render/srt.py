from __future__ import annotations

from pathlib import Path

from vnote.models import TranscriptSegment
from vnote.timeline import format_srt_time


def render_srt(segments: list[TranscriptSegment], output_path: Path) -> Path:
    """Export standard SRT subtitle file."""
    blocks: list[str] = []
    for idx, seg in enumerate(segments, start=1):
        start_str = format_srt_time(seg.start)
        end_str = format_srt_time(max(seg.end, seg.start + 0.1))
        blocks.append(f"{idx}\n{start_str} --> {end_str}\n{seg.text}\n")
    output_path.write_text("\n".join(blocks), encoding="utf-8")
    return output_path
