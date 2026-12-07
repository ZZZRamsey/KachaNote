from __future__ import annotations

import logging
from pathlib import Path
from typing import Literal, Optional

import typer
from rich.console import Console
from rich.logging import RichHandler

from vnote.config import load_config
from vnote.pipeline import render_session, run_offline_pipeline
from vnote.sources.bilibili import download_bilibili_video

app = typer.Typer(
    name="vnote",
    help="VNote: 视频知识分享 → 带时间戳逐字稿 + 关键帧截图 HTML 生成器",
    add_completion=False,
)
console = Console()


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(message)s",
        handlers=[RichHandler(console=console, show_path=False, rich_tracebacks=True)],
    )


@app.command()
def download(
    url: str = typer.Argument(..., help="Bilibili（或 yt-dlp 支持的其他网站）视频链接"),
    output_dir: Path = typer.Option(Path("samples"), "-o", "--output", help="保存目录"),
    cookies_from_browser: Optional[str] = typer.Option(
        None, "--cookies-from-browser", help="从本地浏览器读取 Cookie（如 chrome / safari），用于解锁更高清画质"
    ),
    max_height: int = typer.Option(1080, "--max-height", help="最高视频清晰度高度限制（如 720 / 1080）"),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="显示详细日志"),
) -> None:
    """下载 Bilibili 等平台视频及元数据到指定目录。"""
    _setup_logging(verbose)
    console.print(f"[cyan]正在解析并下载视频:[/cyan] {url}")
    result = download_bilibili_video(
        url=url,
        output_dir=output_dir,
        cookies_from_browser=cookies_from_browser,
        max_height=max_height,
    )
    console.print(f"[bold green]✓ 下载完成！[/bold green]")
    console.print(f"  标题: {result.title}")
    console.print(f"  视频: {result.video_path}")
    console.print(f"  元数据: {result.meta_path}")


@app.command()
def offline(
    video: Path = typer.Argument(..., help="本地视频文件路径", exists=True, readable=True),
    output_dir: Optional[Path] = typer.Option(None, "-o", "--output", help="输出根目录（默认读取配置 ./output）"),
    config_path: Optional[Path] = typer.Option(None, "-c", "--config", help="YAML 配置文件路径"),
    asr: Optional[Literal["funasr", "whisper"]] = typer.Option(
        None, "--asr", help="语音识别引擎: funasr | whisper"
    ),
    sensitivity: Optional[Literal["low", "mid", "high"]] = typer.Option(
        None, "--sensitivity", help="截图灵敏度: low | mid | high"
    ),
    embed_images: bool = typer.Option(False, "--embed-images", help="将截图 base64 内嵌进单文件 HTML"),
    llm: bool = typer.Option(False, "--llm", help="开启 LLM 术语校对（结合 PPT OCR 修正同音字与专有名词）"),
    llm_model: Optional[str] = typer.Option(None, "--llm-model", help="指定校对用的 LLM 模型名（如 gpt-4o-mini / deepseek-chat）"),
    llm_base_url: Optional[str] = typer.Option(None, "--llm-base-url", help="指定 OpenAI 兼容 API Base URL"),
    title: Optional[str] = typer.Option(None, "--title", help="自定义笔记标题"),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="显示详细日志"),
) -> None:
    """离线处理本地视频，生成逐字稿 + 关键截图 HTML 页面及结构化文件。"""
    _setup_logging(verbose)
    cfg = load_config(config_path)
    if asr is not None:
        cfg.asr.engine = asr
    if sensitivity is not None:
        cfg.vision.sensitivity = sensitivity
        # Re-apply preset for unset thresholds
        cfg.vision.t_change = None
        cfg.vision.t_slide = None
        cfg.vision.stable_secs = None
        cfg.vision.build_update = None
        cfg.vision.apply_sensitivity_preset()
    if embed_images:
        cfg.render.embed_images = True
    if llm:
        cfg.llm.enabled = True
    if llm_model:
        cfg.llm.model = llm_model
    if llm_base_url:
        cfg.llm.base_url = llm_base_url

    run_offline_pipeline(
        video_path=video,
        cfg=cfg,
        output_dir=output_dir,
        title=title,
        console=console,
    )


@app.command()
def render(
    session_dir: Path = typer.Argument(..., help="已有会话目录（如 output/20261206-1530_xxx）", exists=True),
    config_path: Optional[Path] = typer.Option(None, "-c", "--config", help="覆盖渲染配置的 YAML 路径"),
    embed_images: Optional[bool] = typer.Option(None, "--embed-images/--link-images", help="是否内嵌图片"),
    llm: bool = typer.Option(False, "--llm", help="对已有逐字稿执行 LLM 术语校对后再重新渲染"),
    llm_model: Optional[str] = typer.Option(None, "--llm-model", help="指定校对用的 LLM 模型名"),
    llm_base_url: Optional[str] = typer.Option(None, "--llm-base-url", help="指定 OpenAI 兼容 API Base URL"),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="显示详细日志"),
) -> None:
    """对已有会话重新生成 index.html / transcript.md / transcript.srt（不重跑识别）。"""
    _setup_logging(verbose)
    cfg = load_config(config_path) if config_path else None
    if embed_images is not None or llm or llm_model or llm_base_url:
        cfg = cfg or load_config()
        if embed_images is not None:
            cfg.render.embed_images = embed_images
        if llm:
            cfg.llm.enabled = True
        if llm_model:
            cfg.llm.model = llm_model
        if llm_base_url:
            cfg.llm.base_url = llm_base_url
    html_path = render_session(session_dir, cfg=cfg, run_llm=llm, console=console)
    console.print(f"[bold green]✓ 重新渲染完成:[/bold green] {html_path}")


if __name__ == "__main__":
    app()
