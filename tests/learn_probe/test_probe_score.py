from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
if str(FIXTURES) not in sys.path:
    sys.path.insert(0, str(FIXTURES))

import make_probe  # noqa: E402
import probe_score  # noqa: E402
from editmetry import proc  # noqa: E402


def _perfect() -> tuple[dict, dict]:
    truth = make_probe._truth((540, 960), 30)
    timeline = {
        "schema": "editmetry.learned-timeline/v1",
        "events": [
            {
                "id": f"e{index:04d}",
                "kind": event["kind"],
                "start_f": event["start_f"],
                "end_f": event["end_f"],
            }
            for index, event in enumerate(truth["events"], start=1)
        ],
    }
    return timeline, truth


def test_perfect_drop_small_and_shifted_scores() -> None:
    timeline, truth = _perfect()
    perfect = probe_score.score(timeline, truth)
    assert perfect["summary"] == {
        "caught": len(truth["events"]),
        "total": len(truth["events"]),
        "rate": 1.0,
        "median_start_error_f": 0.0,
        "worst_start_error_f": 0,
        "inventions": 0,
        "unmatched": 0,
        "vague_matches": 0,
    }

    drop_ids = {
        event["id"]
        for event in truth["events"]
        if event.get("magnitude_px", float("inf")) <= 2
    }
    kept = deepcopy(timeline)
    kept["events"] = [
        observed
        for observed, expected in zip(timeline["events"], truth["events"], strict=True)
        if expected["id"] not in drop_ids
    ]
    dropped = probe_score.score(kept, truth)
    for row in dropped["by_magnitude"]:
        assert row["caught"] == (0 if row["magnitude_px"] <= 2 else row["total"])

    shifted = deepcopy(timeline)
    for event in shifted["events"]:
        event["start_f"] += 5
        event["end_f"] += 5
    shifted_result = probe_score.score(shifted, truth)
    instant_total = sum(event["end_f"] - event["start_f"] == 1 for event in truth["events"])
    assert shifted_result["summary"]["caught"] <= len(truth["events"]) - instant_total
    assert shifted_result["summary"]["worst_start_error_f"] == 5


def test_five_inventions_and_vague_match() -> None:
    timeline, truth = _perfect()
    for index, (start, _end) in enumerate(truth["still"][:5], start=1):
        timeline["events"].append(
            {"id": f"invented-{index}", "kind": "graphic", "start_f": start + 8, "end_f": start + 10}
        )
    result = probe_score.score(timeline, truth)
    assert result["summary"]["inventions"] == 5
    assert result["summary"]["unmatched"] == 0

    vague = {"events": [dict(timeline["events"][0], kind="effect")]}
    vague_result = probe_score.score(vague, truth)
    assert vague_result["summary"]["caught"] == 1
    assert vague_result["summary"]["vague_matches"] == 1


def test_learned_timeline_and_observation_folder_cli(tmp_path: Path) -> None:
    timeline, truth = _perfect()
    timeline_path = tmp_path / "learned-timeline.json"
    truth_path = tmp_path / "probe.truth.json"
    timeline_path.write_text(json.dumps(timeline), encoding="utf-8")
    truth_path.write_text(json.dumps(truth), encoding="utf-8")
    script = FIXTURES / "probe_score.py"
    command = [sys.executable, script, timeline_path, truth_path, "--json"]
    learned_result = json.loads(proc.run(command, timeout=30).stdout)
    assert learned_result["summary"]["rate"] == 1.0

    observations = tmp_path / "observations"
    observations.mkdir()
    split = len(timeline["events"]) // 2
    (observations / "c01.json").write_text(json.dumps({"events": timeline["events"][:split]}), encoding="utf-8")
    (observations / "c02.json").write_text(json.dumps({"events": timeline["events"][split:]}), encoding="utf-8")
    folder_result = json.loads(proc.run([sys.executable, script, observations, truth_path, "--json"], timeout=30).stdout)
    assert folder_result == learned_result
