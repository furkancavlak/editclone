"""Cutting side of the voice chain: silence envelope, cut plan (retakes + pause tightening + tail), render with fades,
join gate, loudness. No model here: pure numpy, testable with synthetic audio.

Rules carried over (hard-won on real recordings):
- pause targets (s): sentence end 0.10, comma 0.07, inside a sentence 0.06; raw silence below ACT_ABOVE is left alone
  (process the voice as little as possible)
- every cut sits in a silent spot; 30 ms fade at each join; the gate refuses a join whose edge is loud (a cut word)
- a failing join is widened once (cut shrinks up to 60 ms per side); still failing -> that cut is DROPPED and listed
- a retake keeps the LAST take; unsure retakes (confidence < CUT_CONFIDENCE) are not cut, only listed
- the voice ends <= 0.25 s after the last spoken island (a rustle after it is cut)

Cut records (dicts): kind 'retake' | 'pause', t0, t1 (source seconds), i, j (word range of a retake), removed, kept_text,
label, reason, confidence, status 'proposed' | 'unsure', active, bound_first, bound_last (word boundaries it covers),
t0max, t1min (how far widening may go), id.
"""
from __future__ import annotations

import bisect
import os
import re
from typing import Callable

import numpy as np

from . import repeats as R

SR = 48000
HOP = SR // 100            # 10 ms envelope frames
FADE = 0.030
TARGET = {"sentence_end": 0.10, "comma": 0.07, "inside": 0.06}
ACT_ABOVE = {"sentence_end": 0.15, "comma": 0.12, "inside": 0.18}
RETAKE_KEEP = {"sentence_end": 0.10, "comma": 0.07, "inside": 0.04}
TAIL = 0.25
CTX_LABEL = {"sentence_end": "sentence end", "comma": "comma", "inside": "inside a sentence"}


def ctx_of(w: str) -> str:
    if re.search(r"[.?!…]['\"]?$", w):
        return "sentence_end"
    if re.search(r"[,;:]$", w):
        return "comma"
    return "inside"


class Envelope:
    """10 ms energy envelope + silent runs (silence = 20 dB below the speech median).
    W = words (dicts with a, b) used for the speech median; with no words the 80th percentile stands in."""

    def __init__(self, x: np.ndarray, W: list[dict]):
        n = len(x) // HOP
        f = x[:n * HOP].reshape(n, HOP)
        self.db = 20 * np.log10(np.sqrt((f ** 2).mean(1)) + 1e-9)
        sp = [self.db[int(w["a"] * 100):int(w["b"] * 100)] for w in W if w["b"] > w["a"]]
        sp = [s for s in sp if len(s)]
        self.ref = float(np.median(np.concatenate(sp))) if sp else float(np.percentile(self.db, 80))
        self.floor = float(np.percentile(self.db, 5))
        self.thr = max(self.ref - 20, self.floor + 6)
        m = self.db < self.thr
        runs = []
        i = 0
        while i < n:
            if m[i]:
                j = i
                while j < n and m[j]:
                    j += 1
                if j - i >= 3:
                    runs.append((i / 100, j / 100))
                i = j
            else:
                i += 1
        merged: list[tuple[float, float]] = []      # a one-frame blip inside a silence must not split it (blip <= 40 ms)
        for r in runs:
            if merged and r[0] - merged[-1][1] <= 0.041:
                merged[-1] = (merged[-1][0], r[1])
            else:
                merged.append(r)
        self.runs = merged
        self.n = n

    def energy(self, a: float, b: float) -> float:
        i, j = max(0, int(a * 100)), max(1, int(b * 100))
        s = self.db[i:max(j, i + 1)]
        return float(s.mean()) if len(s) else -99.0

    def between(self, ue: float, vs: float, wide: float = 3.0) -> tuple[float, float] | None:
        """silent run between a word ending at ue and the next one starting at vs: (a, b) or None"""
        best = None
        bo = 0
        for a, b in self.runs:
            if b < ue - 0.15 or a > vs + 0.15:
                continue
            if a < ue - wide or b > vs + wide:
                continue
            ov = min(b, vs + 0.1) - max(a, ue - 0.1)
            if ov > bo:
                bo = ov
                best = (a, b)
        return best

    def clean_point(self, lo: float, hi: float, side: str) -> tuple[float, float]:
        """quietest cut point in [lo, hi]: 20 ms before it ('left') or after it ('right')"""
        best = (1e9, lo)
        for i in range(int(max(0.02, lo) * 100), int(hi * 100) + 1):
            p = i / 100
            v = self.energy(p - 0.02, p) if side == "left" else self.energy(p, p + 0.02)
            if v < best[0]:
                best = (v, p)
        return best[1], best[0]

    def quietest(self, lo: float, hi: float) -> float:
        i, j = max(0, int(lo * 100)), max(1, int(hi * 100))
        s = self.db[i:j]
        return (i + int(np.argmin(s)) + 0.5) / 100 if len(s) else (lo + hi) / 2


