"""Reviewed retake list + REPEAT GATE of the voice chain (`editclone voice manual`).

Why: the automatic retake finder works on text, and Whisper swallows retakes. On a 14.8 min recording about 30 retakes stayed
in the preview and the speaker found 6 no-pause restarts by ear. So the retake list is written by the reviewing agent from
map.md (islands + suspicious list) and, after the preview is rendered, a GATE listens again:
  repeat gate  re-transcribes the PREVIEW chunk by chunk and
    (a) scan B (a long word with a short dip inside it hides a restart), half-written words, untranscribed voiced gaps,
    (b) counts 3-word sequences: said >= 2 times in the preview and more often than the script has them
        (no script: repeated within 25 words),
    (c) rule, not a check: the voice ends <= 0.3 s after the last spoken island (tail cut added automatically).
  Anything (a)/(b) finds that is not under "deliberate" (+-1.5 s, source time) -> leftover-suspects.txt, check.html becomes a
  "not ready" page, verdict FAILED. Only a clean pass writes the real listening page.
Local Whisper only (faster-whisper, never downloads); no network.

manual.json: {"script": "<script.md>", "keep_pauses": [t, ...], "deliberate": [{"t": t, "reason": "..."}], "cuts": [{...}]}
  each cut needs one start and one end (times = seconds in the SOURCE recording, clean.wav):
    "start_island": m   start in the silence BEFORE island m  |  "end_island": n   end in the silence AFTER island n
    "start_t": t        start in the silent run nearest t     |  "end_t": t        end in the silent run nearest t
    "start_exact": t    start exactly at t                    |  "end_exact": t    end exactly at t (restart with no pause)
                                                              |  "end_dip": t      resume 10 ms into the short dip nearest t
  optional: "start_keep"/"end_keep" (silence kept on that side, default 0.05), "active" (default true), "label", "reason",
            "removed", "kept_text". Labels starting "ASK:" go to the "decide first" block of the listening page.
  keep_pauses: pause cuts containing one of these times are switched off (join-gate false alarms).
  deliberate: repeats that stay on purpose (a scripted "again, again", a slow product name, an uncuttable spot).
"""
from __future__ import annotations

import difflib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import cut as K
from . import repeats as R
from . import transcribe as D

SR = K.SR
KEEP_SILENCE = 0.05        # silence kept on each side of a retake join (0.10 s in total = a sentence-end pause)
DELIBERATE_MARGIN = 1.5    # a finding within this many source seconds of a "deliberate" entry is accepted
TAIL_MAX = 0.30            # rule: the voice ends <= 0.3 s after the last spoken island
START_KEYS = ("start_island", "start_t", "start_exact")
END_KEYS = ("end_island", "end_t", "end_exact", "end_dip")

# number words that may stand for digits in a transcript ('3.' = 'third'); per language, prefix match
NUMBER_WORDS = {
    "tr": ("bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz", "on", "yirmi", "otuz", "kırk", "elli", "yüz", "bin", "ilk", "son"),
    "en": ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "twenty", "thirty", "hundred",
           "thousand", "first", "second", "third", "last"),
}


class ManualError(Exception):
    pass


