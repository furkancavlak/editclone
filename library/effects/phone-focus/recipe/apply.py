from pathlib import Path

from editclone.apply.hyperframes_recipe import make_overlay


DEFAULTS = {"title": "FOCUS", "target": [0.12, 0.58, 0.76, 0.16], "scale_to": 2.2, "accent": "#ef3340"}


def make(ctx, placement):
    return make_overlay(ctx, placement, Path(__file__).parent, DEFAULTS)
