"""Voice chain on synthetic data: retake finder (text only), cut plan, join gate, reviewed list, listening page, steps.
No speech model, no DeepFilterNet, no real recording: noise bursts stand in for words."""
from __future__ import annotations

import argparse
import json

import numpy as np
import pytest
import soundfile as sf

from editclone import cli, schema
from editclone.voice import cut as K
from editclone.voice import manual as M
from editclone.voice import page as H
from editclone.voice import repeats as R
from editclone.voice import steps as S
from editclone.voice import transcribe as D

SR = K.SR


def words_from(text: str, step: float = 0.4, gaps: dict | None = None) -> list[dict]:
    W, t = [], 0.0
    for i, w in enumerate(text.split()):
        t += (gaps or {}).get(i, 0.05)
        W.append(dict(w=w, a=round(t, 3), b=round(t + step, 3)))
        t += step
    return W


# ---------------------------------------------------------------- retake finder (text only)
def test_retake_keeps_the_last_take() -> None:
    W = words_from("Bu video çok güzel olacak Bu video çok güzel olacak ve izleyecek")
    cands, _kept = R.find(W)
    merged = R.merge(cands)
    assert len(merged) == 1 and (merged[0]["i"], merged[0]["j"]) == (0, 5) and merged[0]["confidence"] >= R.CUT_CONFIDENCE


def test_deliberate_repeat_is_kept_and_half_word_is_cut() -> None:
    W = words_from("bu çok çok önemli bir şey")
    cands, kept = R.find(W)
    assert not R.merge(cands) and kept and kept[0]["text"] == "çok"
    W2 = words_from("bunu yapa yapacağız hemen")
    m2 = R.merge(R.find(W2)[0])
    assert len(m2) == 1 and (m2[0]["i"], m2[0]["j"]) == (1, 2)     # broken-off "yapa" cut, "yapacağız" kept


def test_scripted_doubles_tek_tek_and_kare_kare_are_never_cut() -> None:
    W = words_from("Yapay zekâ burada her kareyi kare kare inceliyor hepsini tek tek çözüyor")
    cands, kept = R.find(W, lang="tr")
    assert [c for c in R.merge(cands) if c["confidence"] >= R.CUT_CONFIDENCE] == []
    assert {"kare", "tek"} <= {k["text"] for k in kept}                # listed as deliberate, not cut


def test_phrase_said_twice_with_almost_no_gap_is_flagged() -> None:
    # "Beni takip al, Beni takip al, sayfanı ..." with only 0.08 s between the takes
    W = words_from("Beni takip al, Beni takip al, sayfanı nasıl düzelteceğini", gaps={3: 0.08})
    m = R.merge(R.find(W, lang="tr")[0])
    assert len(m) == 1 and (m[0]["i"], m[0]["j"]) == (0, 3) and m[0]["confidence"] >= R.CUT_CONFIDENCE


def test_language_setting_changes_only_casing() -> None:
    assert R.norm("İYİ", "tr") == "iyi" and R.norm("IŞIK", "tr") == "ışık"
    assert R.norm("ISTANBUL", "en") == "istanbul"                      # no dotless ı outside Turkish
    assert R.norm("Café,", "fr") == "café"                              # letters outside a-z survive in other languages


def test_leftover_lists() -> None:
    W = words_from("yapay zeka ile bir video yapay zeka ile bir şey")
    assert R.ngram_repeats(W) and R.ngram_repeats(W)[0]["text"] == "yapay zeka ile"
    Wy = [dict(w="Her...", a=0, b=.3), dict(w="Her", a=.4, b=.7), dict(w="bölümün", a=.8, b=1.2)]
    assert R.half_words(Wy) == [0]


# ---------------------------------------------------------------- cut plan on synthetic speech-like audio
def synthetic_voice():
    """3 'words' (noise bursts, 0.4 s) separated by 1.2 s of silence, 0.8 s at the head and a 2 s tail"""
    rng = np.random.default_rng(0)
    burst = lambda: rng.normal(0, 0.1, int(0.4 * SR)).astype(np.float32)        # noqa: E731
    sil = lambda s: rng.normal(0, 0.0003, int(s * SR)).astype(np.float32)        # noqa: E731
    x = np.concatenate([sil(0.8), burst(), sil(1.2), burst(), sil(1.2), burst(), sil(2.0)])
    W = [dict(w="bir.", a=0.8, b=1.2), dict(w="iki,", a=2.4, b=2.8), dict(w="üç", a=4.0, b=4.4)]
    return x, W


