"""Build reproducible detail requests from the provisional timeline and survey notes."""
from __future__ import annotations

from .coverage import digest
from .tiles import crop_box


def requests(prep: dict, observations: list[dict], timeline: dict) -> list[dict]:
    source = prep["source"]
    chunks = prep["chunks"]
    revision = digest(dict(prepare=prep, observations=observations, provisional=timeline))
    pending = []

    def add(chunk, a, b, roi, reason, ids):
        if not 0 <= a < b <= source["frames"]:
            raise ValueError(f"invalid detail range {a}-{b}: {reason}")
        crop_box(source["width"], source["height"], roi)
        # Canonical floats match the frames CLI's parsed ROI and therefore its filenames.
        roi = list(map(float, roi)) if roi is not None else None
        req = dict(chunk=chunk, start_f=max(0, a-1), end_f=min(source["frames"], b+1),
                   roi=roi, reason=reason, event_ids=ids)
        req["id"] = digest(dict(revision=revision, request=req))[:24]
        pending.append(req)

    for c, obs in zip(chunks, observations, strict=True):
        for r in obs.get("closeups", []):
            if not c["start_f"] <= r["start_f"] < r["end_f"] <= c["end_f"]:
                raise ValueError("survey close-up outside its chunk")
            add(c["id"], r["start_f"], r["end_f"], r["roi"], r["reason"], [])
        # Deterministic spot check chosen outside known changes whenever possible.
        busy = [(r["start_f"], r["end_f"]) for r in c["attention"] + obs["events"]]
        quiet = [f for f in range(c["core_start_f"], c["core_end_f"]) if not any(a <= f < b for a, b in busy)]
        candidates = quiet or range(c["core_start_f"], c["core_end_f"])
        seed = int(digest(dict(source=source["sha256"], chunk=c["id"]))[:12], 16)
        f = candidates[seed % len(candidates)]
        add(c["id"], f, f+1, None, "quiet spot check" if quiet else "core spot check", [])

    for e in timeline["events"]:
        if e["unsure"] or e["end_f"] - e["start_f"] == 1:
            add(e["chunks"][0], e["start_f"], e["end_f"], e["box_norm"], e["unsure"] or "single frame", [e["id"]])
    kinds = {"cut": ("cut",), "motion": ("zoom", "pan", "shake"), "text": ("text_in", "text_out")}
    for kind, check in timeline["crosscheck"].items():
        for side in ("engine_only","watchers_only"):
            for item in check[side]:
                a, b = (item, item+1) if isinstance(item, int) else item
                c = next((c for c in chunks if c["core_start_f"] <= a < c["core_end_f"]), None)
                if c is None:
                    raise ValueError(f"crosscheck frame {a} lies outside every prepared chunk")
                ids = [e["id"] for e in timeline["events"] if side == "watchers_only" and e["kind"] in kinds[kind]
                       and e["start_f"] < b and a < e["end_f"]]
                add(c["id"], a, b, None, f"{kind} {side}", ids)
    return list({r["id"]:r for r in pending}.values())
