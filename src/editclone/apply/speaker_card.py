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

    def _geometry(self, width: int, height: int) -> dict:
        """Card box, its soft rounded alpha and the region where the person may leave the card (cached per size)."""
        cached = getattr(self, "_geo", None)
        if cached and cached["size"] == (width, height):
            return cached
        x = int(round(self.card[0] * width))
        y = int(round(self.card[1] * height))
        card_w = min(width - x, int(round(self.card[2] * width)))
        card_h = min(height - y, int(round(self.card[3] * height)))
        radius = max(4, int(round(0.045 * card_w)))
        card_alpha = np.zeros((height, width), dtype=np.float32)
        card_alpha[y:y + card_h, x:x + card_w] = _rounded_mask(card_w, card_h, radius)
        # Allowed spill: everything outside the card from `spill_top` down to the bottom of the top corners, so the
        # rounded corners do not notch the shoulders. Inside the card nothing is painted twice (alpha there is 0).
        spill_top = max(0, y - int(round(0.34 * height)))
        feather = max(2, int(round(0.012 * height)))
        allowed = np.zeros((height, width), dtype=np.float32)
        rows = np.arange(height, dtype=np.float32)[:, None]
        ramp = np.clip((rows - spill_top) / feather, 0.0, 1.0)        # soft upper limit, never a hard cut line
        band = (rows < y + radius).astype(np.float32)
        allowed[:, max(0, x - radius):min(width, x + card_w + radius)] = 1.0
        allowed *= ramp * band * (1.0 - card_alpha)
        scaled_h = int(round(height * card_w / width))
        self._geo = {"size": (width, height), "x": x, "y": y, "card_w": card_w, "card_alpha": card_alpha[..., None],
                     "allowed": allowed, "image_y": y - int(round(self.lift * scaled_h))}
        return self._geo

    def frame(self, f: int, picture: np.ndarray) -> np.ndarray:
        height, width = picture.shape[:2]
        g = self._geometry(width, height)
        page = np.empty(picture.shape, dtype=np.float32)
        page[:] = self.background
        page[: max(2, int(0.012 * height))] = self.accent
        image_layer, _geometry = _place_scaled(picture, g["card_w"], width, height, g["x"], g["image_y"])
        page = page * (1.0 - g["card_alpha"]) + image_layer * g["card_alpha"]

        matte = self.ctx.matte_at(f)
        if matte is not None:
            matte_layer, _ = _place_scaled(np.asarray(matte, dtype=np.float32), g["card_w"], width, height,
                                           g["x"], g["image_y"])
            alpha = np.clip(matte_layer * g["allowed"], 0.0, 1.0)[..., None]
            page = page * (1.0 - alpha) + image_layer * alpha
        return np.clip(page + 0.5, 0, 255).astype(np.uint8)


def make_speaker_card(ctx: object, placement: dict) -> SpeakerCardRenderer:
    return SpeakerCardRenderer(ctx, placement)
