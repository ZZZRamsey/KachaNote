from __future__ import annotations

import base64
import mimetypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from vnote.config import RenderConfig
from vnote.models import Screenshot, Session, TranscriptSegment
from vnote.timeline import format_timestamp


@dataclass
class TimelineBlock:
    kind: str  # "screenshot" | "revisit" | "skipped" | "paragraph"
    data: dict[str, Any]


def _image_to_data_uri(image_path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(image_path))
    mime = mime or "image/jpeg"
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _build_blocks(
    session: Session,
    segments: list[TranscriptSegment],
    screenshots: list[Screenshot],
    session_dir: Path,
    cfg: RenderConfig,
) -> tuple[list[TimelineBlock], list[dict[str, Any]]]:
    """Merge screenshots, skipped markers, and paragraph-grouped transcript segments."""
    # Deduplicate replaced screenshots (keep latest record per id)
    latest_by_id: dict[int, Screenshot] = {}
    ordered_shots: list[Screenshot] = []
    for shot in screenshots:
        if shot.revisit_of is not None:
            if cfg.show_revisits:
                ordered_shots.append(shot)
            continue
        if shot.id in latest_by_id:
            # Replace in-place in ordered_shots
            for i, existing in enumerate(ordered_shots):
                if existing.id == shot.id and existing.revisit_of is None:
                    ordered_shots[i] = shot
                    break
        else:
            ordered_shots.append(shot)
        latest_by_id[shot.id] = shot

    # Compute effective sort key: if a screenshot t falls inside a segment (start < t <= end),
    # insert it just before that segment's start.
    sorted_segs = sorted(segments, key=lambda s: s.start)
    events: list[tuple[float, int, str, Any]] = []

    for shot in ordered_shots:
        sort_t = shot.t
        for seg in sorted_segs:
            if seg.start < shot.t <= seg.end:
                sort_t = seg.start
                break
        events.append((sort_t, 0, "shot", shot))

    for skip_s, skip_e in session.skipped:
        events.append((skip_s, 0, "skipped", (skip_s, skip_e)))

    for seg in sorted_segs:
        events.append((seg.start, 1, "seg", seg))

    events.sort(key=lambda item: (item[0], item[1]))

    blocks: list[TimelineBlock] = []
    toc_items: list[dict[str, Any]] = []
    current_para: list[dict[str, Any]] = []
    current_para_chars = 0
    last_seg_end: float | None = None

    def flush_para() -> None:
        nonlocal current_para, current_para_chars, last_seg_end
        if current_para:
            blocks.append(TimelineBlock(kind="paragraph", data={"sentences": current_para}))
            current_para = []
            current_para_chars = 0
            last_seg_end = None

    slide_display_num = 0
    for _, _, kind, obj in events:
        if kind == "shot":
            flush_para()
            shot: Screenshot = obj
            if shot.revisit_of is not None:
                blocks.append(
                    TimelineBlock(
                        kind="revisit",
                        data={
                            "t": shot.t,
                            "ts": format_timestamp(shot.t),
                            "target_id": shot.revisit_of,
                        },
                    )
                )
            elif shot.file:
                slide_display_num += 1
                img_abs = session_dir / shot.file
                if cfg.embed_images and img_abs.exists():
                    src = _image_to_data_uri(img_abs)
                else:
                    src = shot.file
                slide_data = {
                    "id": shot.id,
                    "num": slide_display_num,
                    "t": shot.t,
                    "ts": format_timestamp(shot.t),
                    "t_captured_ts": format_timestamp(shot.t_captured),
                    "src": src,
                    "reason": shot.reason,
                    "ocr_text": shot.ocr_text or "",
                }
                blocks.append(TimelineBlock(kind="screenshot", data=slide_data))
                toc_items.append(slide_data)
        elif kind == "skipped":
            flush_para()
            skip_s, skip_e = obj
            blocks.append(
                TimelineBlock(
                    kind="skipped",
                    data={
                        "start_ts": format_timestamp(skip_s),
                        "end_ts": format_timestamp(skip_e),
                    },
                )
            )
        else:
            seg: TranscriptSegment = obj
            should_break = (
                bool(current_para)
                and (
                    (last_seg_end is not None and (seg.start - last_seg_end) > cfg.paragraph_gap_sec)
                    or (current_para_chars + len(seg.text) > cfg.max_paragraph_chars)
                )
            )
            if should_break:
                flush_para()
            current_para.append(
                {
                    "id": seg.id,
                    "start": seg.start,
                    "ts": format_timestamp(seg.start),
                    "text": seg.text,
                }
            )
            current_para_chars += len(seg.text)
            last_seg_end = seg.end

    flush_para()
    return blocks, toc_items


def render_html(
    session: Session,
    segments: list[TranscriptSegment],
    screenshots: list[Screenshot],
    session_dir: Path,
    cfg: RenderConfig,
    output_path: Path | None = None,
) -> Path:
    """Render the interactive, offline-capable single HTML report page."""
    templates_dir = Path(__file__).parent / "templates"
    env = Environment(
        loader=FileSystemLoader(str(templates_dir)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template("report.html.j2")

    blocks, toc_items = _build_blocks(session, segments, screenshots, session_dir, cfg)
    out_path = output_path or (session_dir / "index.html")

    html_content = template.render(
        session=session,
        duration_str=format_timestamp(session.duration) if session.duration else "-",
        created_str=session.created_at.strftime("%Y-%m-%d %H:%M"),
        blocks=blocks,
        toc_items=toc_items,
        segment_count=len(segments),
        slide_count=len(toc_items),
        show_timestamps_default=cfg.show_timestamps_default,
    )
    out_path.write_text(html_content, encoding="utf-8")
    return out_path
