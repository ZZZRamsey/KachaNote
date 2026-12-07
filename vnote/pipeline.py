from __future__ import annotations

import logging
import tempfile
import time
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

from vnote.asr import create_asr_engine
from vnote.config import VNoteConfig
from vnote.models import MediaEvent, Screenshot, Session
from vnote.postprocess import proofread_segments
from vnote.render import render_html, render_markdown, render_srt
from vnote.sources.offline import extract_audio_wav, iter_video_frames, probe_video
from vnote.storage import SessionStorage, make_session_id
from vnote.vision.detector import ScreenshotAction, ScreenshotDetector
from vnote.vision.ocr import extract_glossary_terms, ocr_image

logger = logging.getLogger(__name__)


def _apply_screenshot_action(
    action: ScreenshotAction,
    storage: SessionStorage,
    cfg: VNoteConfig,
    shots_by_id: dict[int, Screenshot],
) -> None:
    shot = action.screenshot
    if action.action == "save_new":
        assert action.frame_bgr is not None
        rel = storage.save_image(
            action.frame_bgr,
            shot_id=shot.id,
            media_time=shot.t,
            image_format=cfg.vision.image_format,
            quality=cfg.vision.image_quality,
            max_width=cfg.vision.max_width,
        )
        shot.file = rel
        shots_by_id[shot.id] = shot
        storage.append_screenshot(shot)
    elif action.action == "replace_last":
        assert action.frame_bgr is not None
        prev = shots_by_id.get(shot.id)
        rel = storage.save_image(
            action.frame_bgr,
            shot_id=shot.id,
            media_time=shot.t,
            image_format=cfg.vision.image_format,
            quality=cfg.vision.image_quality,
            max_width=cfg.vision.max_width,
            overwrite_relpath=prev.file if prev else None,
        )
        shot.file = rel
        shots_by_id[shot.id] = shot
        storage.append_screenshot(shot)
    elif action.action == "revisit":
        storage.append_screenshot(shot)


