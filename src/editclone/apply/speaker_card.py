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
    """Scale `source` to `width` (keeping its aspect) and paste it at (x, y) on an empty canvas.

    The scaled picture may be wider than the canvas or start left of / above it (a zoomed recording behind the card);
    whatever falls outside the canvas is clipped."""
    h, w = source.shape[:2]
    out_h = max(1, int(round(h * width / w)))
    scaled = cv2.resize(source, (width, out_h), interpolation=cv2.INTER_LANCZOS4 if source.ndim == 3 else cv2.INTER_LINEAR)
    canvas_shape = (canvas_h, canvas_w) if source.ndim == 2 else (canvas_h, canvas_w, source.shape[2])
    canvas = np.zeros(canvas_shape, dtype=source.dtype)
    top, bottom = max(0, y), min(canvas_h, y + out_h)
    left, right = max(0, x), min(canvas_w, x + width)
    if bottom > top and right > left:
        canvas[top:bottom, left:right] = scaled[top - y:bottom - y, left - x:right - x]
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
        self.radius_frac = float(p.get("radius_frac", 0.045))
        # Optional paper grid on the page around the card: {"step_frac": cell size / frame width,
        # "color": [r, g, b], "width_frac": line width / frame width}. Absent = flat page (unchanged behaviour).
        self.grid = p.get("grid")
        self.accent_bar = bool(p.get("accent_bar", True))
        # The recording behind the card: its width as a multiple of the card width (1 = exactly the card), centred on
        # the card. Above 1 the card becomes a window onto a larger picture, so the person's matte can leave the card
        # past its side edges (raised hands, elbows) as well as over its top edge.
        self.zoom = max(1.0, float(p.get("zoom", 1.0)))
        # Edges the person may cross. Below the card's bottom edge the person is never drawn.
        self.spill = set(p.get("spill", ["top", "left", "right"]))
        # The person's own size, as a fraction of the frame (the matted recording is drawn at person_scale x the frame
        # size, centred on the card, its top at card top - lift x its height). 1 (default) keeps the person glued to
        # the recording behind the card (the behaviour before this parameter). Below 1 the person is cut out with the
        # matte and drawn smaller than a close-up recording allows, and the card shows `room`: "inpaint" = the
        # recording's room with the person removed (low-resolution inpaint, blurred), "recording" = the recording.
        scale = float(p.get("person_scale", 1.0))
        if not 0.0 < scale <= 1.0:
            raise ValueError(f"speaker-over-card: person_scale must be in (0, 1], got {scale}")
        self.person_scale = scale
        self.room = str(p.get("room", "inpaint"))
        if self.room not in ("inpaint", "recording"):
            raise ValueError(f"speaker-over-card: room must be 'inpaint' or 'recording', got {self.room!r}")
        self._plate: np.ndarray | None = None   # low-res clean room plate of this block (float32 RGB)
        self._plate_f: int | None = None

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
        # A card that reaches the bottom edge runs off it: its bottom corners lie below the frame and are not seen.
        card_h = max(1, int(round(self.card[3] * height)))
        radius = max(4, int(round(self.radius_frac * card_w)))
        if y + card_h >= height:
            card_h = height - y + radius
        card_alpha = np.zeros((height, width), dtype=np.float32)
        visible_h = min(height - y, card_h)
        card_alpha[y:y + visible_h, x:x + card_w] = _rounded_mask(card_w, card_h, radius)[:visible_h]
        # Allowed spill: the person's matte is drawn outside the card wherever the chosen edges let it out, so a
        # cap/head can rise over the top edge and a raised hand can leave past a side edge onto the paper. Inside the
        # card nothing is painted twice (alpha there is 0). Rows above `spill_top` and below the card's bottom corners
        # stay paper; the upper limit is a soft ramp, never a hard cut line.
        spill_top = max(0, y - int(round(0.34 * height)))
        feather = max(2, int(round(0.012 * height)))
        rows = np.arange(height, dtype=np.float32)[:, None]
        ramp = np.clip((rows - spill_top) / feather, 0.0, 1.0)
        allowed = np.zeros((height, width), dtype=np.float32)
        if "top" in self.spill:      # over the top edge, including the notches of the two top corners
            allowed[:y + radius, max(0, x - radius):min(width, x + card_w + radius)] = 1.0
        side_rows = slice(0, max(0, y + card_h - radius))
        if "left" in self.spill:
            allowed[side_rows, :x + radius] = 1.0
        if "right" in self.spill:
            allowed[side_rows, max(0, x + card_w - radius):] = 1.0
        if "top" not in self.spill:  # sides only: nothing above the card's top edge
            allowed[:y] = 0.0
        allowed *= ramp * (1.0 - card_alpha)
        layer_w = max(card_w, int(round(self.zoom * card_w)))
        layer_x = x + (card_w - layer_w) // 2
        scaled_h = int(round(height * layer_w / width))
        geo = {"size": (width, height), "x": x, "y": y, "card_w": card_w, "card_alpha": card_alpha[..., None],
               "allowed": allowed, "layer_w": layer_w, "layer_x": layer_x,
               "image_y": y - int(round(self.lift * scaled_h)),
               "page": self._page(width, height)}
        if self.person_scale < 1.0:
            # Room layer: its top on the card's top edge, wide enough that it also covers the card's visible height.
            room_w = max(layer_w, int(np.ceil(visible_h * width / height)))
            geo.update(room_w=room_w, room_x=x + (card_w - room_w) // 2, room_y=y)
            person_w = max(1, int(round(self.person_scale * width)))
            person_h = int(round(height * person_w / width))
            geo.update(person_w=person_w, person_x=x + (card_w - person_w) // 2,
                       person_y=y - int(round(self.lift * person_h)))
        self._geo = geo
        return self._geo

    def _room_plate(self, f: int, picture: np.ndarray, matte: np.ndarray | None) -> np.ndarray:
        """The recording's room without the person, at low resolution (about 1/6), blurred.

        Built once per block by inpainting the matte-masked person out of the first frame drawn; on the following
        frames only the pixels the person does not cover are blended in, so the room stays steady (no per-frame
        inpaint shimmer) and still follows slow light changes."""
        height, width = picture.shape[:2]
        small_w, small_h = max(8, width // 6), max(8, height // 6)
        small = cv2.resize(picture, (small_w, small_h), interpolation=cv2.INTER_AREA)
        if matte is None:
            hole = np.zeros((small_h, small_w), dtype=np.uint8)
        else:
            hole = (cv2.resize(np.asarray(matte, dtype=np.float32), (small_w, small_h),
                               interpolation=cv2.INTER_LINEAR) > 40 / 255).astype(np.uint8) * 255
            hole = cv2.dilate(hole, np.ones((7, 7), np.uint8))
        if self._plate is None or self._plate.shape[:2] != (small_h, small_w):
            filled = cv2.inpaint(np.ascontiguousarray(small), hole, 9, cv2.INPAINT_TELEA) if hole.any() else small
            self._plate = filled.astype(np.float32)
        elif f != self._plate_f:
            seen = (hole == 0)[..., None]
            self._plate = np.where(seen, 0.9 * self._plate + 0.1 * small.astype(np.float32), self._plate)
        self._plate_f = f
        return cv2.GaussianBlur(self._plate, (0, 0), 1.0)

    def _frame_person(self, f: int, picture: np.ndarray, g: dict, page: np.ndarray) -> np.ndarray:
        """person_scale < 1: the room on the card, the matted person drawn smaller over it (spill rules apply)."""
        height, width = picture.shape[:2]
        matte = self.ctx.matte_at(f)
        card = g["card_alpha"]
        if matte is None:
            # Plain-card fallback: the recording itself, at the person's size and place, only inside the card.
            layer, _ = _place_scaled(picture, g["person_w"], width, height, g["person_x"], g["person_y"])
            return page * (1.0 - card) + layer * card
        if self.room == "inpaint":
            room_src = self._room_plate(f, picture, matte)
        else:
            room_src = picture.astype(np.float32)
        room_layer, _ = _place_scaled(room_src, g["room_w"], width, height, g["room_x"], g["room_y"])
        page = page * (1.0 - card) + room_layer * card
        person, _ = _place_scaled(picture, g["person_w"], width, height, g["person_x"], g["person_y"])
        matte_layer, _ = _place_scaled(np.asarray(matte, dtype=np.float32), g["person_w"], width, height,
                                       g["person_x"], g["person_y"])
        alpha = np.clip(matte_layer * (card[..., 0] + g["allowed"]), 0.0, 1.0)[..., None]
        return page * (1.0 - alpha) + person * alpha

    def _page(self, width: int, height: int) -> np.ndarray:
        """The page behind the card: flat background, optional grid lines, optional accent bar (drawn once per size)."""
        page = np.empty((height, width, 3), dtype=np.float32)
        page[:] = self.background
        if isinstance(self.grid, dict):
            step = max(4, int(round(float(self.grid.get("step_frac", 0.037)) * width)))
            line = max(1, int(round(float(self.grid.get("width_frac", 0.0012)) * width)))
            color = np.asarray(self.grid.get("color", [214, 212, 206]), dtype=np.float32)
            x0 = (width // 2) % step     # grid centred on the frame
            for gx in range(x0, width, step):
                page[:, gx:gx + line] = color
            for gy in range(0, height, step):
                page[gy:gy + line, :] = color
        if self.accent_bar:
            page[: max(2, int(0.012 * height))] = self.accent
        return page

    def frame(self, f: int, picture: np.ndarray) -> np.ndarray:
        height, width = picture.shape[:2]
        g = self._geometry(width, height)
        page = g["page"].copy()
        if self.person_scale < 1.0:
            return np.clip(self._frame_person(f, picture, g, page) + 0.5, 0, 255).astype(np.uint8)
        image_layer, _geometry = _place_scaled(picture, g["layer_w"], width, height, g["layer_x"], g["image_y"])
        page = page * (1.0 - g["card_alpha"]) + image_layer * g["card_alpha"]

        matte = self.ctx.matte_at(f)
        if matte is not None:
            matte_layer, _ = _place_scaled(np.asarray(matte, dtype=np.float32), g["layer_w"], width, height,
                                           g["layer_x"], g["image_y"])
            alpha = np.clip(matte_layer * g["allowed"], 0.0, 1.0)[..., None]
            page = page * (1.0 - alpha) + image_layer * alpha
        return np.clip(page + 0.5, 0, 255).astype(np.uint8)


def make_speaker_card(ctx: object, placement: dict) -> SpeakerCardRenderer:
    return SpeakerCardRenderer(ctx, placement)
