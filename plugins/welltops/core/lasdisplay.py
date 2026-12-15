"""How LAS curves are drawn in the section: tracks of curves, each curve a
family (GR, RESD...) or a mnemonic, with a scale, colour and line width.

The default is one track with GR 0-150 API. The user's template is kept as
JSON in the QGIS settings.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass


@dataclass
class CurveStyle:
    curve: str = "GR"           # family code (GR, RESD...) or a mnemonic
    lo: float = 0.0
    hi: float = 150.0
    log: bool = False
    color: str = "#1a9e1a"
    width: float = 1.2
    fill: bool = False          # shade toward the low end of the scale (e.g. GR sand/shale)
    track: int = 1


DEFAULT = [CurveStyle()]

# a few useful presets for the dialog
PRESETS = {
    "GR": CurveStyle("GR", 0, 150, False, "#1a9e1a", 1.2, False, 1),
    "SP": CurveStyle("SP", -100, 20, False, "#7f3fbf", 1.0, False, 1),
    "CAL": CurveStyle("CAL", 6, 16, False, "#555555", 0.8, False, 1),
    "RESD": CurveStyle("RESD", 0.2, 2000, True, "#d62728", 1.2, False, 2),
    "RESM": CurveStyle("RESM", 0.2, 2000, True, "#1f77b4", 1.0, False, 2),
    "RESS": CurveStyle("RESS", 0.2, 2000, True, "#2ca02c", 1.0, False, 2),
    "RHOB": CurveStyle("RHOB", 1.95, 2.95, False, "#d62728", 1.2, False, 3),
    "NPHI": CurveStyle("NPHI", 0.45, -0.15, False, "#1f77b4", 1.2, False, 3),
    "DPHI": CurveStyle("DPHI", 0.45, -0.15, False, "#d62728", 1.0, False, 3),
    "DT": CurveStyle("DT", 140, 40, False, "#9467bd", 1.2, False, 3),
    "PE": CurveStyle("PE", 0, 10, False, "#8c564b", 1.0, False, 3),
}


def to_json(styles) -> str:
    return json.dumps([asdict(s) for s in styles])


def from_json(text: str):
    try:
        out = [CurveStyle(**d) for d in json.loads(text)]
        return out or [CurveStyle()]
    except (ValueError, TypeError):
        return [CurveStyle()]


def tracks(styles) -> list:
    """[[CurveStyle]] by track number."""
    by = {}
    for s in styles:
        by.setdefault(int(s.track or 1), []).append(s)
    return [by[k] for k in sorted(by)]


def resolve(styles, families: dict, mnemonics) -> list:
    """[[(CurveStyle, mnemonic)]] for one LAS file: each style's curve found by
    family (via the aliases) or by mnemonic. Tracks with nothing are kept (empty)."""
    mset = {m.upper(): m for m in mnemonics}
    out = []
    for tr in tracks(styles):
        row = []
        for s in tr:
            m = families.get(s.curve.upper()) or mset.get(s.curve.upper())
            if m:
                row.append((s, m))
        out.append(row)
    return out