def run_offline_pipeline(
    video_path: str | Path,
    cfg: VNoteConfig,
    output_dir: str | Path | None = None,
    title: str | None = None,
    console: Console | None = None,
) -> Path:
    """
    Run the full offline video -> screenshots + OCR glossary -> ASR transcript -> HTML pipeline.
    Running visual extraction + slide OCR before ASR lets us automatically prime ASR with
    slide-specific English/Chinese technical terms for much higher code-switching accuracy.
    """
    console = console or Console()
    vpath = Path(video_path).resolve()
    info = probe_video(vpath)

    session_title = title or info.title or vpath.stem
    session_id = make_session_id(session_title)
    out_root = Path(output_dir or cfg.output_dir) / session_id
    storage = SessionStorage(out_root)

    session = Session(
        id=session_id,
        title=session_title,
        mode="offline",
        source=info.webpage_url or str(vpath),
        duration=info.duration,
        covered=[(0.0, round(info.duration, 3))] if info.duration else [],
        config_snapshot=cfg.model_dump(mode="json"),
    )
    storage.save_session(session)
    storage.append_event(
        MediaEvent(t=0.0, wall=time.time(), kind="offline_start", detail={"video": str(vpath)})
    )

    console.print(
        f"[bold cyan]VNote Offline[/bold cyan]  标题: [bold]{session.title}[/bold]  "
        f"分辨率: {info.width}x{info.height}  时长: {info.duration:.1f}s"
    )

    # Step 1: Visual keyframe detection (run first so slide OCR can prime ASR)
    t1 = time.time()
    detector = ScreenshotDetector(cfg.vision)
    shots_by_id: dict[int, Screenshot] = {}
    est_frames = max(1, int(info.duration * cfg.vision.fps)) if info.duration > 0 else None

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}" if est_frames else "{task.completed} frames"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task_vis = progress.add_task("分析画面变化与提取关键帧...", total=est_frames)
        for media_t, frame_bgr in iter_video_frames(
            vpath, info, fps=cfg.vision.fps, max_width=cfg.vision.max_width
        ):
            for action in detector.process_frame(media_t, frame_bgr):
                _apply_screenshot_action(action, storage, cfg, shots_by_id)
            progress.advance(task_vis, 1)

        for action in detector.finalize():
            _apply_screenshot_action(action, storage, cfg, shots_by_id)

    all_shots = storage.load_screenshots()
    unique_slides = len(shots_by_id)
    console.print(
        f"[green]✓[/green] 关键帧提取完成: {unique_slides} 张截图 "
        f"(共 {len(all_shots)} 条记录, {time.time() - t1:.1f}s)"
    )

    # Step 2: Local Apple Vision OCR on extracted keyframes -> build dynamic glossary
    glossary_terms: list[str] = []
    if cfg.vision.ocr and shots_by_id:
        t_ocr = time.time()
        ocr_texts: list[str] = []
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("{task.completed}/{task.total}"),
            TimeElapsedColumn(),
            console=console,
        ) as progress:
            task_ocr = progress.add_task("识别关键帧文字 (Apple Vision OCR)...", total=len(shots_by_id))
            for shot_id, shot in shots_by_id.items():
                if shot.file:
                    text = ocr_image(storage.root / shot.file)
                    shot.ocr_text = text or None
                    if text:
                        ocr_texts.append(text)
                progress.advance(task_ocr, 1)

        # Persist ocr_text into screenshots.jsonl
        updated_shots = []
        for s in all_shots:
            if s.revisit_of is None and s.id in shots_by_id:
                s.ocr_text = shots_by_id[s.id].ocr_text
            updated_shots.append(s)
        storage.write_screenshots(updated_shots)

        if cfg.asr.auto_glossary:
            glossary_terms = extract_glossary_terms(session.title, ocr_texts)
            console.print(
                f"[green]✓[/green] 幻灯片 OCR 完成 ({time.time() - t_ocr:.1f}s)，"
                f"自动提取术语 {len(glossary_terms)} 个: "
                f"[dim]{', '.join(glossary_terms[:10])}{'...' if len(glossary_terms) > 10 else ''}[/dim]"
            )
    elif cfg.asr.auto_glossary:
        glossary_terms = extract_glossary_terms(session.title, [])

    # Step 3: Extract audio and run ASR with glossary priming
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="vnote_") as tmp_dir:
        wav_path = Path(tmp_dir) / "audio_16k.wav"
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            TimeElapsedColumn(),
            console=console,
        ) as progress:
            t_audio = progress.add_task("提取 16kHz 单声道音频...", total=None)
            extract_audio_wav(vpath, wav_path, sample_rate=16000)
            progress.update(t_audio, description="音频提取完成")
            progress.stop_task(t_audio)

            t_asr = progress.add_task(f"语音转逐字稿 ({cfg.asr.engine})...", total=None)
            asr_engine = create_asr_engine(cfg.asr)
            segments = asr_engine.transcribe_file(
                wav_path,
                title=session.title,
                dynamic_terms=glossary_terms,
            )
            progress.update(t_asr, description=f"语音识别完成: {len(segments)} 句")
            progress.stop_task(t_asr)

    for seg in segments:
        storage.append_segment(seg)
    console.print(f"[green]✓[/green] 逐字稿完成: {len(segments)} 句 ({time.time() - t0:.1f}s)")

    # Step 3.5: Optional LLM terminology proofreading (slide-OCR grounded)
    if cfg.llm.enabled and segments:
        t_llm = time.time()
        all_shots_latest = storage.load_screenshots()
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            TimeElapsedColumn(),
            console=console,
        ) as progress:
            t_task = progress.add_task(f"LLM 术语校对 ({cfg.llm.model})...", total=None)
            segments, modified = proofread_segments(
                segments=segments,
                screenshots=all_shots_latest,
                title=session.title,
                glossary_terms=glossary_terms,
                cfg=cfg.llm,
            )
            progress.update(t_task, description=f"LLM 术语校对完成: 修正 {modified} 句")
            progress.stop_task(t_task)
        if modified > 0:
            storage.write_segments(segments)
        console.print(f"[green]✓[/green] LLM 术语校对完成: 修正 {modified} 句 ({time.time() - t_llm:.1f}s)")

    # Step 4: Render HTML, Markdown, SRT
    html_path = render_session(storage.root, cfg=cfg)
    storage.append_event(
        MediaEvent(
            t=info.duration,
            wall=time.time(),
            kind="offline_done",
            detail={
                "segments": len(segments),
                "slides": unique_slides,
                "glossary_terms": glossary_terms[:20],
            },
        )
    )
    console.print(f"[bold green]✓ 全部完成！输出目录:[/bold green] {storage.root}")
    console.print(f"  HTML 页面: {html_path}")
    return storage.root


def render_session(
    session_dir: str | Path,
    cfg: VNoteConfig | None = None,
    run_llm: bool = False,
    console: Console | None = None,
) -> Path:
    """Render (or re-render) index.html, transcript.md, and transcript.srt from saved session data."""
    storage = SessionStorage(session_dir)
    session = storage.load_session()
    segments = storage.load_segments()
    screenshots = storage.load_screenshots()

    effective_cfg = cfg
    if effective_cfg is None:
        if session.config_snapshot:
            effective_cfg = VNoteConfig.model_validate(session.config_snapshot)
        else:
            effective_cfg = VNoteConfig()

    if run_llm or effective_cfg.llm.enabled:
        ocr_texts = [s.ocr_text for s in screenshots if s.ocr_text]
        glossary_terms = extract_glossary_terms(session.title, ocr_texts)
        segments, modified = proofread_segments(
            segments=segments,
            screenshots=screenshots,
            title=session.title,
            glossary_terms=glossary_terms,
            cfg=effective_cfg.llm,
        )
        if modified > 0:
            storage.write_segments(segments)
        if console:
            console.print(f"[green]✓[/green] LLM 术语校对完成: 修正 {modified} 句")

    render_markdown(session, segments, screenshots, storage.root / "transcript.md")
    render_srt(segments, storage.root / "transcript.srt")
    html_path = render_html(
        session=session,
        segments=segments,
        screenshots=screenshots,
        session_dir=storage.root,
        cfg=effective_cfg.render,
        output_path=storage.root / "index.html",
    )
    return html_path
