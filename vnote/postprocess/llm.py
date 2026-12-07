from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

import requests

from vnote.config import LLMConfig
from vnote.models import Screenshot, TranscriptSegment

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """你是一名专业的技术分享逐字稿校对助手。你的唯一任务是修正语音识别（ASR）导致的同音字、中英混杂专有名词误识别和标点错误。

严格规则：
1. 结合提供的【视频标题】【全局术语表】和【当前页面 PPT 文字】，精准修正 ASR 误识别（例如：VRM -> VLM、巨神智能 -> 具身智能、bonding box -> bounding box、GroundingPack -> GroundingPI 等）。
2. 严禁删改原意、严禁总结压缩、严禁合并或拆分句子。
3. 必须严格返回 JSON 对象，格式为 {"items": [{"id": 1, "text": "校对后的文本"}, ...]}，条目数量和 id 必须与输入完全一致。
4. 仅返回合法 JSON，不要输出任何额外解释或 Markdown 代码块以外的文字。"""


def _find_slide_ocr_for_time(t: float, screenshots: list[Screenshot]) -> str:
    """Find the OCR text of the active slide at media time `t`."""
    active_ocr = ""
    for shot in screenshots:
        if shot.revisit_of is not None:
            continue
        if shot.t <= t + 1.0:
            if shot.ocr_text:
                active_ocr = shot.ocr_text
        else:
            break
    return active_ocr


def _extract_json_payload(content: str) -> dict[str, Any]:
    """Parse JSON from an LLM response, stripping optional markdown fences."""
    text = content.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    return json.loads(text)


def _call_chat_completion(
    cfg: LLMConfig,
    api_key: str,
    user_prompt: str,
) -> str:
    url = cfg.base_url.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": cfg.model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=cfg.timeout_sec)
    resp.raise_for_status()
    data = resp.json()
    return str(data["choices"][0]["message"]["content"])


def proofread_segments(
    segments: list[TranscriptSegment],
    screenshots: list[Screenshot],
    title: str,
    glossary_terms: list[str],
    cfg: LLMConfig,
) -> tuple[list[TranscriptSegment], int]:
    """
    Proofread ASR segments in batches using an OpenAI-compatible LLM, grounded in
    the video title, extracted glossary terms, and active slide OCR text.

    Returns (updated_segments, modified_count). Gracefully falls back on missing
    API key or per-batch errors so the main pipeline never fails.
    """
    if not segments:
        return segments, 0

    api_key = os.environ.get(cfg.api_key_env, "").strip()
    if not api_key:
        logger.warning(
            "LLM proofreading enabled, but env var %s is not set. Skipping LLM proofreading.",
            cfg.api_key_env,
        )
        return segments, 0

    sorted_shots = sorted(
        [s for s in screenshots if s.revisit_of is None],
        key=lambda s: s.t,
    )
    batch_size = max(1, cfg.batch_size)
    glossary_str = ", ".join(glossary_terms[:40]) if glossary_terms else "无"

    updated: list[TranscriptSegment] = [seg.model_copy(deep=True) for seg in segments]
    modified_count = 0

    for i in range(0, len(updated), batch_size):
        batch = updated[i : i + batch_size]
        mid_t = batch[len(batch) // 2].start
        slide_ocr = _find_slide_ocr_for_time(mid_t, sorted_shots)
        if len(slide_ocr) > 1200:
            slide_ocr = slide_ocr[:1200] + "..."

        input_items = [{"id": s.id, "text": s.text} for s in batch]
        user_prompt = (
            f"【视频标题】\n{title}\n\n"
            f"【全局术语表】\n{glossary_str}\n\n"
            f"【当前页面 PPT 文字】\n{slide_ocr or '无'}\n\n"
            f"【待校对逐字稿 JSON】\n{json.dumps({'items': input_items}, ensure_ascii=False)}"
        )

        try:
            raw_reply = _call_chat_completion(cfg, api_key, user_prompt)
            parsed = _extract_json_payload(raw_reply)
            reply_items = parsed.get("items")
            if not isinstance(reply_items, list):
                raise ValueError("LLM response missing 'items' list")

            by_id = {int(item["id"]): str(item["text"]).strip() for item in reply_items if "id" in item and "text" in item}
            for seg in batch:
                new_text = by_id.get(seg.id)
                if new_text and new_text != seg.text:
                    if seg.text_raw is None:
                        seg.text_raw = seg.text
                    seg.text = new_text
                    modified_count += 1
        except Exception as exc:
            logger.warning(
                "LLM proofreading failed for batch %d-%d (falling back to original): %s",
                batch[0].id,
                batch[-1].id,
                exc,
            )

    return updated, modified_count
