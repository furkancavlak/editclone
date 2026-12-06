"""Retake hunt on a word list (no audio, no model).

A retake = an earlier attempt A (words i..j-1) repeated by a later attempt B (words j..): cut A, keep the LAST take.
  restart : A is a prefix of B (whole-sentence restart or a stumbled word/phrase said again)
  diverge : A starts like B for >= 3 words, then goes off (the stumble was transcribed as something else)
A deliberate repeat of ONE identical word with no pause ("very very", "tek tek") is never cut. Improvised sentences are never
cut for "not being in the script"; a script only adds a small confidence bonus.
Words are dicts {w, a, b} (text, start s, end s). confidence >= CUT_CONFIDENCE is cut; UNSURE_CONFIDENCE..CUT_CONFIDENCE is
"unsure": listed for listening, not cut. Thresholds were tuned on real talking-head recordings; keep them.
"""
from __future__ import annotations

import difflib
import re
import unicodedata

CUT_CONFIDENCE = 0.60
UNSURE_CONFIDENCE = 0.40
MAX_ATTEMPT_WORDS = 40     # longest earlier attempt, in words
MAX_SPAN_S = 40.0          # seconds between attempt start and the restart

_TR_KEEP = re.compile(r"[^a-zçğıöşü0-9]")


def norm(w: str, lang: str | None = "tr") -> str:
    """Comparable form of a word. Turkish dotted/dotless I casing only when lang is 'tr'."""
    if lang == "tr":
        w = w.replace("İ", "i").replace("I", "ı").lower()
        return _TR_KEEP.sub("", w)
    w = unicodedata.normalize("NFC", w.lower())
    return "".join(ch for ch in w if unicodedata.category(ch)[0] in "LN")


def fuzzy_equal(a: str, b: str) -> bool:
    """same, a fragment (prefix) of the other, or very similar spelling"""
    if a == b:
        return True
    if not a or not b:
        return False
    s, l = (a, b) if len(a) <= len(b) else (b, a)
    if len(s) >= 2 and l.startswith(s):
        return True
    return len(s) >= 4 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def sentence_end(w: str) -> bool:
    return bool(re.search(r"[.?!…]['\"]?$", w))


def script_trigrams(script: str | None, lang: str | None = "tr") -> set[tuple[str, ...]]:
    t = [norm(x, lang) for x in re.split(r"\s+", script or "") if norm(x, lang)]
    return {tuple(t[k:k + 3]) for k in range(len(t) - 2)}


def find(W: list[dict], script: str | None = None, lang: str | None = "tr") -> tuple[list[dict], list[dict]]:
    """returns (candidates, kept): candidates [{i, j, L, p, kind, confidence, reason, gap}], deliberate repeats kept"""
    t = [norm(x["w"], lang) for x in W]
    n = len(W)
    ng = script_trigrams(script, lang) if script else None
    best: dict[tuple[int], dict] = {}
    kept: list[dict] = []
    for j in range(1, n):
        for L in range(1, MAX_ATTEMPT_WORDS + 1):
            i = j - L
            if i < 0 or W[j]["a"] - W[i]["a"] > MAX_SPAN_S:
                break
            if not t[i] or not t[j]:
                continue
            p = 0
            while p < L and j + p < n and fuzzy_equal(t[i + p], t[j + p]):
                p += 1
            if p == 0:
                continue
            gap = W[j]["a"] - W[j - 1]["b"]
            fragment = (p == L and t[j - 1] != t[j + L - 1] and len(t[j - 1]) < len(t[j + L - 1])) if p == L else False
            c = None
            if p == L:
                if L == 1:
                    if fragment:
                        c, kind, why = 0.85, "half-word", "a broken-off word said again at once"
                    elif gap >= 0.30:
                        c, kind, why = 0.62, "word-repeat", "the same word said again after a pause"
                    else:
                        kept.append(dict(i=i, j=j, text=W[i]["w"], reason="deliberate repeat (same word, no pause)"))
                elif L == 2:
                    c = 0.72 + (0.1 if fragment or gap >= 0.25 or sentence_end(W[j - 1]["w"]) or W[j - 1]["w"].endswith(",") else 0)
                    kind, why = "phrase-repeat", "a two-word phrase said twice in a row"
                else:
                    c = min(0.95, 0.82 + 0.02 * L)
                    kind, why = "restart", "sentence or phrase started again; the earlier attempt is a full repeat"
            elif p >= 3 and p >= 0.5 * L:
                c = 0.45 + 0.4 * p / L
                kind, why = "restart-diverged", "the earlier attempt starts the same but goes off half way (a stumble)"
            if c is None:
                continue
            if ng is not None:
                a3 = {tuple(t[i + k:i + k + 3]) for k in range(max(0, min(L, 6) - 2))}
                if a3 and a3 <= ng:
                    c += 0.08
            if L == 1:
                c = min(c, 0.9)
            k = (j,)
            if k not in best or (c, L) > (best[k]["confidence"], best[k]["L"]):
                best[k] = dict(i=i, j=j, L=L, p=p, kind=kind, confidence=round(min(c, 0.98), 2), reason=why, gap=round(gap, 2))
    return sorted(best.values(), key=lambda x: x["i"]), kept


