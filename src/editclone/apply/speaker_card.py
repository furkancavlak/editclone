"""Single-speaker card source renderer with an optional head-out matte."""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageDraw


def _rounded_mask(width: int, height: int, radius: int) -> np.ndarray:
    image = Image.new("L", (width, height), 0)
    ImageDraw.Draw(image).rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
    return np.asarray(image, dtype=np.float32) / 255.0


def _place_scaled(
    source: np.ndarray,
    width: int,
    canvas_w: int,
    canvas_h: int,
    x: int,
    y: int,
) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    h, w = source.shape[:2]
    out_h = max(1, int(round(h * width / w)))
    scaled = cv2.resize(source, (width, out_h), interpolation=cv2.INTER_LANCZOS4 if source.ndim == 3 else cv2.INTER_LINEAR)
    canvas_shape = (canvas_h, canvas_w) if source.ndim == 2 else (canvas_h, canvas_w, source.shape[2])
    canvas = np.zeros(canvas_shape, dtype=source.dtype)
    top, bottom = max(0, y), min(canvas_h, y + out_h)
    if bottom > top:
        canvas[top:bottom, x:x + width] = scaled[top - y:bottom - y]
    return canvas, (x, y, width, out_h)


@dataclass
class SpeakerCardRenderer:
    ctx: object
    placement: dict
    stage: str = "source"

    def __post_init__(self) -> None:
        self.start_f = int(self.placement["at_f"])
        self.end_f = int(self.placement.get("until_f") or self.ctx.frames)
        p = self.placement.get("params", {})
        self.card = p.get("card_norm", [0.065, 0.56, 0.87, 0.37])
        self.background = np.asarray(p.get("background", [246, 244, 239]), dtype=np.uint8)
        self.accent = np.asarray(p.get("accent", [225, 47, 76]), dtype=np.uint8)
        self.lift = float(p.get("lift", 0.42))

    def prepare(self) -> None:
        return None

    def frame(self, f: int, picture: np.ndarray) -> np.ndarray:
        height, width = picture.shape[:2]
        x = int(round(self.card[0] * width))
        y = int(round(self.card[1] * height))
        card_w = min(width - x, int(round(self.card[2] * width)))
        card_h = min(height - y, int(round(self.card[3] * height)))
        radius = max(4, int(round(0.045 * card_w)))
        page = np.empty_like(picture)
        page[:] = self.background
        page[: max(2, int(0.012 * height))] = self.accent

        scaled_h = int(round(height * card_w / width))
        image_y = y - int(round(self.lift * scaled_h))
        image_layer, _geometry = _place_scaled(picture, card_w, width, height, x, image_y)
        card_alpha = np.zeros((height, width), dtype=np.float32)
        card_alpha[y:y + card_h, x:x + card_w] = _rounded_mask(card_w, card_h, radius)
        page = np.clip(page * (1.0 - card_alpha[..., None]) + image_layer * card_alpha[..., None], 0, 255).astype(np.uint8)

        matte = self.ctx.matte_at(f)
        if matte is None:
            return page
        matte_layer, _ = _place_scaled(
            np.asarray(matte, dtype=np.float32), card_w, width, height, x, image_y
        )
        allowed = np.zeros((height, width), dtype=np.float32)
        spill_top = max(0, y - int(round(0.34 * height)))
        allowed[spill_top:y, max(0, x - radius):min(width, x + card_w + radius)] = 1.0
        alpha = np.clip(matte_layer * allowed, 0.0, 1.0)
        return np.clip(page * (1.0 - alpha[..., None]) + image_layer * alpha[..., None], 0, 255).astype(np.uint8)


def make_speaker_card(ctx: object, placement: dict) -> SpeakerCardRenderer:
    return SpeakerCardRenderer(ctx, placement)
