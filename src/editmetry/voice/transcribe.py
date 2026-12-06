"""Speech side of the voice chain: local faster-whisper (never downloads), chunk-by-chunk transcript, speech islands,
hidden-restart scans A and B.

Why chunked: one Whisper pass over a long recording swallows whole retakes (1484 words heard vs 1555 chunk by chunk on a
14.8 min recording) and writes no-pause restarts as ONE stretched word. Scans A/B look for exactly those. Thresholds
below were tuned on real voices (naive variants drowned in stop-consonant false alarms): keep them.

Settings (environment): EDITMETRY_WHISPER_MODEL (default large-v3-turbo, or a model folder), EDITMETRY_WHISPER_DEVICE
(auto | cuda | cpu), EDITMETRY_CUDA_DLL (extra folder with cuBLAS/cuDNN DLLs on Windows; optional).
"""
from __future__ import annotations

import os
import pathlib
import re
from typing import Callable

import numpy as np

from . import cut as K
from . import repeats as R

SR = K.SR
ISLAND_SILENCE = 0.30   # island = speech between silent runs at least this long
ISLAND_MIN = 0.12
ISLAND_SHORT = 0.25     # shorter islands are not transcribed
PAD = 0.12
A_SILENCE = 0.15
A_EDGE = 0.30
B_PAD = 0.08
SHORT_TEXT = "(very short sound)"

# faster-whisper model name -> huggingface cache folder (a model that is not on disk is NEVER downloaded)
MODEL_FOLDER = {
    "large-v3-turbo": "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo",
    "turbo": "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo",
    "large-v3": "models--Systran--faster-whisper-large-v3",
    "medium": "models--Systran--faster-whisper-medium",
    "small": "models--Systran--faster-whisper-small",
    "base": "models--Systran--faster-whisper-base",
    "tiny": "models--Systran--faster-whisper-tiny",
}

Log = Callable[[str], None]


def _quiet(_: str) -> None:
    pass


def hf_cache() -> pathlib.Path:
    for k in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        if os.environ.get(k):
            return pathlib.Path(os.environ[k])
    if os.environ.get("HF_HOME"):
        return pathlib.Path(os.environ["HF_HOME"]) / "hub"
    return pathlib.Path.home() / ".cache" / "huggingface" / "hub"


def model_name() -> str:
    return os.environ.get("EDITMETRY_WHISPER_MODEL", "large-v3-turbo")


def model_ready(name: str | None = None) -> tuple[bool, str]:
    """(present?, folder looked at). A directory path given as the model counts as present when it exists."""
    name = name or model_name()
    if os.path.isdir(name):
        return True, name
    folder = hf_cache() / MODEL_FOLDER.get(name, "models--Systran--faster-whisper-" + name)
    ok = (folder / "snapshots").is_dir() and any((folder / "snapshots").iterdir())
    return ok, str(folder)


def to16k(x: np.ndarray) -> np.ndarray:
    from scipy.signal import resample_poly
    return resample_poly(x, 1, 3).astype(np.float32)


