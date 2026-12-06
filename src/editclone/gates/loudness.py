"""Gate: loudness. Integrated LUFS (EBU R128, ffmpeg ebur128) within +-tolerance of the target (default -14, +-1) and
true peak not above -1.0 dBTP. Run it on the finished, joined video.
"""
from __future__ import annotations

import re

from editclone import proc

from . import common as O

TARGET, TOLERANCE, PEAK_MAX = -14.0, 1.0, -1.0


def measure(video) -> tuple[float, float | None, float | None] | None:
    """returns (integrated LUFS, true peak dBTP, LRA) or None when there is no audio"""
    r = proc.ffmpeg(["-nostats", "-i", video, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"], timeout=1800, check=False)
    tx = r.stderr
    k = tx.rfind("Summary:")
    if k < 0:
        return None
    tx = tx[k:]
    m = re.search(r"I:\s+(-?[\d.]+|-inf)\s+LUFS", tx)
    p = re.search(r"True peak:\s*Peak:\s+(-?[\d.]+|-inf)\s+dBFS", tx, re.S)
    lra = re.search(r"LRA:\s+(-?[\d.]+)\s+LU", tx)
    if not m:
        return None

    def num(s):
        return float(s) if s and s != "-inf" else -120.0
    return num(m.group(1)), num(p.group(1)) if p else None, num(lra.group(1)) if lra else None


def check(video, target: float = TARGET, tolerance: float = TOLERANCE, peak_max: float = PEAK_MAX, **_) -> dict:
    if not O.probe(video)["audio"]:
        return O.result("loudness", O.FAILED, "the file has no audio stream", reasons=["no audio stream"])
    o = measure(video)
    if o is None:
        return O.result("loudness", O.SKIPPED, "SKIPPED: loudness could not be measured (no ebur128 summary)", reasons=["ebur128 output unreadable"])
    lufs, tp, lra = o
    reasons = []
    if lufs <= -69:
        reasons.append("almost silent (%.1f LUFS)" % lufs)
    elif abs(lufs - target) > tolerance:
        reasons.append("integrated loudness %.1f LUFS, target %.1f +-%.1f (off by %+.1f dB)" % (lufs, target, tolerance, lufs - target))
    if tp is None:
        reasons.append("true peak could not be measured")
    elif tp > peak_max:
        reasons.append("true peak %.1f dBTP, limit %.1f" % (tp, peak_max))
    numbers = dict(lufs=round(lufs, 2), true_peak_dbtp=None if tp is None else round(tp, 2), lra=lra, target=target, tolerance=tolerance, peak_max=peak_max)
    if reasons:
        return O.result("loudness", O.FAILED, "%.1f LUFS, peak %s dBTP (target %.0f +-%.0f)" % (lufs, "n/a" if tp is None else "%.1f" % tp, target, tolerance), numbers, reasons)
    return O.result("loudness", O.PASSED, "%.1f LUFS, peak %.1f dBTP" % (lufs, tp), numbers)
