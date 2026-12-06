from pathlib import Path

from editclone.apply.hyperframes_recipe import make_overlay


DEFAULTS = {"title": "A CLEAR PATH", "steps": ["START", "BUILD", "PROVE", "SHIP"], "color": "#ff294d", "active": -1}


def make(ctx, placement):
    return make_overlay(ctx, placement, Path(__file__).parent, DEFAULTS)
