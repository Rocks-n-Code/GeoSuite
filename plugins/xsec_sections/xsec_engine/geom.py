"""Polyline geometry in numpy (no shapely needed): length, stationing, projection
of points onto a path (distance along it and signed offset from it), and
mapping section coordinates (distance, z) back to map coordinates."""
from __future__ import annotations

import numpy as np


def coords_of(line) -> np.ndarray:
    """(n, 2) float array of a path given as a Polyline, a shapely LineString,
    anything with `.coords`, or an (n, >=2) sequence. Z is dropped."""
    if isinstance(line, Polyline):
        return line.xy.copy()
    c = getattr(line, "coords", line)
    a = np.asarray([tuple(p)[:2] for p in c], dtype=float)
    if a.ndim != 2 or len(a) < 2:
        raise ValueError("a section path needs at least two points")
    return a


class Polyline:
    """A 2D path. Repeated vertices are removed.

    `coords` and `__geo_interface__` make it usable wherever a shapely
    LineString would be read (shapely.geometry.shape, geopandas)."""

    def __init__(self, line):
        c = coords_of(line)
        keep = np.r_[True, np.any(np.diff(c, axis=0) != 0, axis=1)]
        c = c[keep]
        if len(c) < 2:
            raise ValueError("the section path has zero length")
        self.xy = c
        seg = np.diff(c, axis=0)
        self.seglen = np.hypot(seg[:, 0], seg[:, 1])
        self.unit = seg / self.seglen[:, None]
        self.cum = np.r_[0.0, np.cumsum(self.seglen)]

    # shapely-like surface -------------------------------------------------
    @property
    def coords(self):
        return [tuple(p) for p in self.xy]

    @property
    def length(self) -> float:
        return float(self.cum[-1])

    @property
    def __geo_interface__(self):
        return {"type": "LineString", "coordinates": self.coords}

    @property
    def vertex_dist(self) -> np.ndarray:
        """Distance along the path of the interior vertices (bends)."""
        return self.cum[1:-1].copy()

    def segment_of(self, d) -> np.ndarray:
        """Index of the segment containing each distance."""
        return np.clip(np.searchsorted(self.cum, np.asarray(d, float), side="right") - 1,
                       0, len(self.seglen) - 1)

    def interpolate(self, d):
        """Map (x, y) of distances along the path (extrapolates past the ends
        along the end segments)."""
        d = np.asarray(d, float)
        i = self.segment_of(d)
        t = (d - self.cum[i])[..., None]
        p = self.xy[i] + self.unit[i] * t
        return p[..., 0], p[..., 1]

    def project(self, x, y):
        """Distance along the path of the closest point, the signed offset
        (positive to the left of travel) and the absolute distance to the path,
        for points (x, y). Points beyond the ends get d < 0 or d > length."""
        x = np.asarray(x, float).ravel()
        y = np.asarray(y, float).ravel()
        n = len(x)
        best = np.full(n, np.inf)
        dbest = np.zeros(n)
        obest = np.zeros(n)
        nseg = len(self.seglen)
        for i in range(nseg):
            px, py = x - self.xy[i, 0], y - self.xy[i, 1]
            ux, uy = self.unit[i]
            t = px * ux + py * uy                    # along the segment
            o = -px * uy + py * ux                   # left of travel is positive
            lo = -np.inf if i == 0 else 0.0          # the end segments extend past the ends
            hi = np.inf if i == nseg - 1 else self.seglen[i]
            tc = np.clip(t, lo, hi)
            dist = np.hypot(t - tc, o)
            better = dist < best
            best = np.where(better, dist, best)
            dbest = np.where(better, self.cum[i] + tc, dbest)
            obest = np.where(better, o, obest)
        return dbest, obest, best

    def normals(self, d) -> tuple[np.ndarray, np.ndarray]:
        """Unit normals (left of travel) at distances d; averaged at vertices so
        swath samples don't fold over at bends."""
        d = np.asarray(d, float)
        i = self.segment_of(d)
        t = self.unit[i].copy()
        if len(self.cum) > 2:
            L = max(self.length, 1.0)
            for j, v in enumerate(self.cum[1:-1], start=1):
                on = np.isclose(d, v, atol=1e-6 * L)
                t[on] = self.unit[j - 1] + self.unit[j]
        t /= np.linalg.norm(t, axis=1)[:, None]
        return -t[:, 1], t[:, 0]

    def to_map(self, d, z):
        """(x, y, z) map coordinates of section points (distance, elevation)."""
        x, y = self.interpolate(d)
        return np.column_stack([x, y, np.asarray(z, float)])