class Speech:
    """One loaded Whisper model + the language every call uses. lang None/'auto' = detect once on the first call."""

    def __init__(self, lang: str | None = None, log: Log = _quiet):
        self.lang = None if lang in (None, "", "auto") else lang
        self.log = log
        self._model = None
        self.device = None

    def model(self):
        if self._model is not None:
            return self._model
        from faster_whisper import WhisperModel
        name = model_name()
        want = os.environ.get("EDITMETRY_WHISPER_DEVICE", "auto")
        if want in ("auto", "cuda"):
            try:
                extra = os.environ.get("EDITMETRY_CUDA_DLL")
                if extra and os.path.isdir(extra):
                    os.add_dll_directory(extra)
                    os.environ["PATH"] = extra + os.pathsep + os.environ.get("PATH", "")
                else:
                    from editmetry.measure.speech import _add_cuda_dll_directories
                    _add_cuda_dll_directories()
                m = WhisperModel(name, device="cuda", compute_type="float16", local_files_only=True)
                # CTranslate2 loads cuBLAS only at the first encode: try one second of silence before trusting the GPU
                list(m.transcribe(np.zeros(16000, np.float32), language="en", beam_size=1, vad_filter=False,
                                  without_timestamps=True)[0])
                self._model = m
                self.device = "cuda"
            except Exception as e:  # noqa: BLE001 - any CUDA load failure falls back to CPU
                if want == "cuda":
                    raise
                self.log("whisper: no GPU (%s), using CPU" % str(e)[:80])
        if self._model is None:
            self._model = WhisperModel(name, device="cpu", compute_type="int8", local_files_only=True)
            self.device = "cpu"
        self.log("whisper: %s (%s)" % (self.device, name))
        return self._model

    def detect(self, x: np.ndarray) -> str:
        """fix the language from the first 30 s of the recording when none was given"""
        if self.lang is None:
            _, info = self.model().transcribe(to16k(x[:SR * 30]), language=None, beam_size=1, vad_filter=False,
                                              condition_on_previous_text=False, without_timestamps=True)
            self.lang = str(info.language or "en")
            self.log("language detected: %s" % self.lang)
        return self.lang

    def words(self, x: np.ndarray) -> list[dict]:
        """word timestamps; condition_on_previous_text=False so a retake is not swallowed"""
        self.detect(x)
        segs, _ = self.model().transcribe(to16k(x), language=self.lang, word_timestamps=True, vad_filter=False,
                                          condition_on_previous_text=False, beam_size=5)
        W = []
        for s in segs:
            for w in (s.words or []):
                t = w.word.strip()
                if t:
                    W.append(dict(w=t, a=round(w.start, 3), b=round(w.end, 3), p=round(w.probability, 2)))
        return W

    def text(self, x: np.ndarray, a: float, b: float, with_words: bool = False):
        """transcribe x[a:b] (seconds, padded) alone; text, or (text, words in absolute time) with_words"""
        a0 = max(0.0, a - PAD)
        b0 = min(len(x) / SR, b + PAD)
        seg = x[int(a0 * SR):int(b0 * SR)]
        if len(seg) < SR // 20:
            return ("", []) if with_words else ""
        self.detect(x)
        segs, _ = self.model().transcribe(to16k(seg), language=self.lang, beam_size=5, vad_filter=False,
                                          condition_on_previous_text=False, word_timestamps=with_words,
                                          without_timestamps=not with_words)
        segs = list(segs)
        txt = " ".join(s.text.strip() for s in segs).strip()
        if not with_words:
            return txt
        W = [dict(w=w.word.strip(), a=round(a0 + w.start, 3), b=round(a0 + w.end, 3), p=round(w.probability, 2))
             for s in segs for w in (s.words or []) if w.word.strip()]
        return txt, W

    def quick_text(self, x: np.ndarray) -> str:
        self.detect(x)
        segs, _ = self.model().transcribe(to16k(x), language=self.lang, beam_size=1, vad_filter=False,
                                          condition_on_previous_text=False, without_timestamps=True)
        return " ".join(s.text for s in segs)


def tokens(s: str | None, lang: str | None) -> list[str]:
    return [R.norm(w, lang) for w in re.split(r"\s+", s or "") if R.norm(w, lang)]


# ---------------------------------------------------------------- islands + chunks
def island_bounds(Z: K.Envelope, dur: float) -> list[tuple[float, float]]:
    S = [(a, b) for a, b in Z.runs if b - a >= ISLAND_SILENCE]
    out = []
    p = 0.0
    for a, b in S:
        if a - p >= ISLAND_MIN:
            out.append((round(p, 3), round(a, 3)))
        p = b
    if dur - p >= ISLAND_MIN:
        out.append((round(p, 3), round(dur, 3)))
    return out


def chunk_points(Z: K.Envelope, dur: float, min_silence: float = 0.25) -> list[float]:
    """greedy chunk borders: last silence midpoint in (s+4, s+12], else first in (s+12, s+22]; else the longest short
    silence (>= 50 ms) in (s+6, s+14]; else a hard cut at s+12"""
    mids = [(a + b) / 2 for a, b in Z.runs if b - a >= min_silence]
    short = [((a + b) / 2, b - a) for a, b in Z.runs if b - a >= 0.05]
    s = 0.0
    out = [0.0]
    while dur - s > 12:
        c = [m for m in mids if s + 4 < m <= s + 12]
        if c:
            s = c[-1]
        else:
            c = [m for m in mids if s + 12 < m <= s + 22]
            if c:
                s = c[0]
            else:
                k = [(L, m) for m, L in short if s + 6 < m <= s + 14]
                s = max(k)[1] if k else s + 12
        out.append(round(s, 3))
    out.append(round(dur, 3))
    return out


