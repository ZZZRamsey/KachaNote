from __future__ import annotations

from pathlib import Path

from vnote.models import Screenshot, Session, TranscriptSegment
from vnote.timeline import format_timestamp


def render_markdown(
    session: Session,
    segments: list[TranscriptSegment],
    screenshots: list[Screenshot],
    output_path: Path,
) -> Path:
    """Export interleaved Markdown transcript with image references and timestamps."""
    lines: list[str] = [
        f"# {session.title}",
        "",
        f"- **来源**: {session.source}",
        f"- **模式**: {session.mode}",
        f"- **创建时间**: {session.created_at.strftime('%Y-%m-%d %H:%M')}",
    ]
    if session.duration:
        lines.append(f"- **时长**: {format_timestamp(session.duration)}")
    lines.extend(["", "---", ""])

    # Build timeline items: screenshots inserted before the segment they fall into
    events: list[tuple[float, int, str, object]] = []
    for shot in screenshots:
        events.append((shot.t, 0, "shot", shot))
    for seg in segments:
        events.append((seg.start, 1, "seg", seg))
    events.sort(key=lambda x: (x[0], x[1]))

    for _, _, kind, obj in events:
        if kind == "shot":
            shot = obj
            assert isinstance(shot, Screenshot)
            ts = format_timestamp(shot.t)
            if shot.revisit_of is not None:
                lines.append(f"> ↩ `[{ts}]` 回到第 {shot.revisit_of} 张截图\n")
            elif shot.file:
                lines.append(f"\n### 截图 #{shot.id} (`{ts}`)\n")
                lines.append(f"![截图 #{shot.id} ({ts})]({shot.file})\n")
        else:
            seg = obj
            assert isinstance(seg, TranscriptSegment)
            lines.append(f"- `[{format_timestamp(seg.start)}]` {seg.text}")

    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path
