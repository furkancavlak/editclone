"""Gate: text readability at phone size. Samples frames (at least one per second, so a short reel is looked at all
along), runs EasyOCR on the full frame and again on the frame shrunk to PHONE_WIDTH (360 px wide: a vertical 1080x1920
reel is shown about that wide on a phone; a landscape frame too, when the phone is held upright).

Two rules, both scaled by the frame's SHORTER side (1080 for a vertical reel or a landscape 1920x1080 frame):
- SIZE: text whose measured ink height (top of the tallest letter to the bottom of the lowest, measured in the pixels of
  the OCR box, not the padded box itself) is below MIN_TEXT_PX (30 px at 1080, about 10 px on a 360 px phone) fails,
  unless it sits inside a placement the apply plan marked `"decorative": true` (read from apply-log.json).
- PHONE PASS: text found at full size that the phone-size pass cannot find again (no box overlapping it with a similar
  text) and whose box is at least MIN_HEIGHT (48 px at 1080) high is "on screen but not readable at that size".
The gate fails when at least one text (confidence >= 0.7, >= 3 letters/digits) breaks a rule.
No model download: EasyOCR runs with download_enabled=False; models missing -> SKIPPED (never a pass).
EasyOCR is an optional extra (`pip install editclone[ocr]`); its models live in EDITCLONE_EASYOCR_DIR (default: EasyOCR's
own ~/.EasyOCR/model).
"""
from __future__ import annotations

import difflib
import os
import pathlib

import numpy as np

from editclone import paths
from editclone.voice.repeats import norm

from . import common as O

FRAMES = 8            # minimum number of sample frames; a video longer than FRAMES seconds gets one per second
MIN_HEIGHT = 48       # px when the shorter side is 1080: a box this high must survive the phone-size pass
MIN_TEXT_PX = 30      # px of ink height when the shorter side is 1080 (~10 px on a 360 px phone): smaller text fails
CONFIDENCE = 0.7
PHONE_WIDTH = 360
_READER: dict = {}


def model_dir() -> pathlib.Path:
    return pathlib.Path(paths.setting("EASYOCR_DIR") or (pathlib.Path.home() / ".EasyOCR" / "model"))


def languages(lang: str | None) -> list[str]:
    return ["en"] if not lang or lang in ("en", "auto") else [lang, "en"]


def model_ready() -> tuple[bool, str]:
    try:
        import easyocr  # noqa: F401
    except ImportError:
        return False, "the easyocr package is not installed (optional extra: pip install editclone[ocr])"
    d = model_dir()
    if not (d / "craft_mlt_25k.pth").is_file():
        return False, "EasyOCR detector model craft_mlt_25k.pth not found in %s" % d
    return True, str(d)


def reader(lang: str | None):
    key = tuple(languages(lang))
    if key in _READER:
        return _READER[key]
    import easyocr
    gpu = False
    try:
        import torch
        gpu = bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001
        pass
    try:
        r = easyocr.Reader(list(key), gpu=gpu, model_storage_directory=str(model_dir()), download_enabled=False, verbose=False)
    except Exception:  # noqa: BLE001 - a GPU init failure retries on CPU; a missing recognizer raises from here
        r = easyocr.Reader(list(key), gpu=False, model_storage_directory=str(model_dir()), download_enabled=False, verbose=False)
    _READER[key] = r
    return r


def _box(b):
    xs, ys = [p[0] for p in b], [p[1] for p in b]
    return min(xs), min(ys), max(xs), max(ys)


def _iou(a, b) -> float:
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0, x1 - x0) * max(0, y1 - y0)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


def ink_height(img: np.ndarray, box) -> float | None:
    """height in px of the ink inside an OCR box: Otsu splits text from background (the class that holds most of the box's
    border is the background, so dark-on-light and light-on-dark both work); the longest run of rows that hold text is the
    line. None: nothing found."""
    import cv2
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    h, w = img.shape[:2]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    crop = img[y0:y1, x0:x1]
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY) if crop.ndim == 3 else crop
    if int(gray.max()) - int(gray.min()) < 24:
        return None
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    ink = mask > 0
    border = np.concatenate([ink[0], ink[-1], ink[:, 0], ink[:, -1]])
    if border.mean() > 0.5:
        ink = ~ink
    rows = ink.sum(axis=1) >= max(2, int(0.01 * ink.shape[1]))
    best = run = 0
    for on in rows:
        run = run + 1 if on else 0
        best = max(best, run)
    return float(best) if best >= 2 else None


