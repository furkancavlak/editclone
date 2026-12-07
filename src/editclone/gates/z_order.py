"""Check the front object's opaque pixels against both isolated layers."""
import numpy as np

from . import common as O
from .visual import MissingEvidence, evaluate


def _measure(ev, index, c):
    required = 1 if c["end_f"] - c["start_f"] == 1 else 3
    streak = checked = 0
    first_bad = None
    uncertain = False
    worst = 0.
    for f, final in ev.frames(c):
        if any(a <= f < b for a, b in c.get("allow_overlap", [])):
            streak = 0
            continue
        front, back = (ev.layer(index, layer, f) for layer in (0, 1))
        # Translucent edges are deliberately outside the protected opaque interior.
        overlap = (front[..., 3] >= 248) & (back[..., 3] >= 248)
        checked += 1  # frames outside allow_overlap whose isolated layers were read (no overlap is measured evidence)
        if not overlap.any():
            streak = 0
            continue
        a, b = (im[..., :3][overlap].astype(float) for im in (front, back))
        pixels = final[overlap].astype(float)
        da, db = (np.max(abs(pixels-im), axis=1) for im in (a, b))
        reverse = (db <= 40) & (da-db > 16)
        correct = (da <= 40) & (db-da > 16)
        fraction = float(reverse.mean())
        worst = max(worst, fraction)
        if fraction > .10:
            if not streak:
                first_bad = (f, final.copy(), fraction)
            streak += 1
            if streak >= required:
                start, image, measured = first_bad
                return dict(status=O.FAILED, reason=f"rear layer covers protected area at frame {start}",
                            first_bad_f=start, reverse_fraction=measured, limit=.10, behind=c["behind"],
                            closeup=ev.snapshot(index, start, image), confidence=.9)
        else:
            uncertain |= float((~correct).mean()) > .10
            streak = 0
    if uncertain or checked < required:
        raise MissingEvidence("insufficient distinguishable settled pixels or frames")
    return dict(status=O.PASSED, checked_frames=checked, max_reverse_fraction=worst, limit=.10, confidence=.9)


def check(video, *, apply_log=None, **settings) -> dict:
    return evaluate("z_order", video, apply_log, _measure)
