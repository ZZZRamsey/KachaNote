from __future__ import annotations

import logging
import re
from collections import Counter
from pathlib import Path

logger = logging.getLogger(__name__)

_EN_STOPWORDS = {
    "the", "and", "for", "with", "from", "this", "that", "what", "how", "why",
    "are", "was", "were", "have", "has", "had", "not", "but", "can", "will",
    "into", "over", "under", "more", "most", "some", "such", "than", "then",
    "only", "also", "very", "just", "each", "both", "all", "any", "our", "your",
    "their", "its", "they", "them", "these", "those", "here", "there", "when",
    "where", "which", "who", "should", "could", "would", "about", "after",
    "before", "between", "through", "during", "without", "within", "across",
    "towards", "toward", "using", "used", "use", "uses", "new", "one", "two",
    "three", "first", "second", "best", "good", "high", "low", "fast", "large",
    "small", "show", "shows", "shown", "based", "work", "works", "paper",
    "page", "slide", "figure", "table", "model", "models", "data", "task",
    "tasks", "method", "methods", "result", "results", "system", "time",
    "need", "needs", "learn", "learning", "train", "training", "test",
}

# Matches English technical tokens: CamelCase, acronyms, hyphenated/versioned names (e.g. Qwen3-4B, MoonViT-V2, VLA)
_EN_TERM_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:[-_/+.][A-Za-z0-9]+)*\b")
# Matches 2-6 char Chinese chunks in titles/short phrases
_ZH_PHRASE_RE = re.compile(r"[\u4e00-\u9fff]{2,8}")


def ocr_image(image_path: str | Path, min_confidence: float = 0.35) -> str:
    """Run local Apple Vision OCR (via ocrmac) on a slide screenshot. Returns newline-joined text."""
    path = Path(image_path)
    if not path.exists():
        return ""
    try:
        from ocrmac import ocrmac

        results = ocrmac.OCR(
            str(path),
            recognition_level="accurate",
            language_preference=["zh-Hans", "en-US"],
        ).recognize()
        lines = [text.strip() for text, conf, _ in results if conf >= min_confidence and text.strip()]
        return "\n".join(lines)
    except Exception as exc:
        logger.warning("OCR failed for %s: %s", path.name, exc)
        return ""


def _is_high_signal_en_term(token: str) -> bool:
    if len(token) < 2 or len(token) > 28:
        return False
    lower = token.lower()
    if lower in _EN_STOPWORDS:
        return False
    # Filter pure numbers or weird single-letter + punctuation
    if not any(c.isalpha() for c in token):
        return False
    # Strongly prefer CamelCase, ALLCAPS acronyms (>=2), digits+letters (Qwen3-4B), or hyphenated terms
    has_upper_inside = any(c.isupper() for c in token[1:])
    is_acronym = token.isupper() and len(token) >= 2
    has_digit = any(c.isdigit() for c in token)
    has_sep = any(c in "-_+" for c in token)
    if has_upper_inside or is_acronym or has_digit or has_sep:
        return True
    # Otherwise keep longer capitalized technical words (>= 5 chars)
    return token[0].isupper() and len(token) >= 5


def extract_glossary_terms(
    title: str | None,
    ocr_texts: list[str],
    max_terms: int = 35,
) -> list[str]:
    """
    Extract high-signal English/mixed technical terms and title keywords from
    the video title and slide OCR texts to prime ASR hotwords / prompts.
    """
    scores: Counter[str] = Counter()
    canonical: dict[str, str] = {}

    def register(term: str, weight: int) -> None:
        key = term.lower()
        scores[key] += weight
        # Prefer CamelCase / MixedCase over ALL-CAPS for long words (>=6 chars),
        # while keeping short acronyms (VLA, VLM, LLM, AR) uppercase.
        prev = canonical.get(key)
        if prev is None:
            canonical[key] = term
        else:
            def _case_rank(s: str) -> tuple[int, int]:
                has_mixed = int(any(c.isupper() for c in s) and any(c.islower() for c in s))
                is_short_acro = int(s.isupper() and len(s) <= 5)
                return (has_mixed or is_short_acro, sum(c.isupper() for c in s))

            if _case_rank(term) > _case_rank(prev):
                canonical[key] = term

    # 1. Title has highest signal
    if title:
        for tok in _EN_TERM_RE.findall(title):
            if len(tok) >= 2 and tok.lower() not in _EN_STOPWORDS:
                register(tok, weight=10)
        for zh in _ZH_PHRASE_RE.findall(title):
            if len(zh) <= 6:
                register(zh, weight=8)

    # 2. Slide OCR texts
    for text in ocr_texts:
        if not text:
            continue
        # Deduplicate per slide so one noisy slide doesn't dominate
        seen_in_slide: set[str] = set()
        for tok in _EN_TERM_RE.findall(text):
            if _is_high_signal_en_term(tok):
                key = tok.lower()
                if key not in seen_in_slide:
                    seen_in_slide.add(key)
                    register(tok, weight=2)

    ranked = [canonical[k] for k, _ in scores.most_common(max_terms)]
    return ranked