def ring_area(xy) -> float:
    """Signed shoelace area of a ring (n, 2)."""
    a = np.asarray(xy, float)
    x, y = a[:, 0], a[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def close_ring(xy) -> np.ndarray:
    a = np.asarray(xy, float)
    if len(a) and not np.allclose(a[0], a[-1]):
        a = np.vstack([a, a[:1]])
    return a


def clip_polyline_d(pts, d0, d1, closed=False):
    """Clip a section-space polyline (n, 2+) with column 0 = distance to
    d0 <= d <= d1. Returns a list of (pieces, closed flag)."""
    pts = np.asarray(pts, float)
    inside = (pts[:, 0] >= d0) & (pts[:, 0] <= d1)
    if inside.all():
        return [(pts, closed)]
    if closed:
        # rotate so we start outside, then treat as open
        k = int(np.argmin(inside))
        ring = pts[:-1] if np.allclose(pts[0], pts[-1]) else pts
        pts = np.vstack([ring[k:], ring[:k], ring[k:k + 1]])
        inside = (pts[:, 0] >= d0) & (pts[:, 0] <= d1)
    out, cur = [], []

    def cross(a, b):
        lim = d0 if (a[0] < d0) != (b[0] < d0) else d1
        t = (lim - a[0]) / (b[0] - a[0])
        return a + t * (b - a)

    for i in range(len(pts)):
        if inside[i]:
            if not cur and i > 0:
                cur.append(cross(pts[i - 1], pts[i]))
            cur.append(pts[i])
        elif cur:
            cur.append(cross(pts[i - 1], pts[i]))
            out.append((np.array(cur), False))
            cur = []
        elif i > 0 and ((pts[i - 1, 0] < d0 and pts[i, 0] > d1) or (pts[i - 1, 0] > d1 and pts[i, 0] < d0)):
            a, b = pts[i - 1], pts[i]
            p = [a + (lim - a[0]) / (b[0] - a[0]) * (b - a) for lim in ((d0, d1) if a[0] < b[0] else (d1, d0))]
            out.append((np.array(p), False))
    if len(cur) >= 2:
        out.append((np.array(cur), False))
    return [(p, c) for p, c in out if len(p) >= 2]


def points_in_ring(px, py, ring) -> np.ndarray:
    """Even-odd point-in-polygon test for many points against one ring (n, 2)."""
    px = np.asarray(px, float)
    py = np.asarray(py, float)
    r = np.asarray(ring, float)
    if len(r) and np.allclose(r[0], r[-1]):
        r = r[:-1]
    inside = np.zeros(px.shape, bool)
    if len(r) < 3:
        return inside
    x0, y0 = r[:, 0], r[:, 1]
    x1, y1 = np.roll(x0, -1), np.roll(y0, -1)
    lo = np.minimum(y0, y1)
    hi = np.maximum(y0, y1)
    if px.size == 0:
        return inside
    # only edges whose y-span overlaps the points matter
    for i in np.where((hi >= np.nanmin(py)) & (lo <= np.nanmax(py)))[0]:
        cond = (y0[i] > py) != (y1[i] > py)
        if not cond.any():
            continue
        with np.errstate(divide="ignore", invalid="ignore"):
            xc = x0[i] + (py - y0[i]) * (x1[i] - x0[i]) / (y1[i] - y0[i])
        inside ^= cond & (px < xc)
    return inside