def mmss(t: float) -> str:
    return "%d:%05.2f" % (int(t // 60), t - 60 * int(t // 60))


# ---------------------------------------------------------------- manual.json
def read_manual(path) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            E = json.load(f)
    except (OSError, ValueError) as e:
        raise ManualError("cannot read manual list (%s): %s" % (path, e)) from e
    if not isinstance(E, dict) or not isinstance(E.get("cuts", []), list):
        raise ManualError('manual list has the wrong shape: {"cuts": [...]} expected')
    E.setdefault("cuts", [])
    return E


def check_manual(E: dict, A: list[dict], dur: float) -> None:
    """cheap checks before any audio work: every cut has exactly one start and one end key; island numbers exist"""
    for q, e in enumerate(E["cuts"]):
        b = [k for k in START_KEYS if k in e]
        s = [k for k in END_KEYS if k in e]
        if len(b) != 1 or len(s) != 1:
            raise ManualError("cut %d: needs one start (%s) and one end (%s) key, found: %s" % (
                q, "/".join(START_KEYS), "/".join(END_KEYS), ", ".join(b + s) or "none"))
        for k in ("start_island", "end_island"):
            if k in e and not (0 <= e[k] < len(A)):
                raise ManualError("cut %d: %s=%s is not an island number (0-%d)" % (q, k, e[k], len(A) - 1))
        for k in b + s:
            if k.endswith("_t") or k.endswith("_exact") or k == "end_dip":
                if not (0 <= e[k] <= dur + 0.01):
                    raise ManualError("cut %d: %s=%s is outside the recording (0-%.1f s)" % (q, k, e[k], dur))
    for b in E.get("deliberate", []):
        if "t" not in b:
            raise ManualError('a "deliberate" entry has no "t" (source second): %s' % b)


def plan_manual(W: list[dict], A: list[dict], E: dict, x: np.ndarray, Z: K.Envelope, folder: str = "", lang: str | None = "tr"):
    """reviewed cuts + the automatic pause cuts + tail rule -> plan dict. returns (plan, n_auto_retakes, script text)"""
    dur = len(x) / SR
    script = None
    if E.get("script") and os.path.isfile(E["script"]):
        with open(E["script"], encoding="utf-8") as f:
            script = f.read()
    cuts, _ = K.plan_cuts(W, Z, dur, script, lang)
    auto = [c for c in cuts if c["kind"] == "retake"]
    cuts = [c for c in cuts if c["kind"] == "pause"]

    def run_near(t):
        """silent run (>= 80 ms) whose centre is nearest t"""
        cand = [(abs((ra + rb) / 2 - t), ra, rb) for ra, rb in Z.runs if rb - ra >= 0.08 and abs((ra + rb) / 2 - t) <= 0.25]
        if not cand:
            raise ManualError("no silence near %.2f s (a cut must sit in silence; use start_exact/end_exact)" % t)
        _, ra, rb = min(cand)
        return ra, rb

    def word_no(t):
        return next((k for k, w in enumerate(W) if (w["a"] + w["b"]) / 2 > t), len(W))

    for q, e in enumerate(E["cuts"]):
        if "start_island" in e:
            m = e["start_island"]
            R1 = ((A[m - 1]["b"] if m else 0.0), A[m]["a"])
        elif "start_exact" in e:
            R1 = (e["start_exact"], e["start_exact"])
        else:
            R1 = run_near(e["start_t"])
        if "end_island" in e:
            n = e["end_island"]
            R2 = (A[n]["b"], (A[n + 1]["a"] if n + 1 < len(A) else dur))
        elif "end_exact" in e:
            R2 = (e["end_exact"], e["end_exact"])
        elif "end_dip" in e:
            # restart with only a 30-60 ms dip before it: resume 10 ms into that dip so the 30 ms fade-in sits in the dip
            cand = [(abs((ra + rb) / 2 - e["end_dip"]), ra, rb) for ra, rb in Z.runs if rb - ra >= 0.03 and abs((ra + rb) / 2 - e["end_dip"]) <= 0.10]
            if not cand:
                raise ManualError("no short dip near %.2f s (end_dip)" % e["end_dip"])
            R2 = (min(cand)[1] + 0.01,) * 2
        else:
            R2 = run_near(e["end_t"])
        t0 = R1[0] + min(e.get("start_keep", KEEP_SILENCE), (R1[1] - R1[0]) / 2 if "start_keep" not in e else R1[1] - R1[0])
        t1 = R2[1] - min(e.get("end_keep", KEEP_SILENCE), (R2[1] - R2[0]) / 2 if "end_keep" not in e else R2[1] - R2[0])
        if t1 <= t0 + 0.05:
            raise ManualError("cut %d is empty (%.2f-%.2f)" % (q, t0, t1))
        inside = [o for o in A if o["a"] >= t0 - 0.05 and o["b"] <= t1 + 0.05]
        after = next((o for o in A if o["b"] > t1 + 0.05), None)
        i, j = word_no(t0), word_no(t1)
        active = e.get("active", True)
        cuts.append(dict(kind="retake", t0=round(t0, 3), t1=round(t1, 3), i=i, j=max(i, j),
                         removed=e.get("removed") or " ".join(o["text"] for o in inside), kept_text=e.get("kept_text") or (after["text"] if after else ""),
                         label=e.get("label", "reviewed retake") if active else "unsure", reason=e.get("reason", "said again; the last take stays"),
                         confidence=0.9, status="proposed" if active else "unsure", active=active,
                         bound_first=i - 1, bound_last=max(i, j) - 1, t0max=round(R1[1], 3), t1min=round(R2[0], 3)))
    for t in E.get("keep_pauses", []):
        for c in cuts:
            if c["kind"] == "pause" and c["t0"] - 0.05 <= t <= c["t1"] + 0.05:
                c["active"] = False
                c["status"] = "unsure"
                c["label"] = "unsure"
                c["reason"] += " (switched off by the reviewer: the gate said a word was clipped here)"
    cuts = K.apply_tail(cuts, W, D.last_speech_end(A, W), dur)          # (c) tail rule
    cuts.sort(key=lambda c: (c["t0"], c["t1"]))
    for idx, c in enumerate(cuts):
        c["id"] = idx + 1
    plan = dict(version=1, inputs=E.get("inputs", []), input_s=round(dur, 2), words=W, ref_db=round(Z.ref, 1), threshold_db=round(Z.thr, 1),
                cuts=cuts, kept=[], folder=folder, manual=True)
    return plan, len(auto), script


# ---------------------------------------------------------------- join gate (energy + whisper re-check) and render
def matches(a: str, b: str, lang: str | None) -> bool:
    a, b = R.norm(a, lang), R.norm(b, lang)
    if not a or not b:
        return False
    nums = NUMBER_WORDS.get(lang or "", ())
    if nums and ((any(ch.isdigit() for ch in a) and b.startswith(nums)) or (any(ch.isdigit() for ch in b) and a.startswith(nums))):
        return True     # '3.' = 'third'
    if a == b or a in b or b in a:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.6


def full_gate(sp: D.Speech | None, out, joins, to_out, W, Z, x_src, with_speech: bool):
    """per join: (a) energy right before/after the cut in the SOURCE is silent (cut.join_gate), (b) whisper re-check of +-1.5 s
    of the output: the word before/after the join must be heard (differential: if whisper cannot hear it in the UNEDITED source
    either, the cut is not to blame). returns {join index: [reasons]}"""
    result = K.join_gate(joins, Z)
    if not with_speech or sp is None:
        return result
    lang = sp.lang
    words = []
    for w in W:
        c = (w["a"] + w["b"]) / 2
        o, inside = to_out(c)
        if inside:
            words.append((o - (w["b"] - w["a"]) / 2, o + (w["b"] - w["a"]) / 2, w["w"], c))
    words.sort()
    for q, j in enumerate(joins):
        t = j["out_t"]
        a0, a1 = max(0, t - 1.5), min(len(out) / SR, t + 1.5)
        before = [w for w in words if (w[0] + w[1]) / 2 <= t][-1:]
        after = [w for w in words if (w[0] + w[1]) / 2 > t][:1]
        missing = []
        heard = ""
        for w in before + after:
            if w[1] > a1 + 0.1 or w[0] < a0 - 0.1:
                continue
            if w[1] - w[0] < 0.03 * len(R.norm(w[2], lang)):
                continue        # impossibly short for its length = whisper hallucination, not speech
            for pad in (1.5, 3.0):           # second look with more context: short windows make whisper flaky
                b0, b1 = max(0, t - pad), min(len(out) / SR, t + pad)
                heard = sp.quick_text(out[int(b0 * SR):int(b1 * SR)])
                if any(matches(w[2], m, lang) for m in re.split(r"\s+", heard)):
                    break
            else:
                sc = w[3]
                src_heard = sp.quick_text(x_src[int(max(0, sc - 1.5) * SR):int((sc + 1.5) * SR)]) if x_src is not None else ""
                if not any(matches(w[2], m, lang) for m in re.split(r"\s+", src_heard)):
                    missing.append(w[2])
        if missing:
            result[q].append("word missing or clipped at the cut: " + ", ".join(missing) + ' (heard: "' + heard.strip()[:70] + '")')
    return result


def gated_render(sp, x, W, plan, off, Z, with_speech=True):
    """render + gate; failing joins are widened once (cut shrinks by up to 60 ms on each side); returns
    out, joins, to_out, failures [(join, reasons)], off (set: cuts switched off, incl. pause cuts too short to widen)"""
    off = set(off)
    Kd = {c["id"]: c for c in plan["cuts"]}
    for rnd in range(2):
        rng = K.active_ranges(plan, off)
        out, joins, to_out, keep = K.render(x, rng)
        gs = full_gate(sp, out, joins, to_out, W, Z, x, with_speech)
        bad = [q for q, v in gs.items() if v]
        for q, j in enumerate(joins):
            for i in j["ids"]:
                Kd[i]["gate"] = dict(status="failed" if gs[q] else ("widened" if Kd[i].get("widened") else "passed"), reason="; ".join(gs[q]))
        if not bad or rnd == 1:
            return out, joins, to_out, [(joins[q], gs[q]) for q in bad], off
        for q in bad:                                   # widen once
            for i in joins[q]["ids"]:
                c = Kd[i]
                w = 0.06
                if c["kind"] == "pause":
                    w = min(w, (c["t1"] - c["t0"] - 0.04) / 2)
                    if w <= 0.005:
                        off.add(i)
                        c["widened"] = "dropped"
                        continue
                    c["t0"] = round(c["t0"] + w, 3)
                    c["t1"] = round(c["t1"] - w, 3)
                else:
                    c["t0"] = round(min(c["t0"] + w, max(c["t0"], c["t0max"])), 3)
                    c["t1"] = round(max(c["t1"] - w, min(c["t1"], c["t1min"])), 3)
                c["widened"] = True
    return out, joins, to_out, [], off


# ---------------------------------------------------------------- measurement / summary
def measure(x, W, Z=None) -> dict:
    Z = Z or K.Envelope(x, W)
    dur = len(x) / SR
    voiced = float(np.mean(Z.db >= Z.thr))
    pz = np.zeros(max(1, len(W)))
    for a, b in Z.runs:
        if a < 0.05 or b > dur - 0.05:
            continue
        pz[K.word_of(W, a)] += b - a
    P: dict[str, list] = {"sentence_end": [], "comma": [], "inside": []}
    for k in range(len(W) - 1):
        P[K.ctx_of(W[k]["w"])].append(pz[k])
    stats = {}
    for c, v in P.items():
        v = np.array(v)
        stats[c] = dict(n=len(v), median=round(float(np.median(v)), 3) if len(v) else None, p90=round(float(np.percentile(v, 90)), 3) if len(v) else None,
                        zero_pct=round(100 * float(np.mean(v < 0.04)), 1) if len(v) else None,
                        ge030_pct=round(100 * float(np.mean(v >= 0.30)), 1) if len(v) else None)
    return dict(duration_s=round(dur, 1), words=len(W), wpm=round(len(W) / dur * 60, 1) if dur else 0, voiced_ratio=round(voiced, 3),
                pause=stats, threshold_db=round(Z.thr, 1))


def summary(input_s: float, o: dict, plan: dict) -> list[str]:
    kinds: dict[str, int] = {}
    for c in plan["cuts"]:
        key = "unsure (not cut)" if c["status"] == "unsure" else c["label"]
        kinds[key] = kinds.get(key, 0) + 1
    s = ["Input %.1f min -> output %.1f min" % (input_s / 60, o["duration_s"] / 60),
         "Cuts: " + ", ".join("%s %d" % kv for kv in sorted(kinds.items())),
         "Tempo %.0f words/min, voiced %.0f%%" % (o["wpm"], o["voiced_ratio"] * 100)]
    for c, v in o["pause"].items():
        if v["n"]:
            s.append("Pause %-12s n=%d  median %.2f  p90 %.2f  zero %.0f%%  >=0.3 s %.0f%%" % (c, v["n"], v["median"], v["p90"], v["zero_pct"], v["ge030_pct"]))
    return s


def output_words(W, plan, off, to_out, Z):
    """words that survive, on the output timeline [{w, a, b, p}] (a, b monotonic)"""
    rng = K.active_ranges(plan, off)
    Wo = []
    for w in K.surviving_words(W, rng, Z):
        s0, _ = to_out(w["a"])
        e0, _ = to_out(w["b"])
        Wo.append(dict(w=w["w"], a=round(s0, 3), b=round(max(e0, s0 + 0.01), 3), p=w.get("p", 1.0)))
    Wo.sort(key=lambda r: r["a"])
    return Wo, rng


# ---------------------------------------------------------------- before/after snippets for the listening page
def mp3(x, path):
    pcm = (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()
    K._ffmpeg_bytes(["-y", "-f", "s16le", "-ar", str(SR), "-ac", "1", "-i", "-", "-b:a", "56k", path], stdin=pcm)


def write_snippets(folder, x, out, plan, joins, to_out) -> None:
    """one 'before' (source around the cut) and one 'after' (preview around the join) mp3 per RETAKE cut (pause cuts are not
    listed on the page, so no snippets)"""
    pd = os.path.join(folder, "snippets")
    os.makedirs(pd, exist_ok=True)
    jid = {}
    for j in joins:
        for i in j["ids"]:
            jid[i] = j
    jobs = []
    for c in plan["cuts"]:
        if c["kind"] != "retake":
            continue
        i = c["id"]
        c["before"] = "snippets/%03d_before.mp3" % i
        c["after"] = "snippets/%03d_after.mp3" % i
        a0 = max(0, c["t0"] - 2.0)
        a1 = min(len(x) / SR, min(c["t1"], c["t0"] + 12) + 1.5)
        jobs.append((x[int(a0 * SR):int(a1 * SR)], os.path.join(folder, c["before"])))
        j = jid.get(i)
        o = to_out(c["t0"])[0] if j is None else j["out_t"]      # not active in the preview: show the would-be result
        jobs.append((out[int(max(0, o - 2.0) * SR):int((o + 2.0) * SR)], os.path.join(folder, c["after"])))
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda a: mp3(*a), jobs))


# ---------------------------------------------------------------- repeat gate
def inverse_map(joins, rng):
    """output time -> source time, from the joins of a render"""
    head = 0.0
    if rng and rng[0][0] <= 1e-6:
        head = rng[0][1]

    def f(o):
        src = head + o
        for j in joins:
            if j["out_t"] <= o:
                src = j["t1"] + (o - j["out_t"])
            else:
                break
        return src
    return f


def repeat_gate(sp: D.Speech, folder, out, plan, script, E, joins, rng, to_out, A, log=D._quiet):
    """returns (findings, tail_ok, tail_s). findings = [{o, t, ts, scan, heard, reason, deliberate}]"""
    lang = sp.lang
    tx, chunks = D.chunked_words(sp, out, log)
    with open(os.path.join(folder, "preview_words.json"), "w", encoding="utf-8") as f:
        json.dump(tx, f, ensure_ascii=False, indent=0)
    log("repeat gate: preview transcribed chunk by chunk (%d words)" % len(tx))
    Zo = K.Envelope(out, tx)
    src = inverse_map(joins, rng)
    found = []
    pieces = [(a, b, q) for q, (a, b, _) in enumerate(chunks)]
    known = {q: Wq for q, (_, _, Wq) in enumerate(chunks)}
    for c in D.merge_suspects(D.scan_b_known(sp, out, Zo, pieces, known)):                                    # (a)
        found.append(dict(o=c["t"], scan="restart (dip inside a long word)", heard='"…%s" | "%s…"' % (c["left"][-70:], c["right"][:70]), reason=c["reason"]))
    near = lambda o: any(abs(o - b["o"]) <= 1.0 for b in found)  # noqa: E731
    for k in R.half_words(tx, lang):                                                                            # (a2)
        o = tx[k + 1]["a"]
        if near(o):
            continue
        ctx = " ".join(w["w"] for w in tx[max(0, k - 4):k + 6])
        found.append(dict(o=round(o, 2), scan="half word + restart", heard='"%s"' % ctx, reason='Whisper wrote "%s" and then "%s"' % (tx[k]["w"], tx[k + 1]["w"])))
    for g0, g1, k in K.untranscribed_voice(Zo, tx):                                                            # (a3)
        o = (g0 + g1) / 2
        if near(o):
            continue
        ctx = " ".join(w["w"] for w in tx[max(0, k - 4):k + 5])
        found.append(dict(o=round(o, 2), scan="voice not transcribed", heard='%.2f s between "%s"' % (g1 - g0, ctx),
                          reason='there is sound Whisper did not write between the words (maybe a half word): "%s"' % sp.text(out, g0, g1)))
    last = None
    for r in R.ngram_repeats(tx, script, lang=lang):                                                            # (b)
        o1, o2 = tx[r["i"]]["a"], tx[r["j"]]["a"]
        if last and o2 - last["o2"] <= 3.0 and o1 - last["o1"] <= 3.0:
            last["o2"] = max(last["o2"], o2)
            last["words"].add(r["text"])
            continue
        last = dict(o1=o1, o2=o2, words={r["text"]})
        found.append(dict(o=o1, o2_ref=last, scan="repeated phrase"))
    for b in found:
        if "o2_ref" in b:
            s = b.pop("o2_ref")
            b["o2"] = s["o2"]
            ctx = " ".join(w["w"] for w in tx if s["o2"] - 0.01 <= w["a"] <= s["o2"] + 4)[:90]
            b["heard"] = '"%s" at %s again at %s: "%s"' % (" / ".join(sorted(s["words"])), mmss(s["o1"]), mmss(s["o2"]), ctx)
            b["reason"] = "said more often than the script has it" if script else "twice within 25 words"
    deliberate = E.get("deliberate", [])
    for b in found:
        ts = [src(b["o"])] + ([src(b["o2"])] if "o2" in b else [])
        b["t"] = round(ts[0], 2)
        b["ts"] = [round(t, 2) for t in ts]
        b["deliberate"] = next((k.get("reason", "") for k in deliberate if any(abs(t - k["t"]) <= DELIBERATE_MARGIN for t in ts)), None)
    found.sort(key=lambda b: b["o"])
    s = D.last_speech_end(A, plan["words"])
    tail = len(out) / SR - to_out(s)[0] if s is not None else 0.0
    return found, tail <= TAIL_MAX + 1e-3, tail


# ---------------------------------------------------------------- word list of the FINISHED voice
def fresh_words(sp: D.Speech, y, log=D._quiet) -> list[dict]:
    """The word list of a cut voice = what is HEARD in it: a fresh chunk-by-chunk transcription of the cut audio itself.
    (Mapping the source words through the cut map is wrong twice: source Whisper swallows retake islands, so audible words are
    missing, and words stretched over a cut edge are kept or dropped by guesswork.) A "word" with no voiced 10 ms frame under
    it is a Whisper hallucination on silence (e.g. a subtitle credit in the 0.25 s tail) and is dropped: it would become a
    caption. returns [{w, a, b, p}] sorted, b > a"""
    W, _ = D.chunked_words(sp, y, log)
    out = [dict(w=w["w"], a=round(float(w["a"]), 3), b=round(max(float(w["b"]), float(w["a"]) + 0.01), 3), p=w.get("p", 1.0)) for w in W]
    out.sort(key=lambda r: r["a"])
    Z = K.Envelope(y, out)
    heard = [w for w in out if (Z.db[int(w["a"] * 100):max(int(w["b"] * 100), int(w["a"] * 100) + 1)] >= Z.thr).any()]
    if len(heard) < len(out):
        log("dropped %d transcribed words with no voice under them: %s" % (len(out) - len(heard), " ".join(w["w"] for w in out if w not in heard)))
    return heard