def inspect_frame(img: np.ndarray, ocr=None, min_height: float = MIN_HEIGHT, lang: str | None = "tr", phone_width: int = PHONE_WIDTH,
                  min_text_px: float = MIN_TEXT_PX, decorative: bool = False):
    """one RGB frame -> (readable, unreadable, small). Each item {text, confidence, height_px, ink_px, ink_px_at_1080,
    phone_height_px, box, why?}. decorative: the frame is inside a placement marked decorative (no size rule)."""
    import cv2
    ocr = ocr or reader(lang)
    h, w = img.shape[:2]
    scale = min(w, h) / 1080.0
    f = max(1.0, w / float(phone_width))
    full = [(b, t, c) for b, t, c in ocr.readtext(img) if c >= CONFIDENCE and len(norm(t, lang)) >= 3]
    small_img = cv2.resize(img, (max(2, round(w / f)), max(2, round(h / f))), interpolation=cv2.INTER_AREA)
    phone = [(b, t, c) for b, t, c in ocr.readtext(small_img) if len(norm(t, lang)) >= 2]
    phone_boxes = [([x * f for x in _box(b)], t) for b, t, c in phone]
    readable, unreadable, small = [], [], []
    for b, t, c in full:
        k = _box(b)
        hh = k[3] - k[1]
        measured = ink_height(img, k)
        size = min(float(hh), measured) if measured is not None else float(hh)   # no ink found: the box, never smaller
        it = dict(text=t, confidence=round(float(c), 2), height_px=round(float(hh), 1), ink_px=round(size, 1),
                  ink_px_at_1080=round(size / scale, 1), phone_height_px=round(size / f, 1), box=[round(float(v)) for v in k])
        found = any(_iou(k, pk) > 0.2 and difflib.SequenceMatcher(None, norm(t, lang), norm(pt, lang)).ratio() >= 0.6 for pk, pt in phone_boxes)
        if size < min_text_px * scale:
            if decorative:
                small.append(dict(it, why="decorative placement"))
            else:
                unreadable.append(dict(it, why="too small: %.0f px at a 1080 shorter side, rule >= %.0f" % (size / scale, min_text_px)))
        elif found:
            readable.append(it)
        elif hh < min_height * scale:
            small.append(dict(it, why="not found again at phone width, box below %.0f px" % min_height))
        else:
            unreadable.append(dict(it, why="not found again at phone width"))
    return readable, unreadable, small


def decorative_spans(video, apply_log=None) -> list[tuple[float, float]]:
    """time spans (s) of placements the apply plan marked decorative, from apply-log.json (given, or next to the video)"""
    import json
    path = pathlib.Path(apply_log) if apply_log else pathlib.Path(video).with_name("apply-log.json")
    if not path.is_file():
        return []
    try:
        log = json.loads(path.read_text(encoding="utf-8"))
        fps = float((log.get("output") or {}).get("fps") or 30)
        return [(p["start_f"] / fps, p["end_f"] / fps) for p in log.get("placements", []) if p.get("decorative")]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def sample_times(duration: float, frames: int = FRAMES) -> list[float]:
    """at least `frames` samples and at least one per second, centred in equal slices"""
    import math
    n = max(int(frames), int(math.ceil(duration)))
    return [duration * (i + 0.5) / n for i in range(n)]


def check(video, frames: int = FRAMES, min_height: float = MIN_HEIGHT, lang: str | None = "tr", phone_width: int = PHONE_WIDTH,
          times: list[float] | None = None, min_text_px: float = MIN_TEXT_PX, apply_log=None, **_) -> dict:
    ok, why = model_ready()
    if not ok:
        return O.result("text", O.SKIPPED, "SKIPPED: OCR model missing (%s)" % why, reasons=[why])
    pr = O.probe(video)
    if not pr["video"]:
        return O.result("text", O.FAILED, "no video stream", reasons=["no video stream"])
    dur = pr["video"]["duration"]
    w, h = pr["video"]["w"], pr["video"]["h"]
    sample = times if times else sample_times(dur, frames)
    spans = decorative_spans(video, apply_log)
    try:
        ocr = reader(lang)
    except Exception as e:  # noqa: BLE001 - recognizer weights for this language missing
        return O.result("text", O.SKIPPED, "SKIPPED: OCR model missing (%s)" % str(e)[:160], reasons=[str(e)[:300]])
    n_readable = 0
    bad_all, small_all, looked = [], [], 0
    for t in sample:
        img = O.frame_at(video, t, w, h)
        if img is None:
            continue
        looked += 1
        deco = any(a <= t < b for a, b in spans)
        ok_, bad, small = inspect_frame(img, ocr, min_height, lang, phone_width, min_text_px, deco)
        n_readable += len(ok_)
        bad_all += [dict(it, t=round(t, 2)) for it in bad]
        small_all += [dict(it, t=round(t, 2)) for it in small]
    f = max(1.0, w / float(phone_width))
    numbers = dict(sample_frames=len(sample), frames_read=looked, readable=n_readable, unreadable=len(bad_all), small_text=len(small_all),
                   phone_width_px=round(w / f), min_height_px=round(min_height * min(w, h) / 1080.0, 1),
                   min_text_px=round(min_text_px * min(w, h) / 1080.0, 1), decorative_spans=len(spans))
    extra = dict(unreadable=bad_all, small=small_all[:40], times=[round(t, 2) for t in sample],
                 thresholds=dict(min_height_px_at_1080_short_side=min_height, min_text_px_at_1080_short_side=min_text_px,
                                 confidence=CONFIDENCE, phone_width_px=phone_width))
    if looked == 0:
        return O.result("text", O.SKIPPED, "SKIPPED: no frame could be read", numbers, ["no frame decoded"], **extra)
    if bad_all:
        reasons = ['%s: "%s" %s (ink %.0f px, %.1f px on the phone)' % (
            O.ts(i["t"]), i["text"], i["why"], i["ink_px"], i["phone_height_px"]) for i in bad_all]
        return O.result("text", O.FAILED, "%d texts not readable at phone size" % len(bad_all), numbers, reasons, **extra)
    return O.result("text", O.PASSED, "%d sample frames: %d texts readable at phone size, none too small or unreadable (%d small or decorative texts listed as information)" % (
        looked, n_readable, len(small_all)), numbers, [], **extra)
