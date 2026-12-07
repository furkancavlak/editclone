"""Render sibling MP4s through the production composer; defects affect only final pixels."""
import json
from pathlib import Path

import numpy as np

from editclone import proc
from editclone.apply.compose import apply


class Scene:
    stage = "source"
    start_f = 0
    end_f = 18

    def __init__(self, ctx, placement):
        self.variant = placement["params"]["variant"]

    def prepare(self):
        pass

    def object_layer(self, f, name):
        image = np.zeros((96, 160, 4), np.uint8)
        if name == "disc":
            x = 12 + min(4, max(0, f-4))*12
            if self.variant in ("fade", "abrupt-fade", "flash", "blink"):
                x = 60
            if f >= 4:
                image[34:58, x:x+30] = (220, 50, 30, 255)
                image[33, x:x+30] = (220, 50, 30, 80)
        else:
            x = 112 if self.variant == "separate" else 72
            image[40:68, x:x+32] = (40, 80, 230, 255)
        return image

    def frame(self, f, picture):
        scene = np.full_like(picture, 36)
        scene[2:12, f:f+8] = 180  # unrelated background motion
        front = self.object_layer(9 if self.variant == "pop" and f >= 4 else f, "disc")
        back = self.object_layer(f, "card")
        if self.variant == "fade":
            front[..., 3] = front[..., 3].astype(float) * np.clip((f-3)/5, 0, 1)
        if self.variant in ("blink", "flash") and 4 < f < 13:
            front[..., 3] = 0
        reverse = self.variant in ("reverse", "allowed", "priority") and 11 <= f < 14
        layers = (front, back) if reverse else (back, front)
        for layer in layers:
            alpha = layer[..., 3:4].astype(float)/255
            scene = (layer[..., :3]*alpha + scene*(1-alpha)).astype(np.uint8)
        return scene


def make_fixture(root: Path, variant: str) -> Path:
    library = root / "library"
    effect = library / "effects" / "test-scene"
    recipe = effect / "recipe"
    recipe.mkdir(parents=True)
    (recipe / "apply.py").write_text("from tests.fixtures.make_object_gate_fixture import Scene\n"
                                    "def make(ctx, placement):\n    return Scene(ctx, placement)\n", encoding="utf-8")
    (effect / "effect.json").write_text(json.dumps({"status":"accepted","generalization":{"verdict":"general"}}))
    raw = root / "raw.mp4"
    proc.ffmpeg(["-v", "error", "-f", "lavfi", "-i", "color=s=160x96:r=30:d=0.6", raw])
    base = dict(placement="scene", object="disc", roi=[0,.20,1,.60])
    plan = dict(schema="editmetry.apply-plan/v1", recording=dict(path=str(raw), words=None),
                output=dict(width=160, height=96, fps=30), keep=[dict(raw_start_s=0, raw_end_s=.6)],
                library=str(library), placements=[dict(id="scene", effect="test-scene", at_f=0, params=dict(variant=variant))],
                visual_checks=[dict(base, kind="pop_in", entry="slide", direction="right", travel=.3, start_f=4, end_f=9),
                               dict(base, kind="z_order", behind="card", start_f=10, end_f=17)])
    path = root / "plan.json"
    pop, order = plan["visual_checks"]
    if variant in ("fade", "abrupt-fade", "blink"):
        pop["entry"] = "fade"
    elif variant == "flash":
        pop["entry"] = "flash"
    if variant == "allowed":
        order["allow_overlap"] = [[11,14]]
    elif variant == "priority":
        order.update(start_f=11, end_f=12)
    if variant in ("blink", "flash"):
        order.update(start_f=14, end_f=17)
    path.write_text(json.dumps(plan), encoding="utf-8")
    truth = dict(pop_in=4 if variant in ("pop", "abrupt-fade", "blink") else None,
                 z_order=11 if variant in ("priority", "reverse") else None)
    (root/"truth.json").write_text(json.dumps(truth))
    return apply(path, root / "out")
