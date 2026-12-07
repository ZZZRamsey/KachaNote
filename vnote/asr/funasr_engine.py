from __future__ import annotations

import logging
import tempfile
import wave
from pathlib import Path
from typing import Any

import numpy as np

from vnote.asr.base import clean_fillers, load_hotwords_list, normalize_mixed_text
from vnote.config import ASRConfig
from vnote.models import TranscriptSegment

logger = logging.getLogger(__name__)


class FunASREngine:
    """Local Chinese-optimized ASR using FunASR Paraformer + FSMN-VAD + CT-Punc."""

    def __init__(self, config: ASRConfig) -> None:
        self.cfg = config
        self._model: Any = None
        self._file_hotwords = load_hotwords_list(config.hotwords_file)

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        from funasr import AutoModel

        logger.info("Loading FunASR paraformer-zh + fsmn-vad + ct-punc ...")
        self._model = AutoModel(
            model="paraformer-zh",
            vad_model="fsmn-vad",
            punc_model="ct-punc",
            vad_kwargs={"max_single_segment_time": int(self.cfg.vad_max_segment_sec * 1000)},
            disable_update=True,
        )
        return self._model

    def transcribe(self, pcm: np.ndarray, offset: float = 0.0) -> list[TranscriptSegment]:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
            pcm_i16 = np.clip(pcm * 32768.0, -32768, 32767).astype(np.int16)
            with wave.open(tmp.name, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(pcm_i16.tobytes())
            return self.transcribe_file(Path(tmp.name), offset=offset)

    def transcribe_file(
        self,
        audio_wav: Path,
        offset: float = 0.0,
        title: str | None = None,
        dynamic_terms: list[str] | None = None,
    ) -> list[TranscriptSegment]:
        model = self._ensure_model()

        merged_terms: list[str] = []
        seen: set[str] = set()
        for t in [*self._file_hotwords, *(dynamic_terms or [])]:
            k = t.lower()
            if k not in seen:
                seen.add(k)
                merged_terms.append(t)

        kwargs: dict[str, Any] = {
            "input": str(audio_wav),
            "batch_size_s": 300,
            "sentence_timestamp": True,
        }
        if merged_terms:
            # FunASR SeACo-Paraformer takes space-separated hotwords
            kwargs["hotword"] = " ".join(merged_terms[:50])
            logger.info("FunASR primed with %d hotwords", min(len(merged_terms), 50))

        results = model.generate(**kwargs)
        segments: list[TranscriptSegment] = []
        seg_id = 1

        for item in results or []:
            sentence_info = item.get("sentence_info")
            if sentence_info:
                for sent in sentence_info:
                    raw_text = str(sent.get("text", "")).strip()
                    if not raw_text:
                        continue
                    start_s = float(sent.get("start", 0)) / 1000.0 + offset
                    end_s = float(sent.get("end", start_s * 1000.0)) / 1000.0 + offset
                    text = clean_fillers(raw_text) if self.cfg.remove_fillers else raw_text
                    text = normalize_mixed_text(text, glossary=merged_terms)
                    segments.append(
                        TranscriptSegment(
                            id=seg_id,
                            start=round(start_s, 3),
                            end=round(max(end_s, start_s), 3),
                            text=text,
                            text_raw=raw_text if text != raw_text else None,
                        )
                    )
                    seg_id += 1
            else:
                raw_text = str(item.get("text", "")).strip()
                if not raw_text:
                    continue
                ts_list = item.get("timestamp") or []
                start_s = (float(ts_list[0][0]) / 1000.0 + offset) if ts_list else offset
                end_s = (float(ts_list[-1][1]) / 1000.0 + offset) if ts_list else offset
                text = clean_fillers(raw_text) if self.cfg.remove_fillers else raw_text
                text = normalize_mixed_text(text, glossary=merged_terms)
                segments.append(
                    TranscriptSegment(
                        id=seg_id,
                        start=round(start_s, 3),
                        end=round(max(end_s, start_s), 3),
                        text=text,
                        text_raw=raw_text if text != raw_text else None,
                    )
                )
                seg_id += 1

        return segments
