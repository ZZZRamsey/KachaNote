from pathlib import Path

from vnote.config import RenderConfig
from vnote.models import Screenshot, Session, TranscriptSegment
from vnote.render.html import render_html
from vnote.render.markdown import render_markdown
from vnote.render.srt import render_srt


def test_render_html_md_srt(tmp_path: Path):
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "s0001_00-00-02.jpg").write_bytes(b"\xff\xd8\xff\xd9")

    session = Session(id="test_sess", title="测试分享", mode="offline", source="demo.mp4", duration=30.0)
    segments = [
        TranscriptSegment(id=1, start=0.5, end=4.0, text="大家好，欢迎来到今天的分享。"),
        TranscriptSegment(id=2, start=5.0, end=10.0, text="我们先来看第一页架构图。"),
    ]
    screenshots = [
        Screenshot(
            id=1,
            t=2.0,
            t_captured=2.0,
            file="images/s0001_00-00-02.jpg",
            dhash="0000000000000000",
            reason="new_scene",
        )
    ]

    html_path = render_html(session, segments, screenshots, tmp_path, RenderConfig())
    md_path = render_markdown(session, segments, screenshots, tmp_path / "transcript.md")
    srt_path = render_srt(segments, tmp_path / "transcript.srt")

    html_text = html_path.read_text(encoding="utf-8")
    assert "测试分享" in html_text
    assert "显示时间戳" in html_text
    assert "images/s0001_00-00-02.jpg" in html_text
    assert "大家好，欢迎来到今天的分享。" in html_text

    assert "截图 #1" in md_path.read_text(encoding="utf-8")
    assert "00:00:00,500 --> 00:00:04,000" in srt_path.read_text(encoding="utf-8")