def test_pause_tightening_and_gate() -> None:
    x, W = synthetic_voice()
    dur = len(x) / SR
    Z = K.Envelope(x, W)
    cuts, _kept = K.plan_cuts(W, Z, dur)
    cuts = K.apply_tail(cuts, W, 4.4, dur)
    out, joins, to_out, dropped = K.gated_render(x, dict(cuts=cuts), [], Z)
    assert not dropped and not any(K.join_gate(joins, Z).values())
    assert len(out) / SR < dur - 3.0                                   # head, two pauses and tail were tightened
    Wo = [(to_out(w["a"])[0], to_out(w["b"])[0]) for w in W]
    assert 0.05 <= Wo[1][0] - Wo[0][1] <= 0.20 and 0.04 <= Wo[2][0] - Wo[1][1] <= 0.20   # sentence end ~0.10, comma ~0.07
    assert abs(Wo[0][0] - 0.12) < 0.08                                 # head keeps 0.12 s
    assert len(out) / SR - Wo[2][1] <= 0.45                            # tail <= ~0.25 s after the last word (+ fade)


def test_gate_refuses_a_loud_edge() -> None:
    x = np.random.default_rng(2).normal(0, 0.1, SR * 4).astype(np.float32)        # speech everywhere, no silence
    Z = K.Envelope(x, [dict(w="a", a=0.1, b=3.9)])
    assert K.join_gate([dict(out_t=2.0, t0=1.0, t1=2.0, ids=[1])], Z)[0]


def test_level_and_model_check() -> None:
    x = (np.sin(np.arange(SR * 3) * 2 * np.pi * 220 / SR) * 0.05).astype(np.float32)
    y, _g = K.set_level(x, -23.0)
    assert abs(K.lufs(y) + 23.0) < 0.3 or float(np.abs(y).max()) >= 0.97
    ok, folder = D.model_ready("no-such-model-xyz")
    assert not ok and "faster-whisper-no-such-model-xyz" in folder               # reported, never downloaded


def test_built_in_loudness_matches_bs1770_reference_values() -> None:
    # a 997 Hz sine at -20 dBFS RMS (peak -17 dBFS) reads -20.0 LUFS mono +- 0.1 (K-weighting is ~0 dB at 1 kHz;
    # the -0.691 offset cancels the filter's gain there)
    t = np.arange(SR * 5) / SR
    x = (np.sin(2 * np.pi * 997 * t) * 10 ** (-20 / 20) * np.sqrt(2)).astype(np.float32)
    assert K._bs1770(x, SR) == pytest.approx(-20.0 + 0.0, abs=0.15)
    assert K._bs1770(np.zeros(SR * 2, np.float32), SR) == -70.0


