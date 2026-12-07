from pathlib import Path

from editclone.apply.hyperframes_recipe import make_overlay


DEFAULTS = {"title": "A CLEAR PATH", "title_em": "", "steps": ["START", "BUILD", "PROVE", "SHIP"], "color": "#ff294d",
            "active": -1, "light_frames": 5, "box": [0.22, 0.10, 0.78, 0.45], "show_current": True, "locale": "en"}


def make(ctx, placement):
    return make_overlay(ctx, placement, Path(__file__).parent, DEFAULTS)
