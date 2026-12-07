from __future__ import annotations

import cv2
import imagehash
import numpy as np
from PIL import Image
from skimage.metrics import structural_similarity as ssim


def preprocess_frame(
    frame_bgr: np.ndarray,
    compare_width: int = 640,
    roi: list[float] | None = None,
    masks: list[list[float]] | None = None,
) -> np.ndarray:
    """Apply optional ROI crop, mask out dynamic overlays, resize to compare_width, and grayscale."""
    h, w = frame_bgr.shape[:2]
    work = frame_bgr

    if roi is not None and len(roi) == 4:
        rx, ry, rw, rh = roi
        x0 = max(0, min(w - 1, int(round(rx * w))))
        y0 = max(0, min(h - 1, int(round(ry * h))))
        x1 = max(x0 + 1, min(w, int(round((rx + rw) * w))))
        y1 = max(y0 + 1, min(h, int(round((ry + rh) * h))))
        work = work[y0:y1, x0:x1]

    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)

    gh, gw = gray.shape[:2]
    if compare_width > 0 and gw > compare_width:
        scale = compare_width / float(gw)
        new_h = max(16, int(round(gh * scale)))
        gray = cv2.resize(gray, (compare_width, new_h), interpolation=cv2.INTER_AREA)

    if masks:
        mh, mw = gray.shape[:2]
        for mask in masks:
            if len(mask) != 4:
                continue
            mx, my, m_w, m_h = mask
            x0 = max(0, min(mw, int(round(mx * mw))))
            y0 = max(0, min(mh, int(round(my * mh))))
            x1 = max(x0, min(mw, int(round((mx + m_w) * mw))))
            y1 = max(y0, min(mh, int(round((my + m_h) * mh))))
            gray[y0:y1, x0:x1] = 0

    return gray


def frame_distance(gray_a: np.ndarray, gray_b: np.ndarray) -> float:
    """Compute perceptual distance d(a, b) = 1 - SSIM(a, b) in [0, ~1]."""
    if gray_a.shape != gray_b.shape:
        gray_b = cv2.resize(gray_b, (gray_a.shape[1], gray_a.shape[0]), interpolation=cv2.INTER_AREA)
    score = ssim(gray_a, gray_b, data_range=255)
    return float(max(0.0, 1.0 - score))


def compute_dhash(gray: np.ndarray) -> imagehash.ImageHash:
    """Compute 64-bit difference hash (dHash) for fast slide revisit deduplication."""
    pil_img = Image.fromarray(gray)
    return imagehash.dhash(pil_img)


def compute_edges(gray: np.ndarray) -> np.ndarray:
    """Compute binary Canny edge map used for PPT incremental build_update detection."""
    blurred = cv2.GaussianBlur(gray, (3, 3), 0)
    return cv2.Canny(blurred, 50, 150) > 0


def is_build_update(
    prev_edges: np.ndarray,
    curr_edges: np.ndarray,
    edge_increase_ratio: float = 0.05,
    edge_retain_ratio: float = 0.90,
) -> bool:
    """Detect PPT bullet-by-bullet build animation: content grows while existing edges stay."""
    prev_count = int(prev_edges.sum())
    curr_count = int(curr_edges.sum())
    if prev_count < 100:
        return False
    if curr_count <= prev_count * (1.0 + edge_increase_ratio):
        return False

    # Dilate current edges by 1px to tolerate slight compression jitter
    kernel = np.ones((3, 3), dtype=np.uint8)
    curr_dilated = cv2.dilate(curr_edges.astype(np.uint8), kernel, iterations=1) > 0
    retained = int((prev_edges & curr_dilated).sum())
    retain_frac = retained / float(prev_count)
    return retain_frac >= edge_retain_ratio


def is_near_blank(gray: np.ndarray) -> bool:
    """Detect pure black/white/solid transition frames."""
    return float(np.std(gray)) < 5.0