def chunked_words(sp: Speech, x: np.ndarray, log: Log = _quiet) -> tuple[list[dict], list[tuple[float, float, list[dict]]]]:
    """word list from chunk-by-chunk transcription. returns W, [(a, b, words of that chunk)]"""
    dur = len(x) / SR
    Z0 = K.Envelope(x, [])
    Z0 = K.Envelope(x, [dict(a=a, b=b) for a, b in island_bounds(Z0, dur)])
    pts = chunk_points(Z0, dur)
    W: list[dict] = []
    chunks = []
    for q in range(len(pts) - 1):
        a, b = pts[q], pts[q + 1]
        Wq = [dict(w, a=round(w["a"] + a, 3), b=round(w["b"] + a, 3)) for w in sp.words(x[int(a * SR):int(b * SR)])]
        W += Wq
        chunks.append((a, b, Wq))
        if q % 10 == 0:
            log("  chunk %d/%d" % (q + 1, len(pts) - 1))
    return W, chunks


def islands(sp: Speech, x: np.ndarray, Z: K.Envelope, log: Log = _quiet) -> list[dict]:
    A = []
    for q, (a, b) in enumerate(island_bounds(Z, len(x) / SR)):
        A.append(dict(a=a, b=b, text=SHORT_TEXT if b - a < ISLAND_SHORT else sp.text(x, a, b)))
        if q % 25 == 0:
            log("  island %d" % q)
    return A


def last_speech_end(A: list[dict], W: list[dict]) -> float | None:
    """end of the last island that holds real speech (a transcribed word inside it, not a click or rustle)"""
    for o in reversed(A):
        if o["text"] == SHORT_TEXT:
            continue
        if any(o["a"] - 0.1 <= (w["a"] + w["b"]) / 2 <= o["b"] + 0.1 for w in W):
            return o["b"]
    return A[-1]["b"] if A else None


# ---------------------------------------------------------------- restart scans
def _first(s: str, n: int, lang) -> str:
    k = tokens(s, lang)
    return k[0][:n] if k else ""


def _last(s: str, n: int, lang) -> str:
    k = tokens(s, lang)
    return k[-1][:n] if k else ""


def scan_a(sp: Speech, x: np.ndarray, Z: K.Envelope, A: list[dict]) -> list[dict]:
    """pause >= 150 ms inside an island (>= 0.3 s from its edges): transcribe both halves; suspicious when both start with
    the same word, left's last and right's first word share a 4-letter prefix, or the halves hold more words than the whole"""
    lang = sp.lang
    out = []
    for m, o in enumerate(A):
        if o["text"] == SHORT_TEXT:
            continue
        for ra, rb in Z.runs:
            if rb - ra < A_SILENCE or ra < o["a"] + A_EDGE or rb > o["b"] - A_EDGE:
                continue
            left = sp.text(x, o["a"], ra)
            right = sp.text(x, rb, o["b"])
            why = []
            if _first(left, 5, lang) and _first(left, 5, lang) == _first(right, 5, lang):
                why.append("both halves start with the same word")
            ls, rs = _last(left, 4, lang), _first(right, 4, lang)
            if len(ls) == 4 and ls == rs:
                why.append("the left half's last word starts again on the right")
            if len(tokens(left, lang)) + len(tokens(right, lang)) > len(tokens(o["text"], lang)) + 1:
                why.append("the halves hold more words than the whole")
            if why:
                out.append(dict(t=round((ra + rb) / 2, 2), island=m, scan="A", left=left, right=right, reason="; ".join(why)))
    return out


def is_long(w: dict, lang: str | None = "tr") -> bool:
    return w["b"] - w["a"] > max(0.5, 0.115 * max(1, len(R.norm(w["w"], lang))))


