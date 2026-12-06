"""Layer-budget, cooldown and monotony checks for compiled event ranges."""
from __future__ import annotations

from collections import Counter, defaultdict


_MAIN = {"video.transform", "video.overlay", "text.graphic"}
_SUPPORT = {"audio.music", "audio.sfx"}
_ZOOMS = {"punch_in", "slow_push"}


def _range(event: dict) -> tuple[int, int]:
    start = int(event.get("out_start_f", 0))
    end = int(event.get("out_end_f", start + 1))
    return start, max(start + 1, end)


def check_layers(events_in_frames: list[dict]) -> list[str]:
    """Return stable errors for layer overflow and obvious mechanical patterns.

    Optional ``word_starts`` and ``cut_frames`` metadata may be attached to each
    event by callers that can prove the two content-density monotony guards.
    """
    errors: list[str] = []
    boundaries = sorted({frame for event in events_in_frames for frame in _range(event)})
    for frame in boundaries:
        active = [event for event in events_in_frames if _range(event)[0] <= frame < _range(event)[1]]
        main = [event for event in active if event.get("track") in _MAIN]
        support = [event for event in active if event.get("track") in _SUPPORT]
        if len(main) > 1:
            errors.append(f"layers[{frame}]: more than one main event is active")
        if len(support) > 1:
            errors.append(f"layers[{frame}]: more than one support event is active")

    zoom_starts = sorted(
        _range(event)[0]
        for event in events_in_frames
        if event.get("type") in _ZOOMS
    )
    if len(zoom_starts) >= 3:
        for index in range(len(zoom_starts) - 2):
            first = zoom_starts[index + 1] - zoom_starts[index]
            second = zoom_starts[index + 2] - zoom_starts[index + 1]
            if abs(first - second) <= 2:
                errors.append(
                    f"events: zooms at fixed intervals near frame {zoom_starts[index + 1]}"
                )
                break

    word_starts = sorted({frame for event in events_in_frames for frame in event.get("word_starts", [])})
    effect_starts = {_range(event)[0] for event in events_in_frames if event.get("track") in _MAIN}
    if len(word_starts) >= 3 and set(word_starts) <= effect_starts:
        errors.append("events: a main effect is placed on every word")

    cut_frames = sorted({frame for event in events_in_frames for frame in event.get("cut_frames", [])})
    if len(cut_frames) >= 2:
        sounds: dict[int, list[str]] = defaultdict(list)
        for event in events_in_frames:
            if event.get("track") == "audio.sfx":
                sounds[_range(event)[0]].append(str(event.get("type")))
        at_cuts = [sounds.get(frame, []) for frame in cut_frames]
        if all(items for items in at_cuts):
            common = set(at_cuts[0]).intersection(*map(set, at_cuts[1:]))
            if common:
                errors.append(f"events: the same sound {sorted(common)[0]!r} is on every cut")

    return sorted(set(errors))
