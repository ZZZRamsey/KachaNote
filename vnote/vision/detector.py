from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

import imagehash
import numpy as np

from vnote.config import VisionConfig
from vnote.models import Screenshot
from vnote.vision.preprocess import (
    compute_dhash,
    compute_edges,
    frame_distance,
    is_build_update,
    is_near_blank,
    preprocess_frame,
)

logger = logging.getLogger(__name__)


@dataclass
class ScreenshotAction:
    """Action emitted by ScreenshotDetector when a frame should be saved/replaced/noted."""

    action: Literal["save_new", "replace_last", "revisit"]
    screenshot: Screenshot
    frame_bgr: np.ndarray | None = None
    target_id: int | None = None


@dataclass
class _SavedEntry:
    shot: Screenshot
    gray: np.ndarray
    dhash: imagehash.ImageHash
    edges: np.ndarray


class ScreenshotDetector:
    """
    Stateful keyframe detector implementing DESIGN.md §8:
    - STABLE / CHANGING state machine based on 1 - SSIM
    - min_gap pending debounce (avoids capturing intermediate rapid slide flips)
    - global dHash revisit deduplication
    - PPT incremental build_update replacement
    - dynamic scene periodic capture
    """

    def __init__(self, config: VisionConfig) -> None:
        self.cfg = config
        self._state: Literal["INIT", "STABLE", "CHANGING"] = "INIT"
        self._next_id = 1

        self._prev_gray: np.ndarray | None = None
        self._last_stable_gray: np.ndarray | None = None
        self._change_start_t: float = 0.0
        self._still_start_t: float | None = None
        self._last_capture_t: float = -1e9

        self._saved: list[_SavedEntry] = []
        self._pending: tuple[float, np.ndarray, np.ndarray] | None = None  # (t, frame_bgr, gray)

    def process_frame(self, t: float, frame_bgr: np.ndarray) -> list[ScreenshotAction]:
        """Feed a frame at media time `t` (seconds) and return 0 or more screenshot actions."""
        actions: list[ScreenshotAction] = []
        gray = preprocess_frame(
            frame_bgr,
            compare_width=640,
            roi=self.cfg.roi,
            masks=self.cfg.masks,
        )

        # Flush pending frame if min_gap has elapsed
        if self._pending is not None and (t - self._last_capture_t) >= self.cfg.min_gap:
            pend_t, pend_bgr, pend_gray = self._pending
            self._pending = None
            act = self._decide(pend_t, pend_bgr, pend_gray)
            if act is not None:
                actions.append(act)

        if self._state == "INIT":
            self._prev_gray = gray
            self._last_stable_gray = gray
            self._change_start_t = t
            self._still_start_t = t
            self._state = "CHANGING"
            return actions

        assert self._prev_gray is not None
        assert self._last_stable_gray is not None

        t_change = float(self.cfg.t_change or 0.04)
        stable_secs = float(self.cfg.stable_secs or 1.0)

        if self._state == "STABLE":
            d_from_stable = frame_distance(gray, self._last_stable_gray)
            if d_from_stable > t_change:
                self._state = "CHANGING"
                self._change_start_t = t
                self._still_start_t = None
        else:  # CHANGING
            d_adj = frame_distance(gray, self._prev_gray)
            if d_adj < self.cfg.t_still:
                if self._still_start_t is None:
                    self._still_start_t = t
                if (t - self._still_start_t) >= stable_secs:
                    self._state = "STABLE"
                    self._last_stable_gray = gray
                    if (t - self._last_capture_t) < self.cfg.min_gap and self._saved:
                        self._pending = (t, frame_bgr.copy(), gray)
                    else:
                        self._pending = None
                        act = self._decide(t, frame_bgr, gray)
                        if act is not None:
                            actions.append(act)
            else:
                self._still_start_t = None
                if (
                    (t - self._change_start_t) > self.cfg.dynamic_secs
                    and (t - self._last_capture_t) > self.cfg.dynamic_min_interval
                    and not is_near_blank(gray)
                ):
                    act = self._emit_new(t, frame_bgr, gray, reason="dynamic")
                    actions.append(act)

        self._prev_gray = gray
        return actions

    def finalize(self) -> list[ScreenshotAction]:
        """Flush any pending debounced frame at the end of a stream."""
        if self._pending is None:
            return []
        pend_t, pend_bgr, pend_gray = self._pending
        self._pending = None
        act = self._decide(pend_t, pend_bgr, pend_gray)
        return [act] if act is not None else []

    def _decide(self, t: float, frame_bgr: np.ndarray, gray: np.ndarray) -> ScreenshotAction | None:
        if is_near_blank(gray):
            return None

        curr_dhash = compute_dhash(gray)

        # First slide ever
        if not self._saved:
            return self._emit_new(t, frame_bgr, gray, reason="new_scene", precomputed_dhash=curr_dhash)

        # Check revisit against all previously saved screenshots
        for entry in self._saved:
            if (curr_dhash - entry.dhash) <= self.cfg.dhash_revisit_threshold:
                # If it's literally the immediately preceding slide, ignore minor jitter
                if entry.shot.id == self._saved[-1].shot.id:
                    return None
                shot = Screenshot(
                    id=self._next_id,
                    t=t,
                    t_captured=t,
                    file=None,
                    dhash=str(curr_dhash),
                    reason="revisit",
                    revisit_of=entry.shot.id,
                )
                self._next_id += 1
                self._last_capture_t = t
                return ScreenshotAction(action="revisit", screenshot=shot, target_id=entry.shot.id)

        last_entry = self._saved[-1]
        d_last = frame_distance(gray, last_entry.gray)
        dhash_dist = curr_dhash - last_entry.dhash
        t_slide = float(self.cfg.t_slide or 0.25)

        if d_last > t_slide or dhash_dist > self.cfg.dhash_slide_threshold:
            return self._emit_new(t, frame_bgr, gray, reason="new_scene", precomputed_dhash=curr_dhash)

        # Incremental PPT bullet animation (build_update)
        if self.cfg.build_update and d_last > float(self.cfg.t_change or 0.04):
            curr_edges = compute_edges(gray)
            if is_build_update(
                last_entry.edges,
                curr_edges,
                edge_increase_ratio=self.cfg.edge_increase_ratio,
                edge_retain_ratio=self.cfg.edge_retain_ratio,
            ):
                updated_shot = Screenshot(
                    id=last_entry.shot.id,
                    t=last_entry.shot.t,  # Keep original insertion timestamp!
                    t_captured=t,
                    file=last_entry.shot.file,
                    dhash=str(curr_dhash),
                    reason="build_update",
                    replaces=last_entry.shot.id,
                )
                last_entry.shot = updated_shot
                last_entry.gray = gray
                last_entry.dhash = curr_dhash
                last_entry.edges = curr_edges
                self._last_capture_t = t
                return ScreenshotAction(
                    action="replace_last",
                    screenshot=updated_shot,
                    frame_bgr=frame_bgr,
                    target_id=last_entry.shot.id,
                )

        return None

    def _emit_new(
        self,
        t: float,
        frame_bgr: np.ndarray,
        gray: np.ndarray,
        reason: Literal["new_scene", "dynamic"],
        precomputed_dhash: imagehash.ImageHash | None = None,
    ) -> ScreenshotAction:
        dhash = precomputed_dhash or compute_dhash(gray)
        edges = compute_edges(gray)
        shot = Screenshot(
            id=self._next_id,
            t=t,
            t_captured=t,
            file=None,
            dhash=str(dhash),
            reason=reason,
        )
        self._next_id += 1
        self._saved.append(_SavedEntry(shot=shot, gray=gray, dhash=dhash, edges=edges))
        self._last_capture_t = t
        return ScreenshotAction(action="save_new", screenshot=shot, frame_bgr=frame_bgr)