def word_of(W: list[dict], a: float) -> int:
    """index of the word a silent run starting at time a belongs to: the word ending next to it, else the one spoken over it"""
    st = [w["a"] for w in W]
    k0 = bisect.bisect_right(st, a) - 1
    best = None
    bd = 9.0
    for k in range(max(0, k0 - 3), min(len(W), k0 + 4)):
        d = abs(W[k]["b"] - a)
        if d <= 0.35 and d < bd:
            best, bd = k, d
    return best if best is not None else max(0, k0)


def plan_cuts(W: list[dict], Z: Envelope, dur: float, script: str | None = None, lang: str | None = "tr") -> tuple[list[dict], list[dict]]:
    """all cuts (retake + pause + head/tail). returns (cuts, kept). Unsure retakes sit in cuts with active=False
    (not cut): they go to the listening list."""
    n = len(W)
    cuts: list[dict] = []
    candidates, kept = R.find(W, script, lang)
    for r in R.merge(candidates):
        i, j = r["i"], r["j"]
        u = W[i - 1] if i > 0 else None
        R1 = Z.between(u["b"], W[i]["a"]) if u else (0.0, max(0.0, W[0]["a"] - 0.02))
        R2 = Z.between(W[j - 1]["b"], W[j]["a"])
        T = RETAKE_KEEP[ctx_of(u["w"])] if u else 0.10
        k = max(0.02, T / 2)
        if R1 is None:
            p = Z.quietest((u["b"] if u else 0) - 0.05, W[i]["a"] + 0.05)
            R1 = (p, p)
            kl = 0.0
        else:
            kl = min(k, (R1[1] - R1[0]) / 2)
        if R2 is None:
            p = Z.quietest(W[j - 1]["b"] - 0.05, W[j]["a"] + 0.05)
            R2 = (p, p)
            kr = 0.0
        else:
            kr = min(k, (R2[1] - R2[0]) / 2)
        t0, t1 = R1[0] + kl, R2[1] - kr
        if t1 <= t0 + 0.05:
            continue
        unsure = r["confidence"] < R.CUT_CONFIDENCE
        extra = ""
        lim = Z.ref - 16                      # same limit as the gate: an edge in speech is repaired or the cut is demoted
        if Z.energy(t0 - 0.02, t0) > lim:
            t0, _ = Z.clean_point(t0 - 0.15, t0 + 0.15, "left")
        if Z.energy(t1, t1 + 0.02) > lim:
            t1, _ = Z.clean_point(t1 - 0.15, t1 + 0.15, "right")
        if t1 <= t0 + 0.05:
            continue
        if Z.energy(t0 - 0.02, t0) > lim or Z.energy(t1, t1 + 0.02) > lim:
            unsure = True
            extra = " (no clean cut point: the recording flows on; cutting would clip a word)"
        cuts.append(dict(kind="retake", t0=round(t0, 3), t1=round(t1, 3), i=i, j=j,
                         removed=" ".join(w["w"] for w in W[i:j]), kept_text=" ".join(w["w"] for w in W[j:j + 8]),
                         label="unsure" if unsure else r["kind"],
                         reason=r["reason"] + extra + (f" ({len(r['parts'])} attempts in the recording)" if len(r["parts"]) > 1 else ""),
                         confidence=r["confidence"], status="unsure" if unsure else "proposed", active=not unsure,
                         bound_first=i - 1, bound_last=j - 1, t0max=round(R1[1], 3), t1min=round(R2[0], 3)))
    # pauses: every silent run is judged on its own (whisper stretches words over silences, so word gaps are unreliable)
    if W:
        Rh = next(((a, b) for a, b in Z.runs if a < 0.05), None)
        if Rh and Rh[1] - Rh[0] >= 0.30 and Rh[1] - 0.12 > 0.15:
            cuts.append(dict(kind="pause", t0=0.0, t1=round(Rh[1] - 0.12, 3), bound_first=-1, bound_last=-1, label="head silence",
                             reason="recording head shortened to 0.12 s", raw=round(Rh[1] - Rh[0], 2), target=0.12,
                             removed="", kept_text=W[0]["w"], confidence=1.0, status="proposed", active=True, edge=True,
                             t0max=Rh[1], t1min=0.0))
        Rt = next(((a, b) for a, b in reversed(Z.runs) if b > dur - 0.05), None)
        if Rt and Rt[1] - Rt[0] >= 0.30 and dur - (Rt[0] + 0.15) > 0.15:
            cuts.append(dict(kind="pause", t0=round(Rt[0] + 0.15, 3), t1=round(dur, 3), bound_first=n - 1, bound_last=n - 1,
                             label="tail silence", reason="recording end shortened to 0.15 s", raw=round(Rt[1] - Rt[0], 2),
                             target=0.15, removed="", kept_text=W[-1]["w"], confidence=1.0, status="proposed", active=True, edge=True,
                             t0max=dur, t1min=Rt[0]))
    for a, b in Z.runs:
        if a < 0.05 or b > dur - 0.05 or not W:
            continue
        k = word_of(W, a)
        ct = ctx_of(W[k]["w"])
        r = b - a
        if r <= ACT_ABOVE[ct]:
            continue
        T = TARGET[ct]
        h = max(0.025, T / 2)
        t0, t1 = a + h, b - h
        if t1 - t0 < 0.05:
            continue
        cuts.append(dict(kind="pause", t0=round(t0, 3), t1=round(t1, 3), bound_first=k, bound_last=k, label="pause " + CTX_LABEL[ct],
                         reason="%.2f s of silence shortened to %.2f s (%s)" % (r, T, CTX_LABEL[ct]), raw=round(r, 2), target=T,
                         removed="", kept_text=" ".join(w["w"] for w in W[max(0, k - 2):k + 3]), confidence=1.0, status="proposed",
                         active=True, ctx=ct, t0max=round((t0 + t1) / 2 - 0.02, 3), t1min=round((t0 + t1) / 2 + 0.02, 3)))
    cuts.sort(key=lambda c: (c["t0"], c["t1"]))
    for idx, c in enumerate(cuts):
        c["id"] = idx + 1
    kept_out = [dict(t=W[x["i"]]["a"], text=x["text"], reason=x["reason"]) for x in kept]
    return cuts, kept_out


