from __future__ import annotations

import logging
import tempfile
import wave
from pathlib import Path

import numpy as np

from vnote.asr.base import clean_fillers, load_hotwords_list, normalize_mixed_text
from vnote.config import ASRConfig
from vnote.models import TranscriptSegment

logger = logging.getLogger(__name__)


class MLXWhisperEngine:
    """
    Apple Silicon GPU-accelerated ASR using mlx-whisper.
    Optimized for Chinese + English code-switching with slide-OCR glossary priming.
    """

    def __init__(self, config: ASRConfig) -> None:
        self.cfg = config
        self._file_hotwords = load_hotwords_list(config.hotwords_file)

    def transcribe(self, pcm: np.ndarray, offset: float = 0.0) -> list[TranscriptSegment]:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
            pcm_i16 = np.clip(pcm * 32768.0, -32768, 32767).astype(np.int16)
            with wave.open(tmp.name, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(pcm_i16.tobytes())
            return self.transcribe_file(Path(tmp.name), offset=offset)

    def _build_prompt(self, title: str | None, merged_terms: list[str]) -> str:
        parts = ["以下是中文技术分享与PPT演示的逐字稿，请保留英文专业术语，使用简体中文和规范标点。"]
        if title:
            parts.append(f"主题：{title}。")
        if merged_terms:
            # Stay safely within Whisper's 224-token prompt window
            terms_str = ", ".join(merged_terms[:30])
            parts.append(f"专有名词与术语：{terms_str}。")
        return "".join(parts)

    def transcribe_file(
        self,
        audio_wav: Path,
        offset: float = 0.0,
        title: str | None = None,
        dynamic_terms: list[str] | None = None,
    ) -> list[TranscriptSegment]:
        import mlx_whisper

        merged_terms: list[str] = []
        seen: set[str] = set()
        for t in [*self._file_hotwords, *(dynamic_terms or [])]:
            k = t.lower()
            if k not in seen:
                seen.add(k)
                merged_terms.append(t)

        prompt = self._build_prompt(title, merged_terms)
        logger.info(
            "Running mlx-whisper (%s) with %d glossary terms ...",
            self.cfg.whisper_model,
            len(merged_terms),
        )
        result = mlx_whisper.transcribe(
            str(audio_wav),
            path_or_hf_repo=self.cfg.whisper_model,
            language=self.cfg.language or None,
            word_timestamps=True,
            # Keep initial_prompt active on every 30s window & prevent long-video repetition loops
            condition_on_previous_text=False,
            compression_ratio_threshold=2.2,
            no_speech_threshold=0.6,
            hallucination_silence_threshold=2.0,
            initial_prompt=prompt,
        )

        segments: list[TranscriptSegment] = []
        seg_id = 1
        for seg in result.get("segments") or []:
            raw_text = str(seg.get("text", "")).strip()
            if not raw_text:
                continue
            start_s = float(seg.get("start", 0.0)) + offset
            end_s = float(seg.get("end", start_s)) + offset
            text = clean_fillers(raw_text) if self.cfg.remove_fillers else raw_text
            text = normalize_mixed_text(text, glossary=merged_terms)

            words_out: list[tuple[str, float, float]] | None = None
            raw_words = seg.get("words")
            if raw_words:
                words_out = [
                    (
                        str(w.get("word", "")),
                        round(float(w.get("start", start_s)) + offset, 3),
                        round(float(w.get("end", end_s)) + offset, 3),
                    )
                    for w in raw_words
                ]

            segments.append(
                TranscriptSegment(
                    id=seg_id,
                    start=round(start_s, 3),
                    end=round(max(end_s, start_s), 3),
                    text=text,
                    text_raw=raw_text if text != raw_text else None,
                    words=words_out,
                )
            )
            seg_id += 1

        return segments
