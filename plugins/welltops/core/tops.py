"""Tops model: top definitions, picks, wells in a section, and the
correlation lines drawn between wells.

Vertical datums. Every well hangs in the section by an offset, so that
``section_y = md + offset`` (y grows downward):

* ``md``:      offset = 0                          (measured depth)
* ``subsea``:  offset = -kb                        (y = -(kb - md) = -elevation)
* ``flatten``: offset = -kb + datum_z              (y = -(elevation - surface z))

Wells are treated as vertical (TVD = MD) until deviation surveys are added.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import asdict, dataclass, field
from typing import Optional

DATUMS = ("subsea", "md", "flatten")

# A default palette for new tops (colour-blind friendly first, then more)
PALETTE = ["#d62728", "#1f77b4", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2",
           "#17becf", "#bcbd22", "#7f7f7f", "#000000", "#e6194b", "#3cb44b", "#4363d8",
           "#f58231", "#911eb4", "#46f0f0", "#f032e6", "#008080", "#9a6324"]


@dataclass
class TopDef:
    name: str
    color: str = "#d62728"
    order: int = 0              # stratigraphic order, shallow first
    kind: str = "top"           # top | base | unconformity | fault | other
    description: str = ""
    width: float = 2.0


@dataclass
class Pick:
    api10: str
    top: str
    md: float
    source: str = "pick"        # pick | reference (e.g. KGS) | import
    interpreter: str = ""
    picked_at: str = ""
    quality: int = 0            # 0 unset, 1 poor, 2 fair, 3 good
    comment: str = ""
    log_image: str = ""
    log_section: int = -1
    fid: Optional[int] = None   # GeoPackage feature id once stored

    def stamp(self, who: str = ""):
        self.picked_at = _dt.datetime.now().isoformat(timespec="seconds")
        if who:
            self.interpreter = who
        return self


@dataclass
class Well:
    api10: str
    api: str = ""
    name: str = ""
    x: float = 0.0              # in the tops CRS
    y: float = 0.0
    lon: Optional[float] = None
    lat: Optional[float] = None
    kb: Optional[float] = None  # elevation of the depth reference (ft above sea level)
    kb_ref: str = ""            # KB, DF, GL, TOPO ... as given by the source
    kb_source: str = ""         # e.g. "layer:WELLS_20250722.ELEVATION", "3DEP", "DEM:..."
    td: Optional[float] = None
    log_image: str = ""
    log_section: int = -1
    las_path: str = ""                # LAS file shown (empty: chosen automatically)
    status: str = ""                  # '' (not checked) | in progress | checked | skip
    status_by: str = ""
    status_at: str = ""
    datum_z: Optional[float] = None   # flatten surface value at the well (ft), when used
    extra: dict = field(default_factory=dict)

    def offset(self, datum: str) -> Optional[float]:
        if datum == "md":
            return 0.0
        if self.kb is None:
            return None
        if datum == "subsea":
            return -self.kb
        if datum == "flatten":
            return None if self.datum_z is None else -self.kb + self.datum_z
        raise ValueError(datum)

    def elevation(self, md: float) -> Optional[float]:
        return None if self.kb is None else self.kb - md


def to_dict(o) -> dict:
    return asdict(o)


# --------------------------------------------------------------------------- correlation

@dataclass
class Segment:
    """A piece of a correlation line in section coordinates (x, y)."""
    x0: float
    y0: float
    x1: float
    y1: float
    solid: bool


def correlation(columns: list[tuple[float, float, Optional[float]]], extend: bool = True) -> list[Segment]:
    """The correlation line of one top across the section.

    ``columns``: per well in section order, (x_left, x_right, y) where y is the
    pick in section coordinates or None when the well has no pick (or can't be
    hung, e.g. no KB in a subsea section).

    Picked wells get a solid tick across their column; the line between two
    picked neighbours is solid. Unpicked wells between picks get a dashed line
    interpolated linearly in x; past the first and last pick the line is
    carried flat and dashed (when ``extend``).
    """
    picked = [(i, c) for i, c in enumerate(columns) if c[2] is not None]
    if not picked:
        return []
    mids = [(c[0] + c[1]) / 2 for c in columns]
    xs = [mids[i] for i, _ in picked]
    ys = [c[2] for _, c in picked]

    def y_at(x):
        if x <= xs[0]:
            return ys[0]
        if x >= xs[-1]:
            return ys[-1]
        for k in range(len(xs) - 1):
            if xs[k] <= x <= xs[k + 1]:
                t = (x - xs[k]) / (xs[k + 1] - xs[k]) if xs[k + 1] != xs[k] else 0.0
                return ys[k] + t * (ys[k + 1] - ys[k])
        return ys[-1]

    first, last = picked[0][0], picked[-1][0]
    segs: list[Segment] = []
    n = len(columns)
    for i, (xl, xr, y) in enumerate(columns):
        inside = first <= i <= last
        if y is not None:
            segs.append(Segment(xl, y, xr, y, True))
        elif inside or extend:
            segs.append(Segment(xl, y_at(xl), xr, y_at(xr), False))
        if i + 1 < n:
            nxt = columns[i + 1]
            if not (extend or (first <= i and i + 1 <= last)):
                continue
            ya = y if y is not None else y_at(xr)
            yb = nxt[2] if nxt[2] is not None else y_at(nxt[0])
            segs.append(Segment(xr, ya, nxt[0], yb, y is not None and nxt[2] is not None))
    return segs