def test_untranscribed_voice_and_voiced_middle() -> None:
    rng = np.random.default_rng(3)
    x = np.concatenate([rng.normal(0, .1, SR // 2), rng.normal(0, 3e-4, SR // 2), rng.normal(0, .1, SR),
                        rng.normal(0, 3e-4, SR // 2), rng.normal(0, .1, SR // 2)]).astype(np.float32)
    W = [dict(w="bir", a=0.0, b=0.5), dict(w="iki", a=2.5, b=3.0)]       # a second of unwritten sound between 1.0 and 2.0
    Z = K.Envelope(x, W)
    assert K.untranscribed_voice(Z, W) and abs(K.untranscribed_voice(Z, W)[0][0] - 0.5) < 0.01
    assert K.voiced_middle(Z, dict(w="ilk", a=0.55, b=1.9)) > 1.2        # stretched over silence: voiced middle is later


# ---------------------------------------------------------------- reviewed list (manual.json)
RNG = np.random.default_rng(7)


def speech(spec):
    """spec = [(word_s, silence_s)] -> (x, W, A, Z). Noise bursts (-22 dBFS rms) with silences between."""
    parts = [(1e-5 * RNG.standard_normal(int(0.5 * SR))).astype(np.float32)]
    W, A = [], []
    t = 0.5
    for q, (s, g) in enumerate(spec):
        parts.append((0.08 * RNG.standard_normal(int(s * SR))).astype(np.float32))
        W.append(dict(w="w%d" % q if q % 5 != 4 else "w%d." % q, a=round(t, 3), b=round(t + s, 3), p=0.9))
        t += s
        parts.append((1e-5 * RNG.standard_normal(int(g * SR))).astype(np.float32))
        t += g
    x = np.concatenate(parts)
    Z = K.Envelope(x, W)
    for a, b in D.island_bounds(Z, len(x) / SR):
        A.append(dict(a=a, b=b, text="x"))
    return x, W, A, Z


@pytest.fixture
def sample():
    # 10 words, long pauses (0.6 s) after every second word -> 5 islands
    return speech([(0.30, 0.05), (0.30, 0.60)] * 5)


def test_parse_sentence_english_and_turkish() -> None:
    assert S.parse_sentence("Voice check: all good.") == ([], [])
    assert S.parse_sentence("") == ([], [])
    assert S.parse_sentence("Voice check: 3, 19 wrong; 86 cut too.") == ([3, 19], [86])
    assert S.parse_sentence("Ses kontrol: 3, 19 yanlış; 86 da kesilsin.") == ([3, 19], [86])
    assert S.parse_sentence("ses kontrol: hepsi doğru.") == ([], [])
    with pytest.raises(ValueError):
        S.parse_sentence("Voice check: 5.")


def test_manual_list_errors(sample) -> None:
    x, W, A, Z = sample
    dur = len(x) / SR
    M.check_manual(dict(cuts=[dict(start_island=1, end_island=1)]), A, dur)
    for bad in (dict(cuts=[dict(start_island=1)]),                                   # no end
                dict(cuts=[dict(start_island=1, start_t=2.0, end_island=1)]),        # two starts
                dict(cuts=[dict(start_island=99, end_island=1)]),                     # no such island
                dict(cuts=[], deliberate=[dict(reason="x")])):                       # deliberate without t
        with pytest.raises(M.ManualError):
            M.check_manual(bad, A, dur)


def test_manual_island_cut(sample) -> None:
    """cut island 1 (the first take), keep the rest: the cut starts/ends in silence, the render is shorter by that island"""
    x, W, A, Z = sample
    assert len(A) == 5
    plan, _n_auto, _script = M.plan_manual(W, A, dict(cuts=[dict(start_island=1, end_island=1)]), x, Z)
    retakes = [c for c in plan["cuts"] if c["kind"] == "retake"]
    assert len(retakes) == 1
    c = retakes[0]
    assert A[0]["b"] <= c["t0"] <= A[1]["a"] + 0.01
    assert A[1]["b"] - 0.01 <= c["t1"] <= A[2]["a"] + 0.01
    assert [k["id"] for k in plan["cuts"]] == list(range(1, len(plan["cuts"]) + 1))
    out, joins, to_out, failures, off = M.gated_render(None, x, W, plan, set(), Z, with_speech=False)
    assert failures == [] and len(out) < len(x) - int(0.6 * SR)
    Wo, _rng = M.output_words(W, plan, off, to_out, Z)
    assert len(Wo) == len(W) - 2
    assert all(Wo[i]["a"] <= Wo[i + 1]["a"] for i in range(len(Wo) - 1)) and Wo[-1]["b"] <= len(out) / SR + 0.01
    src = M.inverse_map(joins, K.active_ranges(plan, off))
    w = W[6]
    o, inside = to_out((w["a"] + w["b"]) / 2)
    assert inside and abs(src(o) - (w["a"] + w["b"]) / 2) < 0.12


def test_manual_inactive_cut_is_unsure(sample) -> None:
    x, W, A, Z = sample
    plan, _, _ = M.plan_manual(W, A, dict(cuts=[dict(start_island=1, end_island=1, active=False)]), x, Z)
    c = [c for c in plan["cuts"] if c["kind"] == "retake"][0]
    assert c["status"] == "unsure" and c["active"] is False
    _out, _j, _m, _f, off = M.gated_render(None, x, W, plan, [c["id"]], Z, with_speech=False)
    assert c["id"] in off


def test_map_and_draft(sample, tmp_path) -> None:
    x, W, A, Z = sample
    cuts, _ = K.plan_cuts(W, Z, len(x) / SR, None)
    n = S.write_map(str(tmp_path), A, [], cuts, Z, len(x) / SR, None, ["raw.wav"])
    md = (tmp_path / "map.md").read_text(encoding="utf-8")
    assert "## 1. Islands" in md and "## 2. SUSPICIOUS" in md and "`  0`" in md
    draft = json.loads((tmp_path / "manual-draft.json").read_text(encoding="utf-8"))
    assert len(draft["cuts"]) == n and "deliberate" in draft


def test_listening_page_plain_words(tmp_path) -> None:
    v = dict(folder="k", input_s=100.0, measured=dict(duration_s=60.0), deliberate=[dict(o=12.0, heard="x", reason="natural pause")],
             cuts=[dict(id=1, kind="retake", t0=5.0, t1=7.0, status="proposed", label="reviewed retake", removed="a b c", kept_text="a b c d",
                        reason="n", before="snippets/001_before.mp3", after="snippets/001_after.mp3")])
    H.write(str(tmp_path / "check.html"), v)
    page = (tmp_path / "check.html").read_text(encoding="utf-8")
    assert "Voice check" in page and "This cut is wrong" in page and "Left on purpose" in page
    for technical in ("restart-diverged", "confidence %", "gate passed"):
        assert technical not in page
    H.write_wait(str(tmp_path / "b.html"), "Not ready", ["one", "two"])
    assert "not a voice to listen to yet" in (tmp_path / "b.html").read_text(encoding="utf-8")


def test_keep_ranges_map_back_to_each_recording(tmp_path) -> None:
    (tmp_path / "inputs.json").write_text(json.dumps(dict(inputs=["a.wav", "b.wav"], lengths_s=[10.0, 5.0], join_silence_s=0.5)), encoding="utf-8")
    k = S.keep_ranges([(0.12, 4.0), (8.0, 12.0)], str(tmp_path))
    assert k["keep"] == [dict(input=0, raw_start_s=0.12, raw_end_s=4.0), dict(input=0, raw_start_s=8.0, raw_end_s=10.0),
                         dict(input=1, raw_start_s=0.0, raw_end_s=1.5)]


def test_words_doc_is_a_valid_words_file() -> None:
    W = [dict(w="bir", a=0.0, b=0.52, p=0.9), dict(w="iki", a=0.5, b=0.9, p=0.8), dict(w=" ", a=1.0, b=1.1)]   # overlap at a chunk border
    doc = S.words_doc(W, "a" * 64, "tr", "large-v3-turbo")
    assert schema.errors(doc, "words") == []
    assert [w["text"] for w in doc["words"]] == ["bir", "iki"] and doc["words"][1]["start_s"] == 0.52


def test_prepare_without_model_is_skipped_not_passed(tmp_path, monkeypatch, capsys) -> None:
    """no whisper model on disk -> SKIPPED line, RESULT: PARTIAL, exit 1, no download attempt"""
    raw = tmp_path / "raw.wav"
    x, *_ = speech([(0.3, 0.3)] * 6)
    sf.write(str(raw), x, SR)
    monkeypatch.setattr(D, "model_ready", lambda name=None: (False, "missing/folder"))
    rc = cli.main(["voice", "prepare", str(raw), "--out", str(tmp_path / "c"), "--denoise", "off"])
    out = capsys.readouterr().out
    assert rc == 1 and "SKIPPED: speech model missing" in out and out.strip().splitlines()[-1] == "RESULT: PARTIAL"
    assert (tmp_path / "c" / "clean.wav").is_file()


def test_manual_step_without_prepare_is_an_error(tmp_path, capsys) -> None:
    rc = S.main(argparse.Namespace(step="manual", dir=str(tmp_path), list=None, draft=False, fast=True))
    assert rc == 2 and capsys.readouterr().out.strip().splitlines()[-1] == "RESULT: ERROR"


def test_scan_c_flags_a_double_take_inside_one_island() -> None:
    # the chunked pass merged it; the island transcribed alone shows "Beni takip al, Beni takip al," 0.08 s apart
    words = words_from("Beni takip al, Beni takip al, sayfanı nasıl düzelteceğini", gaps={3: 0.08})
    words = [dict(w, a=w["a"] + 37.9, b=w["b"] + 37.9) for w in words]
    A = [dict(a=37.9, b=41.5, text="Beni takip al. Beni takip al. Sayfanı nasıl düzelteceğini")]
    found = D.scan_c(A, {"0": words}, "tr")
    assert len(found) == 1 and found[0]["island"] == 0 and found[0]["scan"] == "C"
    assert found[0]["t"] == round(words[3]["a"], 2) and found[0]["left"] == "Beni takip al,"
    assert D.scan_c(A, {"0": words_from("hepsini tek tek çözüyor")}, "tr") == []      # deliberate double: not listed


def test_fresh_words_drop_words_with_no_voice_under_them(monkeypatch) -> None:
    rng = np.random.default_rng(5)
    y = np.concatenate([rng.normal(0, .1, SR), rng.normal(0, 3e-4, SR // 2)]).astype(np.float32)
    said = [dict(w="anlatayım.", a=0.2, b=0.9, p=1.0), dict(w="Altyazı", a=1.1, b=1.2, p=0.84), dict(w="M.K.", a=1.2, b=1.21, p=1.0)]
    monkeypatch.setattr(D, "chunked_words", lambda sp, x, log=None: (said, []))
    assert [w["w"] for w in M.fresh_words(None, y)] == ["anlatayım."]


def test_keep_ranges_drop_a_sliver_after_the_tail() -> None:
    k = S.keep_ranges([(0.0, 2.19), (44.884, 44.884188)], "no-such-folder")
    assert k["keep"] == [dict(input=0, raw_start_s=0.0, raw_end_s=2.19)]
