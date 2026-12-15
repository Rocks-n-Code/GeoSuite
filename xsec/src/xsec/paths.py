"""Section paths: straight lines, user lines from GIS files, extension and stationing.

Only numpy is required; shapely and geopandas are used when present (read_lines)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .geom import Polyline, coords_of


def straight_line(p0, p1):
    """A two-point section line from (x0, y0) to (x1, y1) (a shapely LineString
    when shapely is installed, else a Polyline)."""
    return _line([tuple(p0)[:2], tuple(p1)[:2]])


def _line(coords):
    try:
        from shapely import LineString
        return LineString(coords)
    except ImportError:
        return Polyline(coords)


def as_2d(line):
    """Drop Z (section paths are drawn in map view; Z comes from the data)."""
    return _line([tuple(c)[:2] for c in coords_of(line)])


def extend_line(line, d: float):
    """Extend both ends by `d` along the direction of the first and last segments."""
    c = coords_of(line)
    if d == 0:
        return _line(c)
    u0 = c[0] - c[1]
    u1 = c[-1] - c[-2]
    n0, n1 = np.hypot(*u0), np.hypot(*u1)
    if n0 == 0 or n1 == 0:
        raise ValueError("the end segments of the line have zero length")
    c[0] = c[0] + u0 / n0 * d
    c[-1] = c[-1] + u1 / n1 * d
    return _line(c)


@dataclass
class Stations:
    """Points along a path at a fixed spacing, with unit normals for swath sampling."""
    dist: np.ndarray      # distance along the path (map units)
    x: np.ndarray
    y: np.ndarray
    nx: np.ndarray        # unit normal (left of travel direction)
    ny: np.ndarray
    vertex_dist: np.ndarray  # distance of interior path vertices (bends)

    def __len__(self):
        return len(self.dist)


def stations(line, step: float) -> Stations:
    """Stations every `step` along the line, always including the end point.

    Normals are taken from the local segment direction; at a bend the two
    segment directions are averaged so swath samples don't fold over.
    """
    path = line if isinstance(line, Polyline) else Polyline(line)
    L = path.length
    if step <= 0:
        raise ValueError("step must be > 0")
    d = np.arange(0.0, L, step)
    if len(d) == 0 or L - d[-1] > 1e-9:
        d = np.append(d, L)
    x, y = path.interpolate(d)
    nx, ny = path.normals(d)
    return Stations(dist=d, x=x, y=y, nx=nx, ny=ny, vertex_dist=path.vertex_dist)


def read_lines(path, layer=None, name_field=None, to_crs=None):
    """Read section lines from any OGR source. Returns a list of (name, LineString, crs).

    MultiLineStrings are merged when they are connected; otherwise each part is
    returned as its own section (name_1, name_2, ...).
    """
    import geopandas as gpd
    from shapely import line_merge

    g = gpd.read_file(path, layer=layer)
    if to_crs is not None and g.crs is not None:
        g = g.to_crs(to_crs)
    out = []
    labels = _default_labels(len(g))
    for i, (_, row) in enumerate(g.iterrows()):
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        name = str(row[name_field]) if name_field else labels[i]
        if geom.geom_type == "MultiLineString":
            merged = line_merge(geom)
            parts = [merged] if merged.geom_type == "LineString" else list(merged.geoms)
        else:
            parts = [geom]
        for k, p in enumerate(parts):
            out.append((name if len(parts) == 1 else f"{name}_{k + 1}", as_2d(p), g.crs))
    return out


def _default_labels(n):
    """A, B, ... Z, AA, AB ... (sections are conventionally A-A', B-B', ...)."""
    out = []
    for i in range(n):
        s, k = "", i
        while True:
            s = chr(65 + k % 26) + s
            k = k // 26 - 1
            if k < 0:
                break
        out.append(s)
    return out
