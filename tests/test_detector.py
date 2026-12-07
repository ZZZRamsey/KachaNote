import cv2
import numpy as np

from vnote.config import VisionConfig
from vnote.vision.detector import ScreenshotDetector


def _make_slide_a() -> np.ndarray:
    img = np.full((360, 640, 3), (245, 247, 250), dtype=np.uint8)
    cv2.rectangle(img, (20, 20), (620, 80), (37, 99, 235), -1)
    cv2.putText(img, "Slide 1: Intro", (40, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
    cv2.rectangle(img, (40, 110), (300, 320), (200, 220, 255), -1)
    cv2.putText(img, "- Point A", (55, 160), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (20, 20, 20), 2)
    cv2.putText(img, "- Point B", (55, 210), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (20, 20, 20), 2)
    return img


def _make_slide_b() -> np.ndarray:
    img = np.full((360, 640, 3), (30, 41, 59), dtype=np.uint8)
    cv2.circle(img, (480, 190), 110, (56, 189, 248), -1)
    cv2.rectangle(img, (30, 140), (310, 310), (248, 250, 252), -1)
    cv2.putText(img, "Slide 2: Arch", (40, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (255, 255, 255), 2)
    cv2.putText(img, "Pipeline", (60, 230), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (15, 23, 42), 2)
    return img


def test_detector_slide_change_and_revisit():
    cfg = VisionConfig(sensitivity="mid", fps=2.0, min_gap=2.0)
    det = ScreenshotDetector(cfg)

    slide1 = _make_slide_a()
    slide2 = _make_slide_b()

    actions = []
    # Slide 1 stable for 3 seconds (t = 0.0 .. 2.5)
    for i in range(6):
        actions.extend(det.process_frame(i * 0.5, slide1))

    # Flip to Slide 2 at t = 3.0 .. 6.0
    for i in range(6, 13):
        actions.extend(det.process_frame(i * 0.5, slide2))

    # Flip back to Slide 1 at t = 6.5 .. 9.5 (revisit)
    for i in range(13, 20):
        actions.extend(det.process_frame(i * 0.5, slide1))

    actions.extend(det.finalize())

    new_scenes = [a for a in actions if a.action == "save_new"]
    revisits = [a for a in actions if a.action == "revisit"]
    assert len(new_scenes) == 2
    assert len(revisits) == 1
    assert revisits[0].target_id == new_scenes[0].screenshot.id
