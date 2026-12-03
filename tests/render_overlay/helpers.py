from __future__ import annotations

from typing import Any


GROUPS = (
    (0, 18, "bir fikir"),
    (22, 40, "şimdi başla"),
    (44, 62, "muvaffakiyetsizleştirici iki kelime"),
    (66, 84, "ışığı ÇÖZDÜĞÜMÜZ için"),
    (88, 106, "çok hızlı"),
    (110, 128, "ilk bölüm"),
    (180, 198, "ikinci bölüm"),
    (202, 220, "sorumluluklarımızdan anlaşılmazlaştırmak karşılaştırabileceklerimizden sürdürülebilirlik muvaffakiyetsizleştirici"),
    (224, 242, "aktif kelime"),
    (246, 264, "güvenli alan"),
    (268, 282, "tam zamanında"),
    (286, 300, "son kare"),
)


def timeline_12() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    captions = []
    all_words = []
    word_index = 0
    for start_f, end_f, text in GROUPS:
        source_words = text.split()
        span = end_f - start_f
        words = []
        for index, word_text in enumerate(source_words):
            word_start = start_f + span * index // len(source_words)
            word_end = start_f + span * (index + 1) // len(source_words)
            words.append(
                {
                    "w": word_index,
                    "text": word_text,
                    "out_start_f": word_start,
                    "out_end_f": word_end,
                }
            )
            all_words.append(
                {
                    "i": word_index,
                    "text": word_text,
                    "start_s": word_start / 30,
                    "end_s": word_end / 30,
                    "prob": 1.0,
                }
            )
            word_index += 1
        captions.append(
            {
                "out_start_f": start_f,
                "out_end_f": end_f,
                "style": {
                    "case": "upper",
                    "y_norm": 0.72,
                    "active_word": True,
                    "active_color": "#FFE14A",
                },
                "words": words,
            }
        )
    timeline = {
        "schema": "editmetry.timeline/v1",
        "raw": {
            "path": "fixture.mp4",
            "sha256": "0" * 64,
            "fps": 30.0,
            "width": 540,
            "height": 960,
            "frames": 300,
            "has_audio": True,
        },
        "output": {"width": 1080, "height": 1920, "fps": 30, "frames": 300},
        "crop": {"mode": "center", "x_norm": 0.5},
        "segments": [
            {
                "id": "s1",
                "raw_start_s": 0.0,
                "raw_end_s": 10.0,
                "out_start_f": 0,
                "out_end_f": 300,
            }
        ],
        "events": [],
        "captions": captions,
    }
    return timeline, all_words