def apply_tail(cuts: list[dict], W: list[dict], last_speech_end: float | None, dur: float) -> list[dict]:
    """cut everything later than TAIL s after the last spoken island (rustle after the last word).
    last_speech_end = end (s) of the last island that holds real speech, or None."""
    if last_speech_end is None or dur - last_speech_end <= 0.30:
        return cuts
    s = last_speech_end
    n = len(W) + 1000           # boundary index no retake covers: the cut is never suppressed
    tail = dict(kind="pause", t0=round(s + TAIL, 3), t1=round(dur, 3), bound_first=n, bound_last=n, label="recording end",
                reason="recording ends %.2f s after the last word (the next %.1f s: silence or rustle)" % (TAIL, dur - s - TAIL),
                raw=round(dur - s, 2), target=TAIL, removed="", kept_text="", confidence=1.0, status="proposed", active=True,
                edge=True, t0max=round(dur, 3), t1min=round(s + TAIL, 3))
    out = [c for c in cuts if not (c["kind"] == "pause" and c["t0"] >= s - 0.01)] + [tail]
    out.sort(key=lambda c: (c["t0"], c["t1"]))
    for q, c in enumerate(out):
        c["id"] = q + 1
    return out


def active_ranges(plan: dict, off: set[int] | list[int]) -> list[list]:
    """cuts that apply: retakes first, then pause cuts not covered by an active retake. returns sorted merged intervals"""
    off = set(off)
    K = [c for c in plan["cuts"] if c["id"] not in off]
    suppressed: set[int] = set()
    for c in K:
        if c["kind"] == "retake":
            suppressed.update(range(c["bound_first"], c["bound_last"] + 1))
    rng = []
    for c in K:
        if c["kind"] == "pause" and c["bound_first"] in suppressed:
            continue
        rng.append([c["t0"], c["t1"], [c["id"]]])
    rng.sort()
    out: list[list] = []
    for a in rng:
        if out and a[0] <= out[-1][1] + 1e-6:
            out[-1][1] = max(out[-1][1], a[1])
            out[-1][2] += a[2]
        else:
            out.append(a)
    return out


