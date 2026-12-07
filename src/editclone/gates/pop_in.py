"""Measure a planned entrance in the final picture using its settled appearance."""
import cv2
import numpy as np

from . import common as O
from .visual import MissingEvidence, evaluate


def _measure(ev, index, c):
    start, end = c["start_f"], c["end_f"]
    entry = c["entry"]
    if entry in ("hard", "flash"):
        ev.layer(index, 0, start)
        return dict(status=O.PASSED, reason=f"{entry} entry explicitly permitted", confidence=1)
    if start < 3 or end + 3 > ev.info["frames"] or end - start < 3:
        raise MissingEvidence("need three baseline, entry and settled frames")

    # Use the isolated settled layer for identification, not its rendered trajectory.
    sample = ev.layer(index, 0, end)
    opaque = sample[..., 3] >= 248
    if opaque.sum() < 12:
        raise MissingEvidence("too few opaque settled pixels")
    colors = sample[..., :3][opaque].astype(np.float32)
    color = np.median(colors, axis=0)
    if np.percentile(np.max(abs(colors-color), axis=1), 80) > 38:
        raise MissingEvidence("settled appearance has no distinguishable dominant color")

    baseline = []
    areas, centers = [], []
    for f, picture in ev.frames(c):
        if f < start:
            baseline.append(picture)
            continue
        if f == start:
            bg = np.median(baseline, axis=0).astype(np.float32)
            border = np.ones(opaque.shape, bool)
            border[2:-2, 2:-2] = False
            if np.mean(np.max(np.ptp(np.asarray(baseline, dtype=np.float32), axis=0), axis=2) > 32) > .12:
                raise MissingEvidence("unstable pre-entry background")
        delta = picture.astype(np.float32) - bg
        # Compensate a global light change. Moving/cut backgrounds are ambiguous.
        shift = np.median(delta[border], axis=0)
        if np.mean(np.max(abs(delta[border]-shift), axis=1) > 45) > .35 or abs(shift).max() > 60:
            raise MissingEvidence("camera or background changed across the entry")
        local = bg + shift
        axis = color - local
        norm = (axis * axis).sum(axis=2)
        projected = np.clip(((picture-local)*axis).sum(axis=2) / np.maximum(norm, 1), 0, 1)
        residual = np.max(abs(picture-local-projected[..., None]*axis), axis=2)
        weight = np.where((norm > 45**2) & (residual < 32) & (projected > .10), projected, 0)
        mass = float(weight.sum())
        areas.append(mass)
        m = cv2.moments(weight.astype(np.float32))
        centers.append((m["m10"]/mass, m["m01"]/mass) if mass else (0., 0.))
    settled = float(np.median(areas[-3:]))
    reference_area = int(opaque.sum())
    if settled < .15 * reference_area:
        visible = np.flatnonzero(np.array(areas) >= .55 * reference_area)
        if len(visible) == 1:
            f = start + int(visible[0])
            for frame, picture in ev.frames(c):
                if frame == f:
                    return dict(status=O.FAILED, first_bad_f=f, reason="one-frame appearance without persistence",
                                visible_frames=1, expected_persistence=3, confidence=.85,
                                closeup=ev.snapshot(index, f, picture))
    if settled < .55 * opaque.sum() or settled > 1.5 * opaque.sum():
        raise MissingEvidence("settled pixels cannot be separated from the background")
    levels = np.array(areas) / settled
    visible = levels >= .15
    entry_count = end-start
    indices = np.flatnonzero(visible)
    if not len(indices):
        raise MissingEvidence("object never visible")
    first = int(indices[0])
    bad = None
    reason = ""
    travel = None
    for k in range(entry_count):
        if visible[k] and not visible[k+1] and (k == 0 or not visible[k-1]):
            bad, reason = k, "one-frame appearance"
            break
    if entry == "slide":
        dim = 0 if c["direction"] in ("left", "right") else 1
        sign = 1 if c["direction"] in ("right", "down") else -1
        expected = c["travel"] * ev.info[("w", "h")[dim]]
        settled_center = np.median(np.array(centers)[-3:], axis=0)
        travel = sign * (settled_center[dim] - centers[first][dim]) / expected
    if bad is None and levels[first] >= .90 and (entry == "fade" or travel < .70):
        bad, reason = first, "entered at settled size or opacity in one frame"
    metrics = dict(entry=entry, first_visible_f=start+first, first_area_ratio=float(levels[first]),
                   settled_area=settled, travel_ratio=None if travel is None else float(travel), confidence=.85)
    if bad is not None:
        f = start + bad
        for frame, picture in ev.frames(c):
            if frame == f:
                return dict(status=O.FAILED, first_bad_f=f, reason=reason, closeup=ev.snapshot(index, f, picture), **metrics)
    if first >= entry_count or not visible[-3:].all():
        raise MissingEvidence("entry or three-frame persistence unconfirmed")
    return dict(status=O.PASSED, **metrics)


def check(video, *, apply_log=None, **settings) -> dict:
    return evaluate("pop_in", video, apply_log, _measure)
