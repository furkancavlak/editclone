"""Gate: text readability at phone size. Samples frames, runs EasyOCR on the full frame and again on the frame shrunk to
PHONE_WIDTH (360 px wide: a vertical 1080x1920 reel is shown about that wide on a phone; a landscape frame too, when the
phone is held upright); text found at full size that the phone-size pass cannot find again (no box overlapping it with a
similar text) is "on screen but not readable at that size".
Only text MEANT to be read counts: boxes lower than MIN_HEIGHT (48 px when the frame's SHORTER side is 1080, scaled with
that side) are incidental text of a screen recording (menus, labels) and are listed as information (`small`), not failure.
Lower --min-height to hold small designed captions to the rule too (it will then also flag recorded interface text).
The gate fails when at least one such text (confidence >= 0.7, >= 3 letters/digits) is not readable at phone size.
No model download: EasyOCR runs with download_enabled=False; models missing -> SKIPPED (never a pass).
EasyOCR is an optional extra (`pip install editmetry[ocr]`); its models live in EDITMETRY_EASYOCR_DIR (default: EasyOCR's
own ~/.EasyOCR/model).
"""
from __future__ import annotations

import difflib
import os
import pathlib

import numpy as np

from editmetry.voice.repeats import norm

from . import common as O

FRAMES = 8
MIN_HEIGHT = 48       # px when the shorter side is 1080: below this = incidental text (menus, labels), information only
CONFIDENCE = 0.7
PHONE_WIDTH = 360
_READER: dict = {}


def model_dir() -> pathlib.Path:
    return pathlib.Path(os.environ.get("EDITMETRY_EASYOCR_DIR") or (pathlib.Path.home() / ".EasyOCR" / "model"))


def languages(lang: str | None) -> list[str]:
    return ["en"] if not lang or lang in ("en", "auto") else [lang, "en"]


def model_ready() -> tuple[bool, str]:
    try:
        import easyocr  # noqa: F401
    except ImportError:
        return False, "the easyocr package is not installed (optional extra: pip install editmetry[ocr])"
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


def inspect_frame(img: np.ndarray, ocr=None, min_height: float = MIN_HEIGHT, lang: str | None = "tr", phone_width: int = PHONE_WIDTH):
    """one RGB frame -> (readable, unreadable, small). Each item {text, confidence, height_px, phone_height_px, box}."""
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
        it = dict(text=t, confidence=round(float(c), 2), height_px=round(float(hh), 1), phone_height_px=round(float(hh) / f, 1),
                  box=[round(float(v)) for v in k])
        found = any(_iou(k, pk) > 0.2 and difflib.SequenceMatcher(None, norm(t, lang), norm(pt, lang)).ratio() >= 0.6 for pk, pt in phone_boxes)
        if found:
            readable.append(it)
        elif hh < min_height * scale:
            small.append(it)
        else:
            unreadable.append(it)
    return readable, unreadable, small


def check(video, frames: int = FRAMES, min_height: float = MIN_HEIGHT, lang: str | None = "tr", phone_width: int = PHONE_WIDTH,
          times: list[float] | None = None, **_) -> dict:
    ok, why = model_ready()
    if not ok:
        return O.result("text", O.SKIPPED, "SKIPPED: OCR model missing (%s)" % why, reasons=[why])
    pr = O.probe(video)
    if not pr["video"]:
        return O.result("text", O.FAILED, "no video stream", reasons=["no video stream"])
    dur = pr["video"]["duration"]
    w, h = pr["video"]["w"], pr["video"]["h"]
    sample = times if times else [dur * (i + 0.5) / frames for i in range(frames)]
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
        ok_, bad, small = inspect_frame(img, ocr, min_height, lang, phone_width)
        n_readable += len(ok_)
        bad_all += [dict(it, t=round(t, 2)) for it in bad]
        small_all += [dict(it, t=round(t, 2)) for it in small]
    f = max(1.0, w / float(phone_width))
    numbers = dict(sample_frames=len(sample), frames_read=looked, readable=n_readable, unreadable=len(bad_all), small_text=len(small_all),
                   phone_width_px=round(w / f), min_height_px=round(min_height * min(w, h) / 1080.0, 1))
    extra = dict(unreadable=bad_all, small=small_all[:40], times=[round(t, 2) for t in sample],
                 thresholds=dict(min_height_px_at_1080_short_side=min_height, confidence=CONFIDENCE, phone_width_px=phone_width))
    if looked == 0:
        return O.result("text", O.SKIPPED, "SKIPPED: no frame could be read", numbers, ["no frame decoded"], **extra)
    if bad_all:
        reasons = ['%s: "%s" is on screen but not readable at phone size (text %.0f px high, %.1f px on the phone)' % (
            O.ts(i["t"]), i["text"], i["height_px"], i["phone_height_px"]) for i in bad_all]
        return O.result("text", O.FAILED, "%d texts not readable at phone size" % len(bad_all), numbers, reasons, **extra)
    return O.result("text", O.PASSED, "%d sample frames: %d texts readable at phone size, none unreadable (%d small interface texts listed as information)" % (
        looked, n_readable, len(small_all)), numbers, [], **extra)
