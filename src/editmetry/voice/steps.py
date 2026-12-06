"""`editmetry voice prepare | manual | apply`: the reviewed voice chain of a recording.

  editmetry voice prepare <recording> [<recording2> ...] --out DIR [--lang auto|tr|en|...] [--script FILE]
                          [--denoise light|normal|strong|off] [--lufs -23] [--fast] [--fresh]
      denoise (DeepFilterNet when installed, 12 dB limit; flat gain) -> chunk-by-chunk local Whisper -> speech islands ->
      hidden-restart scans A/B/C -> automatic retake + pause plan -> DIR/map.md (islands, suspicious spots, proposals)
      + DIR/manual-draft.json (draft of the reviewed list) + DIR/words.json (the recording's words, every take, chunked).
      Several recordings are joined with 0.5 s of silence.
  editmetry voice manual DIR [--list manual.json | --draft] [--fast]
      reviewed retake list + the automatic pause cuts -> preview DIR/preview.wav -> REPEAT GATE (re-transcribes the preview,
      hunts leftover repeats) -> DIR/check.html (the listening page) or DIR/leftover-suspects.txt.
  editmetry voice apply DIR [--choices choices.json | --sentence "Voice check: 3, 19 wrong; 86 cut too."] [--fast]
      applies the owner's choices, renders the final voice (join gate again), writes DIR/final.wav, DIR/final-words.json
      (fresh transcription of the cut voice) and DIR/keep.json (kept ranges of the recording, for apply-plan.json "keep").

Everything local (faster-whisper on disk, DeepFilterNet if installed); no network, no downloads.
Last line: RESULT: READY | PASSED | FAILED | PARTIAL | ERROR. Exit 0 for READY/PASSED, 1 for FAILED/PARTIAL (something was
SKIPPED or did not pass: never a pass), 2 for ERROR (missing input, bad list).

DeepFilterNet: set EDITMETRY_DEEPFILTER to the deep-filter executable, or put `deep-filter` on PATH. Without it the voice is
not denoised and the run says so (NOTE line).
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import time
from typing import Callable

import numpy as np
import soundfile as sf

from editmetry import proc
from editmetry.cache import file_sha256

from . import cut as K
from . import manual as M
from . import page as H
from . import transcribe as D

SR = K.SR
mmss = M.mmss
DF_LIMIT = {"light": "6", "normal": "12", "strong": "100"}
JOIN_SILENCE_S = 0.5
VERDICT_EXIT = {"READY": 0, "PASSED": 0, "FAILED": 1, "PARTIAL": 1, "ERROR": 2}

Log = Callable[[str], None]


def _log(s: str) -> None:
    print(s, flush=True)


def write_json(path, v, indent=1) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(v, f, ensure_ascii=False, indent=indent)


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ================================================================ denoise
def deepfilter_path() -> str | None:
    p = os.environ.get("EDITMETRY_DEEPFILTER")
    if p and os.path.isfile(p):
        return p
    return shutil.which("deep-filter")


def denoise(x: np.ndarray, mode: str, work: str, log: Log) -> tuple[np.ndarray, str | None]:
    """DeepFilterNet, limited (the gentlest setting won a listening test). returns (x, note or None)"""
    if mode == "off":
        return x, "denoise off (--denoise off)"
    df = deepfilter_path()
    if not df:
        return x, "NOTE: denoise skipped: DeepFilterNet not found (set EDITMETRY_DEEPFILTER or put deep-filter on PATH); the voice was processed without denoising"
    w48 = os.path.join(work, "in48.wav")
    sf.write(w48, x, SR, subtype="FLOAT")
    od = os.path.join(work, "df")
    os.makedirs(od, exist_ok=True)
    r = proc.run([df, "-a", DF_LIMIT[mode], "-o", od, w48], timeout=3600, check=False)
    out = os.path.join(od, "in48.wav")
    if r.returncode or not os.path.isfile(out):
        return x, "NOTE: denoise skipped: deep-filter failed (%s); the voice was processed without denoising" % (r.stderr or r.stdout)[-120:].strip()
    log("denoise: DeepFilterNet limit %s dB" % DF_LIMIT[mode])
    y = K.load(out)
    if len(y) != len(x):                     # keep the recording's timeline exact
        y = np.pad(y, (0, max(0, len(x) - len(y))))[:len(x)]
    return y, None


# ================================================================ helpers
def words_doc(W: list[dict], sha: str, lang: str, model: str) -> dict:
    """editmetry.words/v1 from {w, a, b, p} dicts (overlaps at chunk borders repaired, as measure.speech does)"""
    out = []
    prev = 0
    for w in sorted(W, key=lambda r: r["a"]):
        text = str(w["w"]).strip()
        if not text:
            continue
        s = max(prev, int(round(max(0.0, float(w["a"])) * 1000)))
        e = max(s + 1, int(round(max(0.0, float(w["b"])) * 1000)))
        out.append(dict(i=len(out), text=text, start_s=s / 1000.0, end_s=e / 1000.0, prob=round(min(1.0, max(0.0, float(w.get("p", 1.0)))), 6)))
        prev = e
    return {"schema": "editmetry.words/v1", "source_sha256": sha, "language": lang or "unknown", "model": model, "words": out}


def draft_cut(c: dict, A: list[dict], Z: K.Envelope, dur: float) -> dict | None:
    """automatic retake cut -> manual.json entry (island numbers where the edge sits between islands, else a silent run);
    None when an edge sits in neither"""
    def island_start(t):
        for m, o in enumerate(A):
            before = A[m - 1]["b"] if m else 0.0
            if before - 0.011 <= t <= o["a"] + 0.011:
                return m
        return None

    def island_end(t):
        for n, o in enumerate(A):
            nxt = A[n + 1]["a"] if n + 1 < len(A) else dur
            if o["b"] - 0.011 <= t <= nxt + 0.011:
                return n
        return None

    def run_mid(t):
        for ra, rb in Z.runs:
            if rb - ra >= 0.08 and ra - 0.011 <= t <= rb + 0.011:
                return round((ra + rb) / 2, 3)
        return None
    e: dict = {}
    m = island_start(c["t0"])
    if m is not None:
        e["start_island"] = m
    else:
        k = run_mid(c["t0"])
        if k is None:
            return None
        e["start_t"] = k
    n = island_end(c["t1"])
    if n is not None:
        e["end_island"] = n
    else:
        k = run_mid(c["t1"])
        if k is None:
            return None
        e["end_t"] = k
    if not c["active"]:
        e["active"] = False
    e.update(label="automatic: " + c["label"], reason=c["reason"], removed=c["removed"], kept_text=c["kept_text"])
    return e


def write_map(folder: str, A, S, cuts, Z, dur, script_path, inputs) -> int:
    """map.md (islands, suspicious list, automatic proposals) + manual-draft.json. returns number of draft cuts"""
    auto = [c for c in cuts if c["kind"] == "retake"]
    draft, outside = [], []
    for c in auto:
        e = draft_cut(c, A, Z, dur)
        (draft if e else outside).append((c, e))
    L = ["# Voice map", "",
         "Recording %s, %d speech islands, %d suspicious spots, %d automatic retake proposals." % (mmss(dur), len(A), len(S), len(auto)), "",
         "**This list has not been reviewed yet.** The automatic finder only sees retakes that made it into the transcript; "
         "no-pause restarts (breaking a word and starting again at once) are written by Whisper as one long word. The reviewer, in order:",
         "1. Read the islands: when the same sentence appears twice in a row, cut the earlier one (the last take stays).",
         "2. Look at every SUSPICIOUS spot: when the left and right half start with the same words, it is a restart; "
         "cut it with `end_exact`/`end_dip`/`end_t`.",
         '3. Copy `manual-draft.json` to `manual.json` and fix it; repeats that stay on purpose go into `"deliberate": [{"t": <source s>, "reason": "..."}]`.',
         "4. `editmetry voice manual <this folder>`; when the repeat gate fails, read `leftover-suspects.txt`.", "",
         "## 1. Islands (speech between silences)", "",
         "Number = `start_island` / `end_island` in `manual.json`. Times are seconds in the source recording.", ""]
    for m, o in enumerate(A):
        L.append("- `%3d` %s–%s (%.2f–%.2f) %s" % (m, mmss(o["a"]), mmss(o["b"]), o["a"], o["b"], o["text"]))
    L += ["", "## 2. SUSPICIOUS: possible no-pause restarts", "",
          "Scan A = a pause of 150 ms+ inside an island, both halves start alike. Scan B = a short dip inside a long word "
          "(Whisper wrote two attempts as one word). Scan C = the island transcribed alone says the same thing twice. "
          "Left = what is heard up to the spot (scan C: the earlier take), right = after it.", ""]
    for c in S:
        L.append('- **%s** (%.2f s, island %s, scan %s) left: "%s" | right: "%s" (%s)' % (mmss(c["t"]), c["t"], c["island"], c["scan"], c["left"], c["right"], c["reason"]))
    if not S:
        L.append("- (none)")
    L += ["", "## 3. Proposals of the automatic retake finder", "",
          'In draft = went into `manual-draft.json`. "unsure" ones are `"active": false` in the draft.', ""]
    for c, e in draft + outside:
        where = ("island %s→%s" % (e.get("start_island", "t%s" % e.get("start_t")), e.get("end_island", "t%s" % e.get("end_t")))) if e else \
            "NOT IN DRAFT: an edge sits neither between islands nor in silence, write it by hand"
        L.append('- #%d %s–%s %s [%s] removed: "%s" / kept: "%s"' % (c["id"], mmss(c["t0"]), mmss(c["t1"]), where, c["label"], c["removed"], c["kept_text"]))
    if not auto:
        L.append("- (none)")
    pathlib.Path(folder, "map.md").write_text("\n".join(L) + "\n", encoding="utf-8", newline="\n")
    E = dict(_note="Reviewer's draft: copy to manual.json and fix it. Keys: see editmetry/voice/manual.py.",
             script=os.path.abspath(script_path) if script_path else None, inputs=[os.path.abspath(g) for g in inputs],
             keep_pauses=[], deliberate=[], cuts=[e for _, e in sorted(draft, key=lambda r: r[0]["t0"])])
    write_json(os.path.join(folder, "manual-draft.json"), E)
    return len(draft)


# ================================================================ prepare
def prepare(a, log: Log = _log):
    t_start = time.time()
    folder = pathlib.Path(a.out)
    folder.mkdir(parents=True, exist_ok=True)
    p = lambda name: str(folder / name)  # noqa: E731
    inputs = [str(pathlib.Path(g)) for g in a.inputs]
    for g in inputs:
        if not os.path.isfile(g):
            log("ERROR: recording not found: %s / kayıt bulunamadı" % g)
            return "ERROR", {}
    if getattr(a, "model", None):
        os.environ["EDITMETRY_WHISPER_MODEL"] = a.model
    skipped: list[str] = []
    notes: list[str] = []
    lengths = []
    clean = p("clean.wav")
    if not os.path.isfile(clean) or a.fresh:
        work = tempfile.mkdtemp(prefix="editmetry-voice-")
        xs = []
        for q, g in enumerate(inputs):
            x0 = K.load(g)
            if len(x0) < SR:
                log("ERROR: recording shorter than 1 s: %s" % g)
                return "ERROR", {}
            log("recording: %.1f s (%s)" % (len(x0) / SR, pathlib.Path(g).name))
            x, note = denoise(x0, a.denoise, work, log)
            if note:
                notes.append(note)
                log(note)
            x, gain = K.set_level(x, a.lufs)
            log("  level: %+.1f dB flat gain -> %.1f LUFS" % (gain, a.lufs))
            xs.append(x)
            lengths.append(round(len(x) / SR, 6))
            if q < len(inputs) - 1:
                xs.append(np.zeros(int(SR * JOIN_SILENCE_S), np.float32))
        shutil.rmtree(work, ignore_errors=True)
        sf.write(clean, np.concatenate(xs), SR, subtype="PCM_16")
        write_json(p("inputs.json"), dict(inputs=[os.path.abspath(g) for g in inputs], lengths_s=lengths, join_silence_s=JOIN_SILENCE_S,
                                         denoise=a.denoise, notes=notes))
    else:
        log("clean.wav exists, not cleaned again (--fresh starts over)")
        if os.path.isfile(p("inputs.json")):
            notes = read_json(p("inputs.json")).get("notes", [])
    x = K.load(clean)
    dur = len(x) / SR
    ok, model_dir = D.model_ready()
    if not ok:
        n = "SKIPPED: speech model missing (%s not found: whisper %s); no words, no plan" % (model_dir, D.model_name())
        log(n)
        return "PARTIAL", dict(skipped=skipped + [n], clean=clean, duration_s=round(dur, 2))

    def cached(name, make):
        if os.path.isfile(p(name)) and not a.fresh:
            log("  from cache: %s" % name)
            return read_json(p(name))
        v = make()
        write_json(p(name), v, 0)
        return v
    sp = D.Speech(a.lang, log)
    if os.path.isfile(p("prepare.json")) and not a.fresh and sp.lang is None:
        sp.lang = read_json(p("prepare.json")).get("language")
    sp.detect(x)
    lang = sp.lang
    W = cached("words_chunked.json", lambda: D.chunked_words(sp, x, log)[0])
    log("transcribed chunk by chunk: %d words, %.0f s" % (len(W), time.time() - t_start))
    script = pathlib.Path(a.script).read_text(encoding="utf-8") if a.script else None
    Z = K.Envelope(x, W)
    A = cached("islands.json", lambda: D.islands(sp, x, Z, log))
    log("islands: %d, %.0f s" % (len(A), time.time() - t_start))
    if a.fast:
        S = []
        skipped.append("SKIPPED: hidden-restart scans A/B/C (--fast)")
    else:
        iw = cached("island_words.json", lambda: D.island_words(sp, x, A))
        S = cached("suspects.json", lambda: D.merge_suspects(D.scan_a(sp, x, Z, A) + D.scan_b(sp, x, Z, A, iw) + D.scan_c(A, iw, lang)))
        log("suspicious (possible no-pause restart): %d, %.0f s" % (len(S), time.time() - t_start))
    cuts, kept = K.plan_cuts(W, Z, dur, script, lang)
    cuts = K.apply_tail(cuts, W, D.last_speech_end(A, W), dur)
    n_retake = sum(c["kind"] == "retake" for c in cuts)
    log("plan: %d cuts (%d retakes, %d pauses)" % (len(cuts), n_retake, len(cuts) - n_retake))
    n_draft = write_map(str(folder), A, S, cuts, Z, dur, a.script, inputs)
    sha = file_sha256(inputs[0]) if len(inputs) == 1 else file_sha256(clean)
    write_json(p("words.json"), words_doc(W, sha, lang, D.model_name()))
    H.write_wait(p("check.html"), "The list has not been reviewed yet", [
        "The cut list in this folder was made by the automatic finder; it misses hidden repeats (no-pause restarts). So there is no page to listen to yet.",
        "The reviewer reads <b>map.md</b> from start to end (islands, SUSPICIOUS list, automatic proposals).",
        "Copy <b>manual-draft.json</b> to <b>manual.json</b>, add the missing retakes, remove wrong ones; repeats that stay on purpose go into <b>\"deliberate\"</b>.",
        "Then: <code>editmetry voice manual %s</code>. When the repeat gate passes cleanly, the real check page replaces this file." % H.esc(str(folder))])
    report = dict(inputs=[os.path.abspath(g) for g in inputs], script=a.script, denoise=a.denoise, lufs=a.lufs, model=D.model_name(),
                  language=lang, duration_s=round(dur, 2), words=len(W), islands=len(A), suspects=len(S), auto_retakes=n_retake,
                  auto_retakes_active=sum(1 for c in cuts if c["kind"] == "retake" and c["active"]), draft_cuts=n_draft,
                  pause_cuts=len(cuts) - n_retake, kept_repeats=kept, skipped=skipped, notes=notes,
                  files=dict(clean="clean.wav", words="words.json", words_chunked="words_chunked.json", islands="islands.json",
                             map="map.md", draft="manual-draft.json"))
    write_json(p("prepare.json"), report)
    log("written: %s (map.md, manual-draft.json: %d automatic cuts, check.html = \"not reviewed yet\") in %.0f s" % (folder, n_draft, time.time() - t_start))
    log('NEXT: read map.md -> fix manual-draft.json into manual.json -> editmetry voice manual "%s"' % folder)
    return ("PARTIAL" if skipped else "READY"), report


def _speech_for(folder: str, log: Log) -> D.Speech:
    lang = None
    pj = os.path.join(folder, "prepare.json")
    if os.path.isfile(pj):
        lang = read_json(pj).get("language")
    return D.Speech(lang, log)


# ================================================================ manual
def manual(a, log: Log = _log):
    t_start = time.time()
    folder = os.path.abspath(a.dir)
    p = lambda name: os.path.join(folder, name)  # noqa: E731
    for g in ("clean.wav", "words_chunked.json", "islands.json"):
        if not os.path.isfile(p(g)):
            log("ERROR: %s missing: run `editmetry voice prepare ... --out %s` first" % (g, folder))
            return "ERROR", {}
    ok, model_dir = D.model_ready()
    if not ok:
        n = "SKIPPED: speech model missing (%s): the repeat gate cannot run" % model_dir
        log(n)
        return "PARTIAL", dict(skipped=[n])
    list_path = p("manual-draft.json") if a.draft else (a.list or p("manual.json"))
    if not os.path.isfile(list_path):
        log("ERROR: reviewed list missing: %s (read map.md, copy manual-draft.json to manual.json and fix it; or --draft)" % list_path)
        return "ERROR", {}
    sp = _speech_for(folder, log)
    W = read_json(p("words_chunked.json"))
    A = read_json(p("islands.json"))
    try:
        E = M.read_manual(list_path)
        x = K.load(p("clean.wav"))
        Z = K.Envelope(x, W)
        dur = len(x) / SR
        M.check_manual(E, A, dur)
        sp.detect(x)
        plan, n_auto, script = M.plan_manual(W, A, E, x, Z, folder, sp.lang)
    except M.ManualError as e:
        log("ERROR: %s" % e)
        return "ERROR", {}
    cuts = plan["cuts"]
    nt = sum(c["kind"] == "retake" for c in cuts)
    log("plan: %d cuts (%d reviewed retakes, %d pauses); the reviewed list replaces the finder's %d retakes" % (len(cuts), nt, len(cuts) - nt, n_auto))
    off = [c["id"] for c in cuts if not c["active"]]
    out, joins, to_out, failures, off = M.gated_render(sp, x, W, plan, off, Z, with_speech=not a.fast)
    sf.write(p("preview.wav"), out, SR, subtype="PCM_16")
    Wo, rng = M.output_words(W, plan, off, to_out, Z)
    o = M.measure(out, Wo, K.Envelope(out, Wo))
    plan["measured_preview"] = o
    M.write_snippets(folder, x, out, plan, joins, to_out)
    summ = M.summary(dur, o, plan)
    # ---- repeat gate
    found, tail_ok, tail = M.repeat_gate(sp, folder, out, plan, script, E, joins, rng, to_out, A, log)
    left = [b for b in found if b["deliberate"] is None]
    gate_mode = " (energy only)" if a.fast else ""
    plan["repeat_gate"] = dict(status="passed" if not left and tail_ok else "failed", findings=len(found), left=len(left),
                               tail_s=round(tail, 3), items=found)
    plan["join_gate"] = dict(joins=len(joins), failed=len(failures), speech_recheck=not a.fast)
    plan["list_path"] = os.path.abspath(list_path)
    plan["off"] = sorted(off)
    write_json(p("plan.json"), plan)
    log("\n".join(summ))
    log("JOIN GATE%s: %d joins, %d failed" % (gate_mode, len(joins), len(failures)))
    for j, n in failures:
        log("  failed @%.2f s (output; source %.2f-%.2f, cut #%s): %s" % (j["out_t"], j["t0"], j["t1"], ",".join(map(str, j["ids"])), "; ".join(n)))
    log("recording end: %.2f s after the last word (rule <= 0.30)" % tail)
    for b in found:
        log("  %s %s (source %.2f) %s: %s%s" % ("ok  " if b["deliberate"] is not None else "LEFT", mmss(b["o"]), b["t"], b["scan"], b["heard"],
                                              ("  [deliberate: %s]" % b["deliberate"]) if b["deliberate"] is not None else ""))
    ks = p("leftover-suspects.txt")
    skipped = ["SKIPPED: Whisper re-check of the joins (--fast): only the energy gate ran"] if a.fast else []
    report = dict(list=os.path.abspath(list_path), draft=bool(a.draft), input_s=round(dur, 2), output_s=round(len(out) / SR, 2),
                  retake_cuts=nt, pause_cuts=len(cuts) - nt, replaced_auto_retakes=n_auto, joins=len(joins), join_failures=len(failures),
                  repeat_gate=plan["repeat_gate"], measured=o, skipped=skipped, seconds=round(time.time() - t_start, 1))
    if left or not tail_ok or failures:
        with open(ks, "w", encoding="utf-8", newline="\n") as f:
            f.write("REPEAT GATE FAILED: check.html was not written. %d leftover suspects (the preview still seems to repeat), %d failed joins.\n" % (len(left), len(failures)))
            f.write("Each line: preview minute | source second (manual.json uses this second) | what was heard.\n")
            f.write('A real retake: fix the cuts in manual.json; a repeat on purpose: add "deliberate": [{"t": <source s>, "reason": "..."}]. '
                    "Then run `editmetry voice manual` again.\n\n")
            if not tail_ok:
                f.write("RECORDING END: %.2f s after the last word (rule 0.30)\n" % tail)
            for j, n in failures:
                f.write("join %.2f s (source %.2f-%.2f, cut #%s): %s\n" % (j["out_t"], j["t0"], j["t1"], ",".join(map(str, j["ids"])), "; ".join(n)))
            for b in left:
                f.write("%s | source %.2f s%s | %s: %s (%s)\n" % (mmss(b["o"])[:-3], b["t"], (" and %.2f" % b["ts"][1]) if len(b["ts"]) > 1 else "",
                                                                b["scan"], b["heard"], b["reason"]))
        H.write_wait(p("check.html"), "Repeat gate failed: the voice is not ready", [
            "The cut voice still has <b>%d</b> suspected repeats; the list is in <code>leftover-suspects.txt</code>." % len(left),
            "The reviewer fixes each place in <code>manual.json</code>, or, when it stays on purpose, writes it into the <code>\"deliberate\"</code> list.",
            "Then <code>editmetry voice manual %s</code> again; when it passes cleanly the real check page replaces this file." % H.esc(folder)])
        log("REPEAT GATE FAILED: %d leftover suspects -> %s (check.html = \"not ready\")" % (len(left), ks))
        write_json(p("manual-report.json"), report)
        return "FAILED", report
    if os.path.exists(ks):
        os.replace(ks, p("leftover-suspects-previous.txt"))   # keep the previous failure for the record
    v = dict(folder=folder, input_s=plan["input_s"], measured=o, cuts=[],
             deliberate=[dict(o=b["o"], heard=H.esc(b["heard"]), reason=H.esc(b["deliberate"])) for b in found if b["deliberate"] is not None])
    for c in plan["cuts"]:
        d = {k: c.get(k) for k in ("id", "kind", "t0", "t1", "confidence", "status", "before", "after", "label")}
        d.update(removed=H.esc(c["removed"]), kept_text=H.esc(c["kept_text"]), reason=H.esc(c["reason"]))
        v["cuts"].append(d)
    H.write(p("check.html"), v)
    write_json(p("manual-report.json"), report)
    log("REPEAT GATE PASSED (%d findings, all deliberate). check.html written: %s in %.0f s" % (len(found), folder, time.time() - t_start))
    return ("PARTIAL" if skipped else "PASSED"), report


# ================================================================ apply
def parse_sentence(s: str | None) -> tuple[list[int], list[int]]:
    """the owner's one sentence from the listening page -> (undo ids, extra cut ids).
    'Voice check: all good.' -> ([], []);  'Voice check: 3, 19 wrong; 86 cut too.' -> ([3, 19], [86]).
    The Turkish form is understood too: 'Ses kontrol: 3, 19 yanlış; 86 da kesilsin.'"""
    s = (s or "").strip()
    s = re.sub(r"^\s*(voice\s+check|ses\s+kontrol)\s*:?\s*", "", s, flags=re.I)
    if not s or (re.search(r"all\s+good|hepsi\s+do[gğ]ru", s, re.I) and not re.search(r"\d", s)):
        return [], []
    undo, extra = [], []
    for part in re.split(r"[;]", s):
        nums = [int(n) for n in re.findall(r"\d+", part)]
        if re.search(r"wrong|yanl[ıi][sş]", part, re.I):
            undo += nums
        elif re.search(r"\bcut\b|kes", part, re.I):
            extra += nums
        elif nums:
            raise ValueError('sentence not understood (no "wrong" or "cut too" next to the numbers): %s' % part.strip())
    return sorted(set(undo)), sorted(set(extra))


def keep_ranges(keep: list[tuple[float, float]], folder: str) -> dict:
    """kept ranges of clean.wav -> ranges of the original recording(s) (several inputs were joined with 0.5 s silence)"""
    info = read_json(os.path.join(folder, "inputs.json")) if os.path.isfile(os.path.join(folder, "inputs.json")) else {}
    inputs = info.get("inputs", [])
    lengths = info.get("lengths_s") or []
    gap = info.get("join_silence_s", JOIN_SILENCE_S)
    starts = []
    t = 0.0
    for L in lengths:
        starts.append(t)
        t += L + gap
    out = []
    for a, b in keep:
        if b - a < 0.01:                      # a sub-frame sliver (e.g. after the tail cut) is not a kept range
            continue
        if not lengths:
            out.append(dict(input=0, raw_start_s=round(a, 6), raw_end_s=round(b, 6)))
            continue
        for k, (s0, L) in enumerate(zip(starts, lengths)):
            lo, hi = max(a, s0), min(b, s0 + L)
            if hi - lo > 1e-6:
                out.append(dict(input=k, raw_start_s=round(lo - s0, 6), raw_end_s=round(hi - s0, 6)))
    return {"schema": "editmetry.voice-keep/v1", "inputs": inputs, "keep": out}


def apply(a, log: Log = _log):
    t_start = time.time()
    folder = os.path.abspath(a.dir)
    p = lambda name: os.path.join(folder, name)  # noqa: E731
    for g in ("plan.json", "clean.wav"):
        if not os.path.isfile(p(g)):
            log("ERROR: %s missing: run `editmetry voice manual %s` first" % (g, folder))
            return "ERROR", {}
    plan = read_json(p("plan.json"))
    if plan.get("repeat_gate", {}).get("status") != "passed":
        log("ERROR: the repeat gate has not passed (plan.json); `editmetry voice manual` must pass cleanly first")
        return "FAILED", {}
    undo, extra = [], []
    if a.sentence is not None:
        try:
            undo, extra = parse_sentence(a.sentence)
        except ValueError as e:
            log("ERROR: %s" % e)
            return "ERROR", {}
    else:
        cp = a.choices or p("choices.json")
        if os.path.isfile(cp):
            ch = read_json(cp)
            undo, extra = ch.get("undo", []), ch.get("cut", [])
        elif a.choices:
            log("ERROR: choices file missing: %s" % a.choices)
            return "ERROR", {}
        else:
            log("no choices (choices.json or --sentence): the plan is applied as it is (the owner said all good)")
    ids = {c["id"] for c in plan["cuts"]}
    bad = [i for i in list(undo) + list(extra) if i not in ids]
    if bad:
        log("ERROR: cut numbers not in the plan: %s" % bad)
        return "ERROR", {}
    W = plan["words"]
    x = K.load(p("clean.wav"))
    Z = K.Envelope(x, W)
    off = {c["id"] for c in plan["cuts"] if (not c["active"] and c["id"] not in set(extra)) or c["id"] in set(undo)}
    log("apply: %d cuts, %d undone, %d extra cuts, %d off" % (len(plan["cuts"]), len(undo), len(extra), len(off)))
    sp = _speech_for(folder, log)
    with_speech = not a.fast and D.model_ready()[0]
    if with_speech:
        sp.detect(x)
    out, joins, to_out, failures, off = M.gated_render(sp, x, W, plan, off, Z, with_speech=with_speech)
    if failures:
        with open(p("gate-report.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write("JOIN GATE REFUSED: final.wav was not written. %d of %d joins failed.\n" % (len(failures), len(joins)))
            for j, n in failures:
                f.write("output %.2f s (source %.2f-%.2f, cut #%s): %s\n" % (j["out_t"], j["t0"], j["t1"], ",".join(map(str, j["ids"])), "; ".join(n)))
        log(pathlib.Path(p("gate-report.txt")).read_text(encoding="utf-8"))
        return "FAILED", dict(failed=len(failures), joins=len(joins))
    y, gain = K.set_level(out, a.lufs)
    sf.write(p("final.wav"), y, SR, subtype="PCM_16")
    dur_out = len(y) / SR
    Wo, rng = M.output_words(W, plan, off, to_out, Z)
    o = M.measure(y, Wo)
    plan["measured_final"] = o
    plan["choices"] = dict(undo=undo, cut=extra)
    write_json(p("plan.json"), plan)
    skipped = []
    if a.fast:
        skipped.append("SKIPPED: Whisper re-check of the joins and the fresh word list (--fast): words mapped through the cut map")
    words = Wo
    source = "source words through the cut map"
    if not a.fast and not a.source_words:
        if D.model_ready()[0]:
            words = M.fresh_words(sp, y, log)
            source = "fresh transcription of the cut voice (what is heard)"
        else:
            skipped.append("SKIPPED: speech model missing: the word list comes from the cut map (not checked against the cut voice)")
    write_json(p("final-words.json"), words_doc(words, file_sha256(p("final.wav")), sp.lang or "unknown", D.model_name()))
    _, _, _, keep = K.render(x, K.active_ranges(plan, off))
    write_json(p("keep.json"), keep_ranges(keep, folder))
    lufs_final = K.lufs(y)
    log("\n".join(M.summary(plan["input_s"], o, plan)))
    log("JOIN GATE: %d joins, 0 failed. final.wav written (gain %.1f dB, %.1f LUFS, %.1f s): %s" % (len(joins), gain, lufs_final, dur_out, p("final.wav")))
    log("final-words.json: %d words (%s); keep.json: kept ranges of the recording" % (len(words), source))
    report = dict(folder=folder, choices=dict(undo=undo, cut=extra), input_s=plan["input_s"], output_s=round(dur_out, 2), lufs=round(lufs_final, 2),
                  peak_dbfs=round(20 * float(np.log10(float(np.abs(y).max()) + 1e-12)), 2), gain_db=round(gain, 2), words=len(words),
                  words_source=source, joins=len(joins), cuts_off=len(off), measured=o, skipped=skipped, seconds=round(time.time() - t_start, 1))
    write_json(p("apply-report.json"), report)
    return ("PARTIAL" if skipped else "READY"), report


# ================================================================ CLI
def main(args) -> int:
    step = {"prepare": prepare, "manual": manual, "apply": apply}[args.step]
    try:
        verdict, report = step(args)
    except (proc.ProcError, proc.ToolMissing, OSError, ValueError) as e:
        print("ERROR: %s / hata" % e, file=sys.stderr)
        verdict, report = "ERROR", {}
    for n in (report.get("skipped") or []) if isinstance(report, dict) else []:
        print(n)
    print("RESULT: %s" % verdict)
    return VERDICT_EXIT[verdict]
