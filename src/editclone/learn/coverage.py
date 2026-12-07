"""Frame coverage and independent evidence from successful host image-tool responses."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path

from editclone import cache, schema
from .frames import frames


def digest(document: dict) -> str:
    raw = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def read(path: Path) -> dict:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"expected an object in {path.name}")
    return doc


def manifest(work: Path, prep: dict) -> dict:
    schema.check(prep, "prepare")
    records = []
    capacity = prep["layout"]["cols"] * prep["layout"]["rows"]
    for strip in prep["strips"]:
        if strip["end_f"] - strip["start_f"] > capacity:
            raise ValueError(f"{strip['id']} has fewer tiles than claimed frames")
        record = {k: strip[k] for k in ("id", "start_f", "end_f")}
        for k in ("image", "diff"):
            record[k] = cache.file_sha256(work / strip[k])
        records.append(record)
    for c in prep["chunks"]:
        if not 0 <= c["start_f"] <= c["core_start_f"] < c["core_end_f"] <= c["end_f"] <= prep["source"]["frames"]:
            raise ValueError(f"{c['id']} is outside the prepared frame range")
        ids = [s["id"] for s in records if s["start_f"] < c["end_f"] and s["end_f"] > c["start_f"]]
        if c["strips"] != ids or len(set(ids)) != len(ids):
            raise ValueError(f"{c['id']} does not include exactly the overlapping strips")
    return dict(schema="editmetry.watch-coverage/v1", prepare_sha256=digest(prep),
                source_sha256=prep["source"]["sha256"], frames=prep["source"]["frames"], strips=records)


def write_manifest(work: Path, prep: dict) -> None:
    doc = manifest(work, prep)
    schema.check(doc, "watch-coverage")
    (work / "watch-coverage.json").write_text(json.dumps(doc, indent=1), encoding="utf-8", newline="\n")


class Audit:
    """Trust the host's read-only transcript directory, never receipts provided by a watcher."""
    def __init__(self, work: Path, prep: dict):
        self.work = work.resolve()
        self.prep = prep
        path = work / "watch-coverage.json"
        if not path.is_file() or read(path) != manifest(work, prep):
            raise ValueError("prepared strip manifest missing or changed")
        self.key = cache.file_sha256(path)
        self.frames = prep["source"]["frames"]
        self.responses: dict[tuple, set] = {}
        self.verified_closeups: dict[tuple, list[Path]] = {}

    def presented(self, chunk: str, phase: str, paths: list[Path]) -> None:
        key = (chunk, phase)
        if key not in self.responses:
            folder = os.environ.get("EDITCLONE_WATCH_AUDIT")
            if not folder:
                raise ValueError(f"{self.frames} frames prepared; presentation unverified (no host transcript)")
            path = (Path(folder) / self.key / chunk / f"{phase}.jsonl").resolve()
            if path.is_relative_to(self.work) or not path.is_file():
                raise ValueError(f"{self.frames} frames prepared; presentation unverified for {chunk}/{phase}")
            self.responses[key] = image_responses(path)
        for path in paths:
            if (path.resolve(), cache.file_sha256(path)) not in self.responses[key]:
                raise ValueError(f"{chunk}/{phase}: presentation unverified for {path.name}")

    def survey(self, obs: dict) -> None:
        if obs.get("coverage_sha256") != self.key:
            raise ValueError(f"{obs['chunk']}: stale or missing coverage_sha256")
        chunk = next(c for c in self.prep["chunks"] if c["id"] == obs["chunk"])
        ids = set(chunk["strips"])
        self.presented(chunk["id"], "survey", [self.work/s[k] for s in self.prep["strips"]
                                               if s["id"] in ids for k in ("image", "diff")])

    def detail(self, request: dict) -> dict:
        path = self.work / "reviews" / (request["id"] + ".json")
        if not path.is_file():
            raise ValueError(f"open close-up {request['id']}: {request['reason']}")
        review = read(path)
        if (review.get("request") != request["id"] or review.get("status") not in ("resolved", "uncertain", "rejected")
                or not isinstance(review.get("finding"), str) or not review["finding"].strip()):
            raise ValueError(f"invalid review for {request['id']}")
        a, b, roi = request["start_f"], request["end_f"], request["roi"]
        roi = tuple(roi) if roi is not None else None
        key = (a, b, roi)
        if key not in self.verified_closeups:
            self.verified_closeups[key] = frames(self.work, a, b, roi=roi, verify_only=True)
        self.presented(request["chunk"], "detail", self.verified_closeups[key])
        return review


def image_responses(transcript: Path) -> set:
    """Join host-recorded Read calls to successful results containing the actual image bytes."""
    calls = {}
    seen = set()
    with transcript.open(encoding="utf-8") as stream:
        for line in stream:
            record = json.loads(line)
            msg = record.get("message", record)
            blocks = msg.get("content")
            if not isinstance(blocks, list):
                continue
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                if msg.get("role") == "assistant" and block.get("type") == "tool_use" and block.get("name") == "Read":
                    path = Path(block["input"]["file_path"])
                    if path.is_absolute():
                        calls[block["id"]] = path.resolve()
                if msg.get("role") != "user" or block.get("type") != "tool_result" or block.get("is_error"):
                    continue
                path = calls.pop(block.get("tool_use_id"), None)
                if path is None or not isinstance(block.get("content"), list):
                    continue
                for image in block["content"]:
                    src = image.get("source", {})
                    if image.get("type") == "image" and src.get("type") == "base64":
                        raw = base64.b64decode(src["data"], validate=True)
                        seen.add((path, hashlib.sha256(raw).hexdigest()))
    return seen
