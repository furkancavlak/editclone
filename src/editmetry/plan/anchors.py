"""Resolve word-relative edit-plan anchors."""
from __future__ import annotations

import unicodedata


FPS = 30


def _normalise_text(text: str) -> str:
    # Python's default casefold turns capital dotted I into ``i`` + a combining
    # dot.  Map both Turkish capital forms first so Turkish words compare as a
    # speaker expects, then remove only trailing punctuation.
    folded = text.strip().translate(str.maketrans({"İ": "i", "I": "ı"})).casefold()
    while folded and unicodedata.category(folded[-1]).startswith("P"):
        folded = folded[:-1]
    return folded


def resolve(anchor: dict, words: list[dict]) -> float:
    """Return an anchor's raw-footage time in seconds.

    ``ValueError`` always includes enough of the anchor to identify it.
    """
    label = repr(anchor)
    try:
        index = anchor["w"]
        edge = anchor["edge"]
        text = anchor["text"]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"anchor {label}: missing w, edge or text") from exc
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(words):
        raise ValueError(f"anchor {label}: word index {index!r} is out of range")
    word = words[index]
    actual = word.get("text")
    if not isinstance(text, str) or not isinstance(actual, str) or _normalise_text(text) != _normalise_text(actual):
        raise ValueError(f"anchor {label}: text {text!r} does not match word {actual!r}")
    if edge not in {"start", "end"}:
        raise ValueError(f"anchor {label}: edge must be 'start' or 'end'")
    value = word.get(f"{edge}_s")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"anchor {label}: word has no numeric {edge}_s")
    offset = anchor.get("offset_f", 0)
    if isinstance(offset, bool) or not isinstance(offset, int):
        raise ValueError(f"anchor {label}: offset_f must be an integer")
    return float(value) + offset / FPS


def make(words: list[dict], w: int, edge: str, offset_f: int = 0) -> dict:
    """Build an anchor for word *w* using its exact stored text."""
    if isinstance(w, bool) or not isinstance(w, int) or not 0 <= w < len(words):
        raise ValueError(f"anchor word index {w!r} is out of range")
    if edge not in {"start", "end"}:
        raise ValueError(f"anchor edge {edge!r} must be 'start' or 'end'")
    if isinstance(offset_f, bool) or not isinstance(offset_f, int) or not -15 <= offset_f <= 15:
        raise ValueError("anchor offset_f must be an integer from -15 to 15")
    anchor = {"w": w, "edge": edge, "text": words[w]["text"]}
    if offset_f:
        anchor["offset_f"] = offset_f
    return anchor
