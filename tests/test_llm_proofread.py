from unittest.mock import patch

from vnote.config import LLMConfig
from vnote.models import Screenshot, TranscriptSegment
from vnote.postprocess.llm import proofread_segments


def test_proofread_segments_fixes_terms_and_preserves_raw(monkeypatch):
    monkeypatch.setenv("TEST_LLM_KEY", "sk-dummy")
    cfg = LLMConfig(enabled=True, api_key_env="TEST_LLM_KEY", model="gpt-4o-mini", batch_size=10)

    segments = [
        TranscriptSegment(id=1, start=1.0, end=4.0, text="今天我们介绍 VRM 在巨神智能中的应用。"),
        TranscriptSegment(id=2, start=4.5, end=8.0, text="它能够输出精准的 bonding box。"),
    ]
    screenshots = [
        Screenshot(
            id=1,
            t=0.5,
            t_captured=0.5,
            file="images/s0001_00-00-00.jpg",
            dhash="0000000000000000",
            reason="new_scene",
            ocr_text="VLM & 具身智能\nBounding Box Prediction",
        )
    ]

    mock_reply = (
        '```json\n'
        '{"items": ['
        '{"id": 1, "text": "今天我们介绍 VLM 在具身智能中的应用。"},'
        '{"id": 2, "text": "它能够输出精准的 bounding box。"}'
        ']}\n'
        '```'
    )

    with patch("vnote.postprocess.llm._call_chat_completion", return_value=mock_reply):
        updated, modified = proofread_segments(
            segments=segments,
            screenshots=screenshots,
            title="VLM 具身智能分享",
            glossary_terms=["VLM", "Bounding Box"],
            cfg=cfg,
        )

    assert modified == 2
    assert updated[0].text == "今天我们介绍 VLM 在具身智能中的应用。"
    assert updated[0].text_raw == "今天我们介绍 VRM 在巨神智能中的应用。"
    assert updated[1].text == "它能够输出精准的 bounding box。"
    assert updated[1].text_raw == "它能够输出精准的 bonding box。"


def test_proofread_segments_graceful_skip_without_key(monkeypatch):
    monkeypatch.delenv("MISSING_KEY", raising=False)
    cfg = LLMConfig(enabled=True, api_key_env="MISSING_KEY")
    segments = [TranscriptSegment(id=1, start=0.0, end=2.0, text="原始文本")]
    updated, modified = proofread_segments(segments, [], "标题", [], cfg)
    assert modified == 0
    assert updated[0].text == "原始文本"