def render(x: np.ndarray, ranges: list[list]):
    """cut the intervals out, fade 30 ms at each join. returns out, joins [{out_t, t0, t1, ids}], map(t)->(out time, inside), keep"""
    dur = len(x) / SR
    keep = []
    p = 0.0
    for a, b, _ids in ranges:
        if a > p:
            keep.append((p, a))
        p = max(p, b)
    if p < dur:
        keep.append((p, dur))
    parts = []
    joins = []
    cum = 0.0
    for q, (a, b) in enumerate(keep):
        seg = x[int(round(a * SR)):int(round(b * SR))].copy()
        if q > 0:
            f = min(int(FADE * SR), len(seg) // 2)
            if f:
                seg[:f] *= (0.5 - 0.5 * np.cos(np.pi * np.arange(f) / f))
        if q < len(keep) - 1:
            f = min(int(FADE * SR), len(seg) // 2)
            if f:
                seg[-f:] *= (0.5 + 0.5 * np.cos(np.pi * np.arange(f) / f))
            cum += len(seg) / SR
            joins.append(dict(out_t=round(cum, 3), t0=b, t1=keep[q + 1][0], ids=next((r[2] for r in ranges if abs(r[0] - b) < 1e-6), [])))
        parts.append(seg)
    out = np.concatenate(parts) if parts else x[:0]
    if not keep:
        keep = [(0.0, 0.0)]
    starts = np.array([k[0] for k in keep])
    cums = np.concatenate([[0.0], np.cumsum([b - a for a, b in keep])])

    def to_out(t: float) -> tuple[float, bool]:
        q = max(0, int(np.searchsorted(starts, t, side="right")) - 1)
        a, b = keep[q]
        return float(cums[q] + min(max(t, a), b) - a), (a <= t <= b)
    return out, joins, to_out, keep


def join_gate(joins: list[dict], Z: Envelope) -> dict[int, list[str]]:
    """energy gate: the source right before/after each cut must be silent. returns {join index: [reasons]} (empty = pass).
    A cut word shows up as loud edge energy."""
    result = {}
    lim = Z.ref - 16
    for q, j in enumerate(joins):
        reasons = []
        e0 = Z.energy(j["t0"] - 0.02, j["t0"])
        e1 = Z.energy(j["t1"], j["t1"] + 0.02)
        if e0 > lim:
            reasons.append("loud right before the cut (%.0f dB, limit %.0f)" % (e0, lim))
        if e1 > lim:
            reasons.append("loud right after the cut (%.0f dB, limit %.0f)" % (e1, lim))
        result[q] = reasons
    return result


def gated_render(x: np.ndarray, plan: dict, off, Z: Envelope):
    """render + energy gate; failing joins are widened once; cuts that still fail are dropped. returns out, joins, to_out, dropped
    where dropped = [(cut, reason)] cuts removed because their join stayed loud."""
    off = set(off)
    K = {c["id"]: c for c in plan["cuts"]}
    dropped = []
    for rnd in range(3):
        rng = active_ranges(plan, off)
        out, joins, to_out, keep = render(x, rng)
        gs = join_gate(joins, Z)
        bad = [q for q, v in gs.items() if v]
        if not bad:
            return out, joins, to_out, dropped
        for q in bad:
            for i in joins[q]["ids"]:
                c = K[i]
                if rnd == 0:                                   # widen once
                    w = 0.06
                    if c["kind"] == "pause":
                        w = min(w, (c["t1"] - c["t0"] - 0.04) / 2)
                        if w <= 0.005:
                            off.add(i)
                            dropped.append((c, "; ".join(gs[q])))
                            continue
                        c["t0"] = round(c["t0"] + w, 3)
                        c["t1"] = round(c["t1"] - w, 3)
                    else:
                        c["t0"] = round(min(c["t0"] + w, max(c["t0"], c["t0max"])), 3)
                        c["t1"] = round(max(c["t1"] - w, min(c["t1"], c["t1min"])), 3)
                    c["widened"] = True
                else:                                          # still loud after widening: drop the cut, list it
                    if i not in off:
                        off.add(i)
                        dropped.append((c, "; ".join(gs[q])))
    rng = active_ranges(plan, off)
    out, joins, to_out, keep = render(x, rng)
    return out, joins, to_out, dropped


def voiced_middle(Z: Envelope, w: dict) -> float:
    """middle of the VOICED part of a word. Whisper stretches words over neighbouring silences, so the plain middle can sit
    inside a cut that ends in silence right before the real sound."""
    i, j = max(0, int(w["a"] * 100)), max(1, int(w["b"] * 100))
    v = np.nonzero(Z.db[i:j] >= Z.thr)[0]
    if len(v):
        return (i + int(v[0]) + i + int(v[-1]) + 1) / 200
    return (w["a"] + w["b"]) / 2


def surviving_words(W: list[dict], ranges: list[list], Z: Envelope | None = None) -> list[dict]:
    """words that survive the cuts (decided on the voiced middle when the envelope Z is given)"""
    mid: Callable[[dict], float] = (lambda w: voiced_middle(Z, w)) if Z is not None else (lambda w: (w["a"] + w["b"]) / 2)
    return [w for w in W if not any(a <= mid(w) < b for a, b, _ in ranges)]


def untranscribed_voice(Z: Envelope, W: list[dict], gap: float = 0.40, voiced: float = 0.10) -> list[tuple[float, float, int]]:
    """voiced sound between two transcribed words that whisper did not write. Z must be the envelope of the audio the words
    live in. A gap >= `gap` with >= `voiced` s clearly voiced (6 dB above the silence threshold) holds untranscribed speech.
    returns [(a, b, k)] (gap after word k)"""
    out = []
    for k in range(len(W) - 1):
        g0, g1 = W[k]["b"], W[k + 1]["a"]
        if g1 - g0 < gap:
            continue
        s = Z.db[int(g0 * 100):int(g1 * 100)]
        if float((s >= Z.thr + 6).sum()) / 100 >= voiced:
            out.append((g0, g1, k))
    return out


# ---------------------------------------------------------------- audio io + loudness
def _ffmpeg_bytes(args: list, stdin: bytes | None = None, timeout: float = 600) -> bytes:
    from editclone.gates.common import ffmpeg_bytes
    return ffmpeg_bytes(args, stdin=stdin, timeout=timeout)


def load(path: str | os.PathLike) -> np.ndarray:
    """any audio/video file -> mono float32 at SR (first audio stream)"""
    raw = _ffmpeg_bytes(["-i", path, "-map", "0:a:0", "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"])
    return np.frombuffer(raw, np.float32).copy()


def _biquad(b, a, x):
    from scipy.signal import lfilter
    return lfilter(np.array(b) / a[0], np.array(a) / a[0], x)


def _bs1770(x: np.ndarray, rate: int) -> float:
    """ITU-R BS.1770-4 integrated loudness (K-weighting, 400 ms blocks, 75 % overlap, -70 LUFS absolute and -10 LU relative
    gate), the same algorithm pyloudnorm implements, for a mono signal."""
    w0 = 2 * np.pi * 1500.0 / rate
    A = 10 ** (4.0 / 40)
    alpha = np.sin(w0) / (2 * (1 / np.sqrt(2)))
    c = np.cos(w0)
    shelf_b = [A * ((A + 1) + (A - 1) * c + 2 * np.sqrt(A) * alpha), -2 * A * ((A - 1) + (A + 1) * c),
               A * ((A + 1) + (A - 1) * c - 2 * np.sqrt(A) * alpha)]
    shelf_a = [(A + 1) - (A - 1) * c + 2 * np.sqrt(A) * alpha, 2 * ((A - 1) - (A + 1) * c), (A + 1) - (A - 1) * c - 2 * np.sqrt(A) * alpha]
    w0 = 2 * np.pi * 38.0 / rate
    alpha = np.sin(w0) / (2 * 0.5)
    c = np.cos(w0)
    hp_b = [(1 + c) / 2, -(1 + c), (1 + c) / 2]
    hp_a = [1 + alpha, -2 * c, 1 - alpha]
    y = _biquad(hp_b, hp_a, _biquad(shelf_b, shelf_a, x.astype(np.float64)))
    T = len(y) / rate
    Tg, step = 0.4, 0.25
    nb = int(np.round((T - Tg) / (Tg * step))) + 1
    z = np.array([np.mean(y[int(Tg * j * step * rate):int(Tg * (j * step + 1) * rate)] ** 2) for j in range(nb)])
    with np.errstate(divide="ignore"):
        l = -0.691 + 10.0 * np.log10(z)
    gated = z[l >= -70.0]
    if not len(gated):
        return -70.0
    rel = -0.691 + 10.0 * np.log10(np.mean(gated)) - 10.0
    gated = z[(l > rel) & (l > -70.0)]
    if not len(gated):
        return -70.0
    return float(-0.691 + 10.0 * np.log10(np.mean(gated)))


def lufs(x: np.ndarray) -> float:
    """integrated loudness (BS.1770; pyloudnorm when installed, the same algorithm built in otherwise). Silent/short -> -70"""
    if len(x) < SR * 0.5 or float(np.abs(x).max()) < 1e-6:
        return -70.0
    try:
        import pyloudnorm as pyln
    except ImportError:
        return _bs1770(x, SR)
    return float(pyln.Meter(SR).integrated_loudness(x.astype(np.float64)))


def set_level(x: np.ndarray, target: float) -> tuple[np.ndarray, float]:
    """flat gain to the target (no compressor, no loudnorm: dynamics untouched); never clips (peak capped at 0.98).
    returns y, gain dB"""
    g = target - lufs(x)
    y = x * (10 ** (g / 20))
    pk = float(np.abs(y).max()) if len(y) else 0.0
    if pk > 0.98:
        y = y * (0.98 / pk)
    return y.astype(np.float32), g
