"""Is a well's log likely in zone for the tops being picked?

For each top the expected depth at a well is, in order:

1. the well's own pick,
2. its reference top (e.g. KGS),
3. the top's elevation interpolated from nearby wells (inverse distance from
   the 8 nearest within ``radius_km``, at least 3), turned into MD with the
   well's KB.

The log is in zone for a top when one of its logs (raster sections or LAS)
covers the expected MD, give or take ``margin`` ft (plus the spread of the
neighbours when interpolated).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

KM_PER_DEG_LAT = 110.57


def _xy_km(lon, lat, lat0):
    return (np.asarray(lon) * 111.32 * math.cos(math.radians(lat0)), np.asarray(lat) * KM_PER_DEG_LAT)


@dataclass
class TopModel:
    name: str
    xy: np.ndarray           # (n, 2) km
    elev: np.ndarray         # ft above sea level
    tree: object = None

    def estimate(self, x, y, k=8, radius_km=25.0):
        """(elevation, spread ft, n neighbours) or (None, None, 0)."""
        if self.tree is None or len(self.elev) < 3:
            return None, None, 0
        d, i = self.tree.query([x, y], k=min(k, len(self.elev)), distance_upper_bound=radius_km)
        d, i = np.atleast_1d(d), np.atleast_1d(i)
        ok = np.isfinite(d)
        if ok.sum() < 3:
            return None, None, int(ok.sum())
        d, i = d[ok], i[ok]
        w = 1.0 / np.maximum(d, 0.05) ** 2
        z = self.elev[i]
        est = float((w * z).sum() / w.sum())
        spread = float(math.sqrt((w * (z - est) ** 2).sum() / w.sum()))
        return est, spread, int(ok.sum())


@dataclass
class ZoneModel:
    lat0: float
    tops: dict = field(default_factory=dict)       # name -> TopModel

    @classmethod
    def build(cls, controls: dict, lat0: float):
        """controls: {top: [(lon, lat, elevation ft)]}"""
        from scipy.spatial import cKDTree
        m = cls(lat0=lat0)
        for name, pts in controls.items():
            if not pts:
                m.tops[name] = TopModel(name, np.zeros((0, 2)), np.zeros(0))
                continue
            a = np.asarray(pts, dtype=float)
            x, y = _xy_km(a[:, 0], a[:, 1], lat0)
            xy = np.column_stack([x, y])
            m.tops[name] = TopModel(name, xy, a[:, 2], cKDTree(xy))
        return m

    def expected(self, top, lon, lat, kb, own_md=None, ref_md=None):
        """(md, how, spread): how = pick | reference | estimate | ''."""
        if own_md is not None:
            return own_md, "pick", 0.0
        if ref_md is not None:
            return ref_md, "reference", 0.0
        tm = self.tops.get(top)
        if tm is None or kb is None or lon is None:
            return None, "", None
        x, y = _xy_km(lon, lat, self.lat0)
        z, spread, n = tm.estimate(float(x), float(y))
        if z is None:
            return None, "", None
        return kb - z, "estimate", spread


def judge(expect: dict, intervals, margin=100.0):
    """expect: {top: (md or None, how, spread)}; intervals: [(top md, bottom md)].
    Returns (zone, note): zone in | partial | out | unknown."""
    known = {t: e for t, e in expect.items() if e[0] is not None}
    if not known or not intervals:
        return ("unknown" if intervals else "out"), ("no log" if not intervals else "no expected depth")
    hit, miss = [], []
    for t, (md, how, spread) in known.items():
        m = margin + (2 * spread if spread else 0.0)
        ok = any(a - m <= md <= b + m for a, b in intervals)
        (hit if ok else miss).append((t, md, how))
    lo = min(a for a, _ in intervals)
    hi = max(b for _, b in intervals)
    if not miss:
        return "in", ""
    txt = "; ".join(f"{t} ~{md:,.0f}" + (" (est.)" if how == "estimate" else "") for t, md, how in miss)
    note = f"{txt} vs log {lo:,.0f}-{hi:,.0f} ft"
    return ("partial" if hit else "out"), note
