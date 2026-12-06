"""Gate: sound/picture sync (rule: a piece must be exactly as long as its timeline; drift accumulates silently otherwise).
Checks:
  1. video and audio stream lengths against each other (<= AV_DIFF 0.10 s)
  2. both streams start together (start_time difference <= LIMIT 0.05 s, about 1.5 frames at 30 fps)
  3. frame count against duration (a dropped/duplicated frame run shows here)
  4. optional: the file's duration equals an expected length (e.g. the cut voice) within +-LIMIT
"""
from __future__ import annotations

from . import common as O

LIMIT = 0.05
AV_DIFF = 0.10


def check(video, expected_s: float | None = None, limit: float = LIMIT, av_diff: float = AV_DIFF, **_) -> dict:
    pr = O.probe(video)
    v, a = pr["video"], pr["audio"]
    if not v:
        return O.result("sync", O.FAILED, "no video stream", reasons=["no video stream"])
    reasons: list[str] = []
    notes: list[str] = []
    numbers = dict(video_s=round(v["duration"], 3), audio_s=round(a["duration"], 3) if a else None, file_s=round(pr["duration"], 3))
    if not a:
        reasons.append("no audio stream")
    else:
        diff = a["duration"] - v["duration"]
        numbers["audio_minus_video_s"] = round(diff, 3)
        if abs(diff) > av_diff:
            reasons.append("audio stream %.3f s, video %.3f s (%+.3f s); the extra part is cut off or empty" % (a["duration"], v["duration"], diff))
        sd = a["start"] - v["start"]
        numbers["start_diff_s"] = round(sd, 3)
        if abs(sd) > limit:
            reasons.append("streams do not start together: audio %.3f s, video %.3f s (%+.3f s)" % (a["start"], v["start"], sd))
    if v["frames"] and v["fps"]:
        expected = v["duration"] * v["fps"]
        numbers["frame_count"] = v["frames"]
        if abs(v["frames"] - expected) > 1.5:
            reasons.append("frame count %d, duration x fps = %.1f (frames dropped or duplicated)" % (v["frames"], expected))
    else:
        notes.append("frame count not in the container: the frame-count check did not run")
    if expected_s is not None:
        numbers.update(expected_s=round(expected_s, 3), expected_diff_s=round(pr["duration"] - expected_s, 3))
        if abs(pr["duration"] - expected_s) > limit:
            reasons.append("file %.3f s, expected %.3f s (%+.3f s); everything after drifts by that much" % (pr["duration"], expected_s, pr["duration"] - expected_s))
    else:
        notes.append("no expected length given: only the stream checks ran")
    if reasons:
        return O.result("sync", O.FAILED, "%d problems" % len(reasons), numbers, reasons, notes=notes)
    summary = "video %.3f s, audio %.3f s" % (v["duration"], a["duration"])
    if "expected_diff_s" in numbers:
        summary += ", %+.3f s against the expected length" % numbers["expected_diff_s"]
    return O.result("sync", O.PASSED, summary, numbers, [], notes=notes)
