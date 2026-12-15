"""Point clouds on a section: sonar shots, salt-diapir shells, top of caprock...

A 3D point cloud is not a single-valued surface (a diapir overhangs, a cavern
is a closed shell), so it is cut with a *slab*: every point within
`halfwidth` of the section path, between its ends, is projected onto the
section plane as (distance along the path, z). The slice keeps the points and
can add:

- `body` mode: closed outline polygons of the projected points (an alpha shape:
  Delaunay triangles with no edge longer than `max_edge`, merged). Separate
  bodies (two caverns on one line) come out as separate polygons.
- `surface` mode: a trace line, the binned median (or max/min) z along the
  section. A surface trace can join the horizon stack (`Section.add_series`)
  so it is filled, gap-projected and order-clipped like a raster horizon.

Distances in outlines and traces are measured at true scale: `k` converts map
distance into elevation units (e.g. 3.28084 for UTM metres with z in feet).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .geom import Polyline, ring_area

MODES = ("body", "surface", "points")


@dataclass
class CloudSlice:
    """Points of one cloud within the slab, in section coordinates."""
    name: str
    mode: str
    d: np.ndarray            # distance along the path (map units)
    z: np.ndarray            # elevation (z units)
    offset: np.ndarray       # signed distance from the path (map units, + left)
    x: np.ndarray
    y: np.ndarray
    halfwidth: float
    source: str = ""
    outlines: list = field(default_factory=list)   # closed rings (n, 2) of (d, z)
    holes: list = field(default_factory=list)
    trace_d: np.ndarray | None = None
    trace_z: np.ndarray | None = None
    attrs: dict = field(default_factory=dict)      # per-point extra columns

    def __len__(self):
        return len(self.d)


def select_slab(path, x, y, halfwidth, d_tol=0.0):
    """Index of points within `halfwidth` of the path and between its ends,
    with their distance along it and signed offset."""
    path = path if isinstance(path, Polyline) else Polyline(path)
    x = np.asarray(x, float).ravel()
    y = np.asarray(y, float).ravel()
    # quick bounding-box cut before the per-segment projection
    lo = path.xy.min(axis=0) - halfwidth
    hi = path.xy.max(axis=0) + halfwidth
    idx = np.where((x >= lo[0]) & (x <= hi[0]) & (y >= lo[1]) & (y <= hi[1]))[0]
    if not len(idx):
        return idx, np.empty(0), np.empty(0)
    d, off, dist = path.project(x[idx], y[idx])
    keep = (dist <= halfwidth) & (d >= -d_tol) & (d <= path.length + d_tol)
    return idx[keep], d[keep], off[keep]


def slice_cloud(path, x, y, z, halfwidth, *, name="cloud", mode="body", k=1.0,
                max_edge=None, edge_factor=4.0, cluster_gap=None, close_base=False,
                base_z=None, min_points=4,
                trace_step=None, trace_stat="median", max_gap=None, source="",
                attrs=None):
    """Cut a point cloud with a slab of +-`halfwidth` (map units) around `path`.

    mode        'body' (points + outline polygons), 'surface' (points + trace
                line) or 'points' (points only).
    k           map distance -> z units factor (true-scale outlines).
    max_edge    longest triangle edge kept in the outline, in z units (None =
                automatic per body: see _cluster_thresholds).
    cluster_gap points farther apart than this (map units) belong to separate
                bodies (None = 10 x the local point spacing).
    close_base  close each body along its lowest points (shells open at the
                base, e.g. top of salt around a diapir), and with walls where
                it runs off the section ends.
    base_z      the elevation to close the base at (default: the lowest point).
    trace_step  bin width for a surface trace (map units; default: halfwidth).
    trace_stat  'median', 'mean', 'max' (upper envelope) or 'min'.
    max_gap     trace gaps wider than this (map units) stay empty
                (default: 3 x trace_step).
    attrs       {name: per-point array} carried along for the selected points.
    """
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    path = path if isinstance(path, Polyline) else Polyline(path)
    x = np.asarray(x, float).ravel()
    y = np.asarray(y, float).ravel()
    z = np.asarray(z, float).ravel()
    fin = np.isfinite(x) & np.isfinite(y) & np.isfinite(z)
    base = np.where(fin)[0]
    idx, d, off = select_slab(path, x[fin], y[fin], halfwidth)
    idx = base[idx]
    s = CloudSlice(name=name, mode=mode, d=d, z=z[idx], offset=off, x=x[idx], y=y[idx],
                   halfwidth=float(halfwidth), source=source,
                   attrs={a: np.asarray(v)[idx] for a, v in (attrs or {}).items()})
    if mode == "body" and len(s) >= min_points:
        s.outlines, s.holes = outline_rings(s.d, s.z, k=k, max_edge=max_edge,
                                            edge_factor=edge_factor,
                                            cluster_gap=None if cluster_gap is None else cluster_gap * k,
                                            close_base=close_base, base_z=base_z,
                                            d_range=(0.0, path.length))
    elif mode == "surface" and len(s):
        step = trace_step or max(halfwidth, path.length / 500.0)
        s.trace_d, s.trace_z = trace(s.d, s.z, step, path.length, stat=trace_stat,
                                     max_gap=max_gap if max_gap is not None else 3 * step)
    return s


# ------------------------------------------------------------------ outlines

def outline_rings(d, z, k=1.0, max_edge=None, edge_factor=4.0, cluster_gap=None,
                  close_base=False, base_z=None, d_range=None):
    """Alpha-shape outline of section points. Returns (outer rings, holes), each
    a list of closed (n, 2) arrays of (d, z), outer rings counter-clockwise.

    Delaunay edges no longer than a threshold are "walls". Triangles reachable
    from outside the convex hull without crossing a wall are outside; the rest
    is the body. So a slab through a hollow shell (sonar shots, a closed salt
    surface), which projects to a curve of points, gives the solid body
    section, and a solid cloud gives its envelope. The threshold is `max_edge`
    (z units) or automatic per body (_cluster_thresholds).

    close_base  close each body along its lowest elevation first. Use it for
                shells that are open at the bottom, like a top-of-salt surface
                around a diapir: the outline is then the salt down to the base
                of the data, or to `base_z` when given (e.g. the bottom of the
                section). Where the shell runs off an end of the section
                (`d_range` = (0, length), map units) it is closed by a wall
                there."""
    P = np.column_stack([np.asarray(d, float) * k, np.asarray(z, float)])
    P = np.unique(P, axis=0)
    if len(P) < 4:
        return [], []
    try:
        import scipy.spatial  # noqa: F401
    except ImportError:
        return _outline_shapely(P, k, max_edge)
    dt = _delaunay(P)
    if dt is None:
        return [], []
    tri, nb = dt
    e = _edges(P, tri)
    thr, lab, sp = _cluster_thresholds(P, tri, e, cluster_gap, edge_factor)
    if close_base:
        floor = _base_points(P, lab, sp, base_z,
                             None if d_range is None else (d_range[0] * k, d_range[1] * k))
        if len(floor):
            P = np.unique(np.vstack([P, floor]), axis=0)
            tri, nb = _delaunay(P)
            e = _edges(P, tri)
            thr, lab, sp = _cluster_thresholds(P, tri, e, cluster_gap, edge_factor)
    wall = _walls(tri, e, lab, thr, max_edge)
    keep = ~_outside(nb, wall)
    tri = tri[keep]
    if not len(tri):
        return [], []
    # make every triangle counter-clockwise
    a, b, c = P[tri[:, 0]], P[tri[:, 1]], P[tri[:, 2]]
    cross = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    tri = np.where((cross < 0)[:, None], tri[:, [0, 2, 1]], tri)
    rings = boundary_rings(tri)
    outer, holes = [], []
    for r in rings:
        xy = P[r]
        xy = np.vstack([xy, xy[:1]])
        out = xy.copy()
        out[:, 0] /= k
        a = ring_area(xy)
        if abs(a) < (3 * sp) ** 2:        # slivers along an open shell
            continue
        if a > 0:
            outer.append(out)
        else:
            holes.append(out)
    return outer, holes


def _delaunay(P):
    from scipy.spatial import Delaunay
    try:
        dl = Delaunay(P)
    except Exception:            # all points collinear (e.g. a single shot ring)
        return None
    return dl.simplices, dl.neighbors


def _edges(P, tri):
    a, b, c = P[tri[:, 0]], P[tri[:, 1]], P[tri[:, 2]]
    return np.column_stack([np.hypot(*(b - a).T), np.hypot(*(c - b).T), np.hypot(*(a - c).T)])


def _base_points(P, lab, sp, base_z=None, d_range=None):
    """Points that close each cluster along its base (scaled section coords).

    The floor runs at `base_z` (default: the cluster's lowest point) between
    the cluster's base corners. Where the shell runs off an end of the
    section (`d_range`), a wall goes down from its lowest point at that end;
    where the shell ends above the floor (a stem that stops at the base of
    the data), a wall continues it down."""
    out = []
    for c in np.unique(lab):
        Q = P[lab == c]
        if len(Q) < 4:
            continue
        zmin = Q[:, 1].min()
        floor = zmin if base_z is None else min(base_z, zmin)
        tol = max(3 * sp, 0.02 * np.ptp(Q[:, 1]))
        band = Q[Q[:, 1] <= zmin + tol]
        corners = [(band[:, 0].min(), band[band[:, 0].argmin(), 1]),
                   (band[:, 0].max(), band[band[:, 0].argmax(), 1])]
        if d_range is not None:
            for end in d_range:
                near = Q[np.abs(Q[:, 0] - end) <= 2 * sp]
                if len(near):
                    corners.append((end, near[:, 1].min()))
        corners.sort()
        dl, zl = corners[0]
        dr, zr = corners[-1]
        if dr - dl <= 2 * sp:
            continue
        step = max(sp, 1e-9)
        n = int(np.ceil((dr - dl) / step)) + 1
        out.append(np.column_stack([np.linspace(dl, dr, n), np.full(n, floor)]))
        for d, z in ((dl, zl), (dr, zr)):
            if z - floor > step:
                m = int(np.ceil((z - floor) / step)) + 1
                out.append(np.column_stack([np.full(m, d), np.linspace(floor, z, m)]))
    return np.vstack(out) if out else np.empty((0, 2))


def _cluster_thresholds(P, tri, e, cluster_gap=None, edge_factor=4.0):
    """Per-cluster wall threshold, cluster labels and point spacing. Points
    are clustered by single linkage (Delaunay edges <= cluster_gap, default
    10 x the point spacing); within a cluster the threshold is
    max(edge_factor x spacing, 1.5 x its longest minimum-spanning-tree edge),
    so every cluster closes up (a sparse sonar roof included) while separate
    bodies stay apart."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components, minimum_spanning_tree
    sp = point_spacing(P)
    gap = cluster_gap if cluster_gap is not None else 10.0 * sp
    E = np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    L = np.concatenate([e[:, 0], e[:, 1], e[:, 2]])
    E.sort(axis=1)
    E, first = np.unique(E, axis=0, return_index=True)
    L = L[first]
    ok = L <= gap
    n = len(P)
    G = coo_matrix((L[ok] + 1e-12, (E[ok, 0], E[ok, 1])), shape=(n, n)).tocsr()
    ncl, lab = connected_components(G, directed=False)
    T = minimum_spanning_tree(G).tocoo()
    longest = np.zeros(ncl)
    if T.nnz:
        np.maximum.at(longest, lab[T.row], T.data)
    thr_c = np.maximum(edge_factor * sp, 1.5 * longest)
    return thr_c, lab, sp


def _walls(tri, e, lab, thr_c, max_edge=None):
    """(m, 3) bool: is the edge opposite vertex j of triangle i a wall?
    e columns are edges (0,1), (1,2), (2,0), i.e. opposite vertices 2, 0, 1."""
    opp = e[:, [1, 2, 0]]                       # edge length opposite vertex 0, 1, 2
    u = tri[:, [1, 2, 0]]                       # edge endpoints opposite vertex 0, 1, 2
    v = tri[:, [2, 0, 1]]
    if max_edge is not None:
        return opp <= max_edge
    same = lab[u] == lab[v]
    return same & (opp <= thr_c[lab[u]])


def _outside(nb, wall):
    """Flood from the hull through non-wall edges."""
    out = np.zeros(len(nb), bool)
    seeds = np.where(((nb == -1) & ~wall).any(axis=1))[0]
    out[seeds] = True
    stack = list(seeds)
    while stack:
        i = stack.pop()
        for m in range(3):
            j = nb[i, m]
            if j >= 0 and not out[j] and not wall[i, m]:
                out[j] = True
                stack.append(j)
    return out


def point_spacing(P, k=4, q=90):
    """A robust local point spacing: the q-th percentile of the distance to the
    k-th nearest neighbour. Big enough to bridge the gaps along a sparse ring
    of shell points, small against the gap between separate bodies."""
    P = np.asarray(P, float)
    k = min(k, len(P) - 1)
    if k < 1:
        return 0.0
    try:
        from scipy.spatial import cKDTree
        dist, _ = cKDTree(P).query(P, k=k + 1)
        return float(np.percentile(dist[:, k], q))
    except ImportError:
        span = np.hypot(*(P.max(axis=0) - P.min(axis=0)))
        return float(span / np.sqrt(len(P)))


def boundary_rings(tri):
    """Closed boundary loops (vertex index lists) of a set of CCW triangles.
    Outer boundaries come out CCW, holes CW."""
    E = np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    # a directed edge is on the boundary if its reverse is not present
    n = int(tri.max()) + 1
    fwd = E[:, 0].astype(np.int64) * n + E[:, 1]
    rev = E[:, 1].astype(np.int64) * n + E[:, 0]
    bd = E[~np.isin(fwd, rev)]
    nxt = {}
    for u, v in bd:
        nxt.setdefault(int(u), []).append(int(v))
    rings = []
    while nxt:
        start = next(iter(nxt))
        ring = [start]
        cur = start
        while True:
            outs = nxt.get(cur)
            if not outs:
                break
            v = outs.pop()
            if not outs:
                del nxt[cur]
            if v == start:
                break
            ring.append(v)
            cur = v
            if len(ring) > len(bd) + 1:     # safety
                break
        if len(ring) >= 3:
            rings.append(ring)
    return rings


def _outline_shapely(P, k, max_edge):
    """Fallback without scipy: shapely concave hull (GEOS >= 3.11)."""
    try:
        import shapely
        from shapely import MultiPoint
    except ImportError:
        return [], []
    span = float(np.hypot(*(P.max(axis=0) - P.min(axis=0)))) or 1.0
    ratio = 0.05 if max_edge is None else float(np.clip(max_edge / span, 0.0, 1.0))
    h = shapely.concave_hull(MultiPoint(P), ratio=ratio)
    polys = list(getattr(h, "geoms", [h]))
    outer = []
    for g in polys:
        if g.geom_type != "Polygon" or g.is_empty:
            continue
        xy = np.asarray(g.exterior.coords)
        if ring_area(xy) < 0:
            xy = xy[::-1]
        xy = xy.copy()
        xy[:, 0] /= k
        outer.append(xy)
    return outer, []


# -------------------------------------------------------------------- traces

def trace(d, z, step, length, stat="median", max_gap=None):
    """Binned statistic of z along the section: bin centres and values (NaN
    where a bin is empty). Empty runs shorter than `max_gap` are bridged
    linearly."""
    d = np.asarray(d, float)
    z = np.asarray(z, float)
    nb = max(int(np.ceil(length / step)), 1)
    edges = np.linspace(0.0, length, nb + 1)
    centres = 0.5 * (edges[:-1] + edges[1:])
    out = np.full(nb, np.nan)
    b = np.clip(np.searchsorted(edges, d, side="right") - 1, 0, nb - 1)
    order = np.argsort(b, kind="stable")
    b, zs = b[order], z[order]
    if len(b):
        starts = np.r_[0, np.where(np.diff(b))[0] + 1]
        bins = b[starts]
        if stat == "max":
            out[bins] = np.maximum.reduceat(zs, starts)
        elif stat == "min":
            out[bins] = np.minimum.reduceat(zs, starts)
        elif stat == "mean":
            out[bins] = np.add.reduceat(zs, starts) / np.diff(np.r_[starts, len(zs)])
        else:
            for s0, s1, bb in zip(starts, np.r_[starts[1:], len(zs)], bins):
                out[bb] = np.median(zs[s0:s1])
    if max_gap:
        out = bridge_gaps(centres, out, max_gap)
    return centres, out


def bridge_gaps(x, v, max_gap):
    """Linearly fill NaN runs whose finite neighbours are <= max_gap apart."""
    v = v.copy()
    ok = np.where(np.isfinite(v))[0]
    for a, b in zip(ok[:-1], ok[1:]):
        if b - a > 1 and x[b] - x[a] <= max_gap:
            v[a + 1:b] = np.interp(x[a + 1:b], [x[a], x[b]], [v[a], v[b]])
    return v


def trace_at(stations_d, trace_d, trace_z, max_gap):
    """A surface trace interpolated to section stations; NaN farther than
    `max_gap` from a trace value or outside the trace."""
    td, tz = np.asarray(trace_d, float), np.asarray(trace_z, float)
    ok = np.isfinite(tz)
    out = np.full(len(stations_d), np.nan)
    if ok.sum() < 1:
        return out
    td, tz = td[ok], tz[ok]
    if len(td) == 1:
        near = np.abs(stations_d - td[0]) <= max_gap / 2
        out[near] = tz[0]
        return out
    v = np.interp(stations_d, td, tz, left=np.nan, right=np.nan)
    # distance to the nearest finite trace node on each side
    j = np.clip(np.searchsorted(td, stations_d), 1, len(td) - 1)
    gap = td[j] - td[j - 1]
    v[gap > max_gap] = np.nan
    return v


def add_surface_trace(sec, cs: CloudSlice, max_gap=None, name=None, position=None):
    """Put a surface-mode slice into the section's horizon stack."""
    if cs.trace_d is None:
        raise ValueError(f"{cs.name}: not a surface slice")
    step = float(np.median(np.diff(cs.trace_d))) if len(cs.trace_d) > 1 else sec.path.length
    z = trace_at(sec.dist, cs.trace_d, cs.trace_z, max_gap or 3 * step)
    sec.add_series(name or cs.name, z, source=cs.source, position=position)
    return sec