def _explained(a: dict, accepted: list[dict]) -> bool:
    """a candidate that only lines up A's inside with B's inside of an already accepted retake (shifted diagonal) is not a retake"""
    for o in accepted:
        if (a["j"] - a["i"]) == (o["j"] - o["i"]) and o["i"] < a["i"] < o["i"] + o["p"]:
            return True
        if (a["j"] - a["i"]) != (o["j"] - o["i"]) and o["i"] <= a["i"] < o["j"] and o["j"] < a["j"] <= o["j"] + o["p"]:
            return True
    return False


def merge(candidates: list[dict]) -> list[dict]:
    """accept confident candidates first, drop shifted-diagonal ghosts, merge chained ones (A1 A2 A3 -> cut A1 A2, keep A3).
    Weak ones overlapping a confident cut are absorbed. returns [{i, j, confidence, kind, reason, parts}]"""
    accepted: list[dict] = []
    for a in sorted([x for x in candidates if x["confidence"] >= UNSURE_CONFIDENCE], key=lambda x: (-x["confidence"], -x["p"], x["i"])):
        if _explained(a, accepted):
            continue
        accepted.append(a)
    candidates = sorted(accepted, key=lambda x: x["i"])
    out: list[dict] = []
    for cut in (True, False):
        for a in candidates:
            if (a["confidence"] >= CUT_CONFIDENCE) != cut or a["confidence"] < UNSURE_CONFIDENCE:
                continue
            target = None
            for o in out:
                if a["i"] < o["j"] and o["i"] < a["j"] and (o["confidence"] >= CUT_CONFIDENCE) == cut:
                    target = o
                    break
                if cut and (a["i"] == o["j"] or a["j"] == o["i"]) and o["confidence"] >= CUT_CONFIDENCE:
                    target = o
                    break
            if target is None:
                if not cut and any(a["i"] < o["j"] and o["i"] < a["j"] for o in out):
                    continue
                out.append(dict(a, parts=[a["kind"]]))
            else:
                target["i"] = min(target["i"], a["i"])
                target["j"] = max(target["j"], a["j"])
                target["confidence"] = min(target["confidence"], a["confidence"]) if a["confidence"] < target["confidence"] - 0.15 else target["confidence"]
                target["parts"].append(a["kind"])
                if len(target["parts"]) > 1:
                    target["reason"] = "several attempts in a row; the last one is kept"
    return sorted(out, key=lambda x: x["i"])


# ---------------------------------------------------------------- leftovers in a transcript (hidden repeats seen in text)
def half_words(W: list[dict], lang: str | None = "tr") -> list[int]:
    """Whisper marks a broken-off word with '...': "Her... Her bölümün". A word ending in '...' that the next word repeats
    (same word, or the next word starts with it) is a no-pause restart. returns [k] (word index)"""
    out = []
    for k in range(len(W) - 1):
        if not re.search(r"(\.\.\.|…)$", W[k]["w"]):
            continue
        a, b = norm(W[k]["w"], lang), norm(W[k + 1]["w"], lang)
        if len(a) >= 2 and b.startswith(a):
            out.append(k)
    return out


def ngram_repeats(W: list[dict], script: str | None = None, window: int = 25, lang: str | None = "tr") -> list[dict]:
    """3-word sequences that repeat within `window` words; with a script only those said more often than the script has
    them. (A count over the whole recording flagged recap sentences minutes apart; real leftovers sit within seconds.)
    returns [{i, j, text}] (earlier, later word index)"""
    t = [norm(w["w"], lang) for w in W]
    idx = [k for k in range(len(t)) if t[k]]
    tt = [t[k] for k in idx]
    where: dict[tuple[str, ...], list[int]] = {}
    for k in range(len(tt) - 2):
        where.setdefault(tuple(tt[k:k + 3]), []).append(k)
    in_script: dict[tuple[str, ...], int] = {}
    if script:
        s = [norm(v, lang) for v in re.split(r"\s+", script) if norm(v, lang)]
        for k in range(len(s) - 2):
            in_script[tuple(s[k:k + 3])] = in_script.get(tuple(s[k:k + 3]), 0) + 1
    out = []
    for g, ks in where.items():
        if len(ks) < 2:
            continue
        if script is not None and len(ks) <= in_script.get(g, 0):
            continue
        for p, q in zip(ks, ks[1:]):
            if q - p > window:
                continue
            out.append(dict(i=idx[p], j=idx[q], text=" ".join(g)))
    return sorted(out, key=lambda r: r["j"])