def island_words(sp: Speech, x: np.ndarray, A: list[dict]) -> dict[str, list[dict]]:
    """each island (>= ISLAND_SHORT) transcribed alone with word times: {island number as text: words}"""
    return {str(pid): sp.text(x, o["a"], o["b"], with_words=True)[1] for pid, o in enumerate(A) if o["b"] - o["a"] >= ISLAND_SHORT}


def scan_b(sp: Speech, x: np.ndarray, Z: K.Envelope, A: list[dict], iw: dict | None = None) -> list[dict]:
    """per island: a word longer than max(0.5 s, 0.115 s x letters) with a dip (silent run >= 30 ms) inside it hides a
    restart. Every such dip is listed with both halves. Do NOT filter by "does the right half restart the left"
    (tried: Whisper mishears the broken word and 4 of 18 real restarts were lost)."""
    iw = iw if iw is not None else island_words(sp, x, A)
    out = []
    for pid, o in enumerate(A):
        a, b = o["a"], o["b"]
        if b - a < ISLAND_SHORT:
            continue
        out += _dips(sp, x, Z, a, b, pid, iw.get(str(pid), []))
    return out


def scan_c(A: list[dict], iw: dict, lang: str | None) -> list[dict]:
    """per island: the retake finder (repeats.find/merge, same thresholds) on the island's OWN transcription. Transcribed
    alone, an island often shows a no-pause double take ("Beni takip al. Beni takip al.") that the chunked pass merged
    into one stretched word. Candidates down to 'unsure' are listed; deliberate one-word doubles are not."""
    out = []
    for pid in range(len(A)):
        Wp = iw.get(str(pid), [])
        cands, _kept = R.find(Wp, None, lang)
        for m in R.merge(cands):
            left = " ".join(w["w"] for w in Wp[m["i"]:m["j"]])
            right = " ".join(w["w"] for w in Wp[m["j"]:m["j"] + 6])
            out.append(dict(t=round(Wp[m["j"]]["a"], 2), island=pid, scan="C", left=left, right=right,
                            reason="the island transcribed alone says it twice (%s, confidence %.2f): the earlier take starts at %.2f s"
                            % (m["kind"], m["confidence"], Wp[m["i"]]["a"])))
    return out


def _dips(sp: Speech, x: np.ndarray, Z: K.Envelope, a: float, b: float, pid, Wp: list[dict]) -> list[dict]:
    out = []
    for w in Wp:
        if not is_long(w, sp.lang):
            continue
        for ra, rb in Z.runs:
            d = (ra + rb) / 2
            if not (w["a"] - B_PAD <= d <= w["b"] + B_PAD) or d < a + 0.08 or d > b - 0.08:
                continue
            left = sp.text(x, a, ra)
            right = sp.text(x, rb, b)
            out.append(dict(t=round(d, 2), island=pid, scan="B", left=left, right=right, word=w["w"], length=round(w["b"] - w["a"], 2),
                            reason='"%s" lasts %.2f s with a %d ms dip inside' % (w["w"], w["b"] - w["a"], round((rb - ra) * 1000))))
    return out


def scan_b_known(sp: Speech, x: np.ndarray, Z: K.Envelope, pieces: list[tuple[float, float, int]], known: dict) -> list[dict]:
    """scan B on pieces whose words are already known (chunks of a preview). pieces = [(a, b, id)], known = {id: words}"""
    out = []
    for a, b, pid in pieces:
        if b - a < ISLAND_SHORT:
            continue
        out += _dips(sp, x, Z, a, b, pid, known.get(pid, []))
    return out


def merge_suspects(L: list[dict], near: float = 0.3) -> list[dict]:
    """one entry per place: candidates closer than `near` s are merged"""
    out: list[dict] = []
    for c in sorted(L, key=lambda c: c["t"]):
        if out and c["t"] - out[-1]["t"] <= near:
            o = out[-1]
            o["scan"] = "".join(sorted(set(o["scan"] + c["scan"])))
            if c["reason"] not in o["reason"]:
                o["reason"] += "; " + c["reason"]
        else:
            out.append(dict(c))
    return out
