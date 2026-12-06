from pathlib import Path

from editclone.apply.hyperframes_recipe import make_overlay


DEFAULTS = {"rows": 6, "columns": 5, "row_label": "FORMATS", "column_label": "TOPICS", "angle_from": 0, "angle_to": 42, "accent": "#111111"}


def make(ctx, placement):
    return make_overlay(ctx, placement, Path(__file__).parent, DEFAULTS)
