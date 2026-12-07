"""Exercise the two passes with real JPEGs, synthetic host responses and independent truth."""
import base64
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from editclone import cache, proc
from editclone.cli import main
from editclone.learn import coverage, frames, prepare
from tests.learn_library.learn_library_helpers import example, event, write_json
from tests.learn_prepare.learn_prepare_helpers import read_image


def response(path):
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    use = dict(type="tool_use", id="read", name="Read", input=dict(file_path=str(path.resolve())))
    result = dict(type="tool_result", tool_use_id="read", content=[
        dict(type="image", source=dict(type="base64", data=data))])
    return [dict(role="assistant", content=[use]), dict(role="user", content=[result])]


def receipts(path, images):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(dict(message=m)) for image in images for m in response(image)]
    path.write_text("\n".join(lines), encoding="utf-8")


@pytest.mark.slow
def test_two_pass_audit_and_resume(tmp_path, monkeypatch, capsys):
    work, video = tmp_path/"work", tmp_path/"survey.mkv"
    pictures = np.zeros((24, 64, 256, 3), np.uint8)
    for f, x in enumerate((0, 1, 3, 7, 15), 15):
        pictures[f, 24:40, 32+x:48+x] = 255
    cv2.putText(pictures[22], "X", (100,45), cv2.FONT_HERSHEY_SIMPLEX, .32, (255,255,255))
    proc.run([proc.tool("ffmpeg"), "-v","error","-f","rawvideo","-pix_fmt","bgr24","-s","256x64",
              "-r","8","-i","-","-c:v","ffv1",video], stdin=pictures.tobytes(), timeout=30)

    def measurement(source_video, out, **kwargs):
        doc = example("measure")
        doc["source"].update(path=str(video), sha256=cache.file_sha256(video), width=256, height=64,
                             fps=8, duration_s=3, frames=24, has_audio=False)
        doc.update(shots=[dict(i=0,start_f=0,end_f=16,conf=1), dict(i=1,start_f=16,end_f=24,conf=1)],
                   motion=[], text=[], audio=None, speech=None, words_file=None, caption_groups=[])
        write_json(out/"measure.json", doc, "measure")
        return out/"measure.json"

    monkeypatch.setattr(prepare, "measure", measurement)
    assert main(["prepare",str(video),"--out",str(work),"--watch-mode","survey","--chunk-seconds","1.5","--no-speech"]) == 0
    prep = coverage.read(work/"prepare.json")
    assert prep["layout"]["tile_w"] == 192
    key = cache.file_sha256(work/"watch-coverage.json")
    audit = tmp_path/"host"
    monkeypatch.setenv("EDITCLONE_WATCH_AUDIT", str(audit))
    strips = {s["id"]:s for s in prep["strips"]}
    chunks = prep["chunks"]
    assert sum(c["end_f"]-c["start_f"] for c in chunks) > 24
    for chunk in chunks:
        cid = chunk["id"]
        obs = dict(schema="editmetry.observations/v1", source_sha256=prep["source"]["sha256"],
                   observer={"pass":1,"model":"test"}, chunk=cid, coverage_sha256=key,
                   start_f=chunk["start_f"],end_f=chunk["end_f"],events=[],notes="")
        if chunk is chunks[-1]:
            obs["closeups"] = [dict(start_f=15,end_f=23,roi=roi,reason="motion or small text")
                               for roi in [[0,.25,.375,.5],[.375,.25,.25,.5]]]
            obs["events"] = [event("blink", "graphic", 22,23)]
        write_json(work/"observations"/f"{cid}.json", obs)
        images = [work/strips[s][k] for s in chunk["strips"] for k in ("image","diff")]
        receipts(audit/key/cid/"survey.jsonl", images)
    assert main(["collate",str(work)]) == 0
    assert not (work/"learned-timeline.json").exists()
    pending = json.loads((work/"detail-requests.json").read_text())
    assert any(r["reason"] == "cut engine_only" and r["start_f"] == 15 for r in pending)
    strict = ["collate",str(work),"--require-coverage"]
    assert main(strict) == 1
    assert "open close-up" in capsys.readouterr().err
    for c in chunks:
        images = []
        for r in pending:
            if r["chunk"] != c["id"]:
                continue
            sheets = frames.frames(work,r["start_f"],r["end_f"],roi=r["roi"])
            if r["roi"] and r["roi"][0] == 0:
                sheet = read_image(sheets[0])
                # 1, 2, 4 and 8 px source shifts are all preserved at native scale.
                for f, x in enumerate((32,33,35,39,47),15):
                    slot = f-r["start_f"]
                    tile = sheet[36:68,slot*96:(slot+1)*96]
                    assert np.flatnonzero(tile[16,:,0] > 200)[0] == x
            elif r["roi"]:
                sheet = read_image(sheets[0])
                slot = 22-r["start_f"]
                assert sheet[36:68,slot*64:(slot+1)*64].max() > 180
            images.extend(sheets)
            status = "rejected" if r["reason"] == "single frame" else "resolved"
            review = dict(request=r["id"],status=status,finding="inspected fixture")
            if r["reason"] == "cut engine_only":
                review["event"] = event("confirmed", "cut", 16, 17)
            elif r["reason"] == "motion or small text":
                review["status"] = "uncertain"
            write_json(work/"reviews"/(r["id"]+".json"), review)
        assert images
        if c is chunks[-1]:
            assert len(set(images)) >= 2
        receipts(audit/key/c["id"]/"detail.jsonl", images)
    assert main(strict) == 0
    timeline = coverage.read(work/"learned-timeline.json")
    assert timeline["survey_review"]["presented_frames"] == 24
    assert [(e["kind"], e["start_f"]) for e in timeline["events"]] == [("cut",16)]
    assert timeline["crosscheck"]["cut"]["matched"] == 1
    assert {r["status"] for r in timeline["survey_review"]["decisions"]} == {"resolved","rejected","uncertain"}
    saved = (work/"learned-timeline.json").read_bytes()
    assert main(strict) == 0 and (work/"learned-timeline.json").read_bytes() == saved
    check = ["verify",str(work/"learned-timeline.json"),"--require-coverage"]
    assert main(check) == 0
    last = chunks[-1]
    ledger = audit/key/last["id"]/"survey.jsonl"
    lines = ledger.read_bytes()
    records = lines.splitlines()
    ledger.write_bytes(b"\n".join(records[:-4]))
    assert main(check) == 1
    ledger.write_bytes(lines)
    path = work/"observations"/f"{last['id']}.json"
    observation = coverage.read(path)
    path.write_bytes((work/"observations"/f"{chunks[0]['id']}.json").read_bytes())
    assert main(check) == 1
    write_json(path, dict(observation, coverage_sha256="f"*64))
    assert main(["verify",str(path),"--require-coverage"]) == 1
    write_json(path, observation)
    monkeypatch.delenv("EDITCLONE_WATCH_AUDIT")
    assert main(check) == 1
    assert "24 frames prepared; presentation unverified" in capsys.readouterr().out
    monkeypatch.setenv("EDITCLONE_WATCH_AUDIT", str(audit))
    image = work/prep["strips"][-1]["image"]
    original = image.read_bytes()
    image.write_bytes(b"wrong source")
    assert main(check) == 1
    image.write_bytes(original)


def test_untrusted_attempts_are_not_receipts(tmp_path):
    image = tmp_path/"strip.jpg"
    image.write_bytes(b"strip")
    call, result = response(image)
    path = tmp_path/"host.jsonl"
    for messages in ([dict(role="assistant",content=[{"opened":str(image)}])], [result],
                     [call, dict(role="user",content=[dict(result["content"][0],is_error=True)])]):
        path.write_text("\n".join(map(json.dumps,messages)))
        assert coverage.image_responses(path) == set()
