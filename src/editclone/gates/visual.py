"""Read the encoded output and its matching, content-bound object samples."""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import cv2
import numpy as np

from editclone import cache, proc, schema
from editclone.apply.object_trace import window
from editclone.learn.tiles import crop_box
from . import common as O


class MissingEvidence(ValueError):
    pass


def read_log(path) -> dict:
    if not path:
        return {}
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("invalid apply log")
    return data


class Evidence:
    def __init__(self, video: str, log_path):
        log = read_log(log_path)
        if not log.get("visual_checks"):
            raise MissingEvidence("no approved visual checks in apply log")
        self.video = video
        self.path = Path(log_path).parent / "object-trace" / "trace.json"
        if log.get("object_trace") != "object-trace/trace.json" or cache.file_sha256(self.path) != log.get("trace_sha256"):
            raise MissingEvidence("object trace does not match apply log")
        doc = read_log(self.path)
        schema.check(doc, "object-trace")
        if not (doc["video_sha256"] == log["video_sha256"] == cache.file_sha256(video)
                and doc["plan_sha256"] == log["plan_sha256"] and doc["checks"] == log["visual_checks"]):
            raise MissingEvidence("plan, trace or encoded video digest mismatch")
        self.checks = doc["checks"]
        self.info = O.probe(video)["video"]
        if not self.info or not self.info.get("frames"):
            raise MissingEvidence("cannot count the encoded video's frames")
        self.samples = {(s["check"], s["layer"], s["f"]): s for s in doc["samples"]}

    def layer(self, i: int, layer: int, f: int) -> np.ndarray:
        s = self.samples.get((i, layer, f))
        if not s:
            raise MissingEvidence(f"missing layer {layer} at frame {f}")
        path = self.path.parent / s["image"]
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != s["sha256"]:
            raise MissingEvidence(f"changed object trace at frame {f}")
        png = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
        if png is None or png.ndim != 3 or png.shape[2] != 4:
            raise MissingEvidence(f"invalid layer at frame {f}")
        return cv2.cvtColor(png, cv2.COLOR_BGRA2RGBA)

    def frames(self, check: dict):
        """Stream exact presentation-order frames without timestamp seek or fallback."""
        w, h = self.info["w"], self.info["h"]
        x, y, right, bottom = crop_box(w, h, tuple(check["roi"]))
        span = window(check, self.info["frames"])
        graph = (f"trim=start_frame={span.start}:end_frame={span.stop},format=rgb24,"
                 f"crop={right-x}:{bottom-y}:{x}:{y}")
        cmd = [proc.tool("ffmpeg"), "-v", "error", "-nostdin", "-i", self.video, "-map", "0:v:0", "-an",
               "-vf", graph, "-fps_mode:v", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
        p = proc.popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        size = (bottom-y) * (right-x) * 3
        try:
            for f in span:
                data = p.stdout.read(size)
                if len(data) != size:
                    raise MissingEvidence(f"missing encoded frame {f}")
                yield f, np.frombuffer(data, np.uint8).reshape(bottom-y, right-x, 3)
            try:
                code = p.wait(timeout=60)
            except subprocess.TimeoutExpired as err:
                raise MissingEvidence("decoder did not finish") from err
            if code:
                raise MissingEvidence(p.stderr.read().decode("utf-8", "replace")[-400:])
        finally:
            p.kill()
            p.wait()
            p.stdout.close()
            p.stderr.close()

    def snapshot(self, index: int, f: int, im: np.ndarray) -> str:
        path = self.path.parent / f"observed-{index}-{f}.png"
        ok, data = cv2.imencode(".png", cv2.cvtColor(im, cv2.COLOR_RGB2BGR))
        if not ok:
            raise OSError("cannot encode gate evidence")
        path.write_bytes(data.tobytes())
        return str(path)


def evaluate(name, video, apply_log, measure) -> dict:
    reports = []
    try:
        ev = Evidence(video, apply_log)
        for index, c in enumerate(ev.checks):
            if c["kind"] != name:
                continue
            try:
                report = measure(ev, index, c)
            except Exception as err:  # one unmeasurable check is SKIPPED; it never hides another check's FAILED
                report = dict(status=O.SKIPPED, reason=f"{type(err).__name__}: {err}", confidence=0)
            reports.append(dict(object=c["object"], placement=c["placement"], roi=c["roi"], **report))
    except (OSError, ValueError, KeyError, TypeError) as err:
        return O.result(name, O.SKIPPED, str(err))
    if not reports:
        return O.result(name, O.SKIPPED, "no approved checks for this gate")
    status = next((s for s in (O.FAILED, O.SKIPPED) if any(r["status"] == s for r in reports)), O.PASSED)
    reasons = [f"{r['object']}: {r['reason']}" for r in reports if r["status"] != O.PASSED]
    return O.result(name, status, f"{len(reports)} approved check(s)", reasons=reasons, checks=reports)
