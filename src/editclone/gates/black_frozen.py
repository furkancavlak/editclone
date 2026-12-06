"""Gate: black frames, dead (empty) frames and frozen stretches, reworked so a DELIBERATELY still card does not trip it.

  black  : frame mean luma < 10 and 99th percentile < 30 (0-255). Stretch >= BLACK_S (0.5 s) fails; a fade of up to 0.5 s is fine.
  empty  : > 98.8 % of the pixels within 28 levels of the median colour = nothing on screen. Stretch >= EMPTY_S (1.5 s) fails.
           A card with a title / a few words has well over 1.2 % non-background pixels, so it is not "empty".
  frozen : EVERY frame identical to the previous one (mean change < 0.05 and max change <= 6 on a ~192 px analysis frame
           that keeps the video's aspect ratio) for >= FROZEN_S (6.0 s) fails. A held card is normally 2-5 s; grain, a moving
           element, a blinking cursor or a running clock changes frames and never counts as frozen. Black/empty stretches are
           not also counted as frozen (they have their own rule).
Each failing stretch is reported with timestamps. Thresholds are arguments.
"""
from __future__ import annotations

import numpy as np

from . import common as O

FPS = 10
LONG_SIDE = 192
BLACK_S, EMPTY_S, FROZEN_S = 0.5, 1.5, 6.0


def check(video, black_s: float = BLACK_S, empty_s: float = EMPTY_S, frozen_s: float = FROZEN_S, **_) -> dict:
    pr = O.probe(video)
    if not pr["video"]:
        return O.result("black_frozen", O.FAILED, "the file has no video stream", reasons=["no video stream"])
    W, H = O.analysis_size(pr["video"]["w"], pr["video"]["h"], LONG_SIDE)
    step = 1.0 / FPS
    black, empty, frozen = [], [], []
    prev = None
    n = 0
    for _t, rgb in O.frames(video, FPS, W, H, pix="rgb24"):
        g = rgb.astype(np.float32).mean(axis=2)
        black.append(bool(g.mean() < 10 and np.percentile(g, 99) < 30))
        med = np.median(rgb.reshape(-1, 3), axis=0)
        filled = float((np.abs(rgb.astype(np.int16) - med).max(axis=2) > 28).mean())
        empty.append(filled < 0.012)
        if prev is None:
            frozen.append(False)
        else:
            d = np.abs(g - prev)
            frozen.append(bool(d.mean() < 0.05 and d.max() <= 6))
        prev = g
        n += 1
    if n == 0:
        return O.result("black_frozen", O.FAILED, "no frame could be decoded", reasons=["no frame decoded"])
    # stillness is only meaningful where the picture is not black/empty (those have their own rules)
    frozen = [d and not (s or b) for d, s, b in zip(frozen, black, empty)]
    b_st = O.stretches(black, step, black_s)
    # empty frames that are black are reported as black only
    e_st = O.stretches([b and not s for b, s in zip(empty, black)], step, empty_s)
    f_st = O.stretches(frozen, step, frozen_s)
    # a frozen stretch starts one frame earlier (the first frame equal to its predecessor started the hold)
    f_st = [(max(0.0, a - step), b) for a, b in f_st]
    reasons = []
    reasons += ["BLACK %s - %s (%.1f s)" % (O.ts(a), O.ts(b), b - a) for a, b in b_st]
    reasons += ["EMPTY (nothing on screen) %s - %s (%.1f s)" % (O.ts(a), O.ts(b), b - a) for a, b in e_st]
    reasons += ["FROZEN (identical frames) %s - %s (%.1f s)" % (O.ts(a), O.ts(b), b - a) for a, b in f_st]
    # still stretches that are allowed (held cards) are reported for information
    held = [(a - step if a else a, b) for a, b in O.stretches(frozen, step, 2.0) if b - a < frozen_s]
    numbers = dict(frames=n, analysis_size=[W, H], black_stretches=len(b_st), empty_stretches=len(e_st), frozen_stretches=len(f_st),
                   held_cards=len(held), longest_still_s=round(max([b - a for a, b in O.stretches(frozen, step, 0)] or [0]), 1))
    extra = dict(black=[[round(a, 2), round(b, 2)] for a, b in b_st], empty=[[round(a, 2), round(b, 2)] for a, b in e_st],
                 frozen=[[round(a, 2), round(b, 2)] for a, b in f_st], held=[[round(a, 2), round(b, 2)] for a, b in held],
                 thresholds=dict(black_s=black_s, empty_s=empty_s, frozen_s=frozen_s))
    if reasons:
        return O.result("black_frozen", O.FAILED, "%d problem stretches (black %d, empty %d, frozen %d)" % (len(reasons), len(b_st), len(e_st), len(f_st)),
                        numbers, reasons, **extra)
    return O.result("black_frozen", O.PASSED, "no black, empty or frozen stretch (%d frames, %d held cards allowed)" % (n, len(held)), numbers, [], **extra)
