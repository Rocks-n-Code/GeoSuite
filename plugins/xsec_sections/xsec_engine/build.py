"""Contacts (lines), units (polygons), point-cloud and mesh features from a
sampled section, in two spaces:

- map space: 3D geometry in the section's CRS. Contacts are LineString Z draped
  along the path; units are vertical "curtain" Polygon Z (top edge forward,
  base edge back). Load them in a 3D viewer (QGIS 3D, ArcGIS Pro scene,
  Leapfrog...). Seen in plan view the curtains have no area, so 2D validity
  checks report them as invalid; that's expected.
- section space: 2D (distance along section, elevation), for drawing and CAD.

The `*_rows` functions need only numpy: each row is a dict of attributes plus
coordinate arrays (`map_xyz` / `sec_xy`, or rings `map_ring` / `sec_ring`).
`contacts()` and `units()` wrap them in pandas DataFrames with shapely
geometry (`map_geom`, `sec_geom`).
"""
from __future__ import annotations

import numpy as np

from .geom import ring_area
from .process import _runs
from .sample import Section

_trapz = getattr(np, "trapezoid", None) or np.trapz


def _have_shapely():
    try:
        import shapely
        return hasattr(shapely, "unary_union")     # shapely 2 API (1.8 lacks the top-level names)
    except ImportError:
        return False


def _exact(sec):
    """Clip against body outlines exactly (shapely) or by masked stations."""
    return bool(getattr(sec, "cutters", None)) and _have_shapely()


def _zview(sec, n, exact):
    z = sec.z[n]
    m = getattr(sec, "cut_mask", {}).get(n)
    if exact or m is None or not m.any():
        return z
    return np.where(m, np.nan, z)


def _cutter_union(sec):
    from shapely import Polygon, unary_union
    polys = []
    for r in sec.cutters:
        p = Polygon(r)
        if not p.is_valid:
            p = p.buffer(0)
        if not p.is_empty:
            polys.append(p)
    return unary_union(polys)


def contact_rows(sec: Section, min_points=2):
    """One row per continuous run of a surface, split where it switches between
    sampled and projected (kind = 'sampled' | 'projected')."""
    rows = []
    d, x, y = sec.dist, sec.st.x, sec.st.y
    exact = _exact(sec)
    for order, n in enumerate(sec.names):
        z = _zview(sec, n, exact)
        f = sec.filled.get(n, np.zeros(len(z), bool))
        for a, b in _runs(np.isfinite(z)):
            # split the run by kind, sharing the boundary point so lines join up
            kinds = f[a:b]
            cut = [a] + [a + i for i in range(1, b - a) if kinds[i] != kinds[i - 1]] + [b]
            for k in range(len(cut) - 1):
                s, e = cut[k], cut[k + 1]
                e2 = min(e + 1, b)
                if e2 - s < min_points:
                    continue
                kind = "projected" if f[s:e].all() else "sampled"
                idx = slice(s, e2)
                rows.append(dict(
                    section=sec.name, surface=n, order=order, kind=kind,
                    d0=float(d[s]), d1=float(d[e2 - 1]),
                    zmin=float(np.nanmin(z[idx])), zmax=float(np.nanmax(z[idx])),
                    zmean=float(np.nanmean(z[idx])),
                    source=sec.sources.get(n, ""),
                    map_xyz=np.column_stack([x[idx], y[idx], z[idx]]),
                    sec_xy=np.column_stack([d[idx], z[idx]]),
                ))
    if exact:
        rows = _clip_lines(sec, rows, key="surface")
    return rows


def _clip_lines(sec, rows, key):
    """Remove the parts of section lines inside the cutters (exact)."""
    from shapely import LineString
    U = _cutter_union(sec)
    cut = set(getattr(sec, "cut_mask", {}))
    out = []
    for r in rows:
        if r[key] not in cut:
            out.append(r)
            continue
        g = LineString(r["sec_xy"])
        if not g.intersects(U):
            out.append(r)
            continue
        g = g.difference(U)
        for p in getattr(g, "geoms", [g]):
            if p.is_empty or p.geom_type != "LineString" or len(p.coords) < 2:
                continue
            xy = np.asarray(p.coords)[:, :2]
            r2 = dict(r, d0=float(xy[:, 0].min()), d1=float(xy[:, 0].max()),
                      zmin=float(xy[:, 1].min()), zmax=float(xy[:, 1].max()),
                      zmean=float(xy[:, 1].mean()), sec_xy=xy,
                      map_xyz=sec.path.to_map(xy[:, 0], xy[:, 1]))
            out.append(r2)
    return out


def _clip_polys(sec, rows):
    """Subtract the cutters from unit polygons (exact). A unit may split into
    several parts or get holes (`sec_holes` / `map_holes`)."""
    from shapely import Polygon
    U = _cutter_union(sec)
    out = []
    for r in rows:
        g = Polygon(r["sec_ring"])
        if not g.is_valid:
            g = g.buffer(0)
        if not g.intersects(U):
            out.append(r)
            continue
        g = g.difference(U)
        parts = [p for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon" and not p.is_empty
                 and p.area > 1e-9 * max(g.area, 1e-12)]
        for k, p in enumerate(parts):
            ring = np.asarray(p.exterior.coords)[:, :2]
            holes = [np.asarray(h.coords)[:, :2] for h in p.interiors]
            r2 = dict(r, d0=float(ring[:, 0].min()), d1=float(ring[:, 0].max()), area=float(p.area),
                      sec_ring=ring, map_ring=sec.path.to_map(ring[:, 0], ring[:, 1]))
            if holes:
                r2["sec_holes"] = holes
                r2["map_holes"] = [sec.path.to_map(h[:, 0], h[:, 1]) for h in holes]
            out.append(r2)
    seen = {}
    for r in out:                      # renumber parts per unit
        seen[r["unit"]] = seen.get(r["unit"], 0) + 1
        r["part"] = seen[r["unit"]]
    return out


def unit_rows(sec: Section, min_thickness=0.0, names=None, skip_top=(), exclude=()):
    """Polygons between consecutive surfaces (a unit is named by its top surface).

    The unit between top T and base B exists where both are defined and
    T - B > min_thickness; each continuous stretch becomes one polygon
    (`part` = 1, 2, ...). Surfaces in `skip_top` don't start a unit (e.g. a
    '_b' base surface whose interval below is not a unit) but still serve as
    a base for the unit above them. Surfaces in `exclude` (lines-only, e.g. a
    DEM or a marker) take no part at all.
    """
    names = [n for n in (names or sec.names) if n not in set(exclude)]
    rows = []
    d, x, y = sec.dist, sec.st.x, sec.st.y
    exact = _exact(sec)
    for i in range(len(names) - 1):
        top, base = names[i], names[i + 1]
        if top in set(skip_top):
            continue
        zt, zb = _zview(sec, top, exact), _zview(sec, base, exact)
        with np.errstate(invalid="ignore"):
            th = zt - zb
            ok = np.isfinite(th) & (th > min_thickness)
        for part, (a, b) in enumerate(_runs(ok), 1):
            if b - a < 2:
                continue
            s = slice(a, b)
            dd, t, bb = d[s], zt[s], zb[s]
            sec_ring = np.vstack([np.column_stack([dd, t]), np.column_stack([dd[::-1], bb[::-1]]),
                                  [[dd[0], t[0]]]])
            map_ring = np.vstack([np.column_stack([x[s], y[s], t]),
                                  np.column_stack([x[s][::-1], y[s][::-1], bb[::-1]]),
                                  [[x[s][0], y[s][0], t[0]]]])
            proj = (sec.filled.get(top, np.zeros(len(d), bool))[s] |
                    sec.filled.get(base, np.zeros(len(d), bool))[s])
            area = float(_trapz(t - bb, dd))
            rows.append(dict(
                section=sec.name, unit=top, top=top, base=base, order=i, part=part,
                d0=float(dd[0]), d1=float(dd[-1]),
                thick_mean=float(np.mean(t - bb)), thick_max=float(np.max(t - bb)),
                area=area, pct_projected=round(100.0 * proj.mean(), 1),
                map_ring=map_ring, sec_ring=sec_ring,
            ))
    if exact:
        rows = _clip_polys(sec, rows)
    return rows


def body_rows(sec: Section, include_open_meshes=False):
    """Closed outlines: point-cloud bodies (alpha shapes) and closed mesh cuts.
    `area` is in section units (map distance x z units)."""
    rows = []
    for cs in sec.clouds:
        for part, ring in enumerate(cs.outlines, 1):
            rows.append(_body(sec, cs.name, "cloud_outline", part, ring, cs.source, len(cs)))
    for mc in sec.meshes:
        part = 0
        for piece, closed in zip(mc.pieces, mc.closed):
            if closed:
                part += 1
                rows.append(_body(sec, mc.name, "mesh_cut", part, piece, mc.source, None))
    return rows


def _body(sec, layer, kind, part, ring, source, npts):
    ring = np.asarray(ring, float)
    if ring_area(ring) < 0:
        ring = ring[::-1]
    return dict(section=sec.name, layer=layer, kind=kind, part=part,
                d0=float(ring[:, 0].min()), d1=float(ring[:, 0].max()),
                zmin=float(ring[:, 1].min()), zmax=float(ring[:, 1].max()),
                area=abs(ring_area(ring)), n_points=npts if npts is not None else -1,
                source=source, sec_ring=ring, map_ring=sec.path.to_map(ring[:, 0], ring[:, 1]))


def trace_rows(sec: Section):
    """Open lines: point-cloud surface traces and open mesh cuts (e.g. a
    caprock surface)."""
    rows = []
    for cs in sec.clouds:
        if cs.trace_d is None:
            continue
        ok = np.isfinite(cs.trace_z)
        for part, (a, b) in enumerate(_runs(ok), 1):
            if b - a < 2:
                continue
            dz = np.column_stack([cs.trace_d[a:b], cs.trace_z[a:b]])
            rows.append(_line(sec, cs.name, "cloud_trace", part, dz, cs.source))
    for mc in sec.meshes:
        part = 0
        for piece, closed in zip(mc.pieces, mc.closed):
            if not closed and len(piece) >= 2:
                part += 1
                rows.append(_line(sec, mc.name, "mesh_cut", part, piece, mc.source))
    return rows


def _line(sec, layer, kind, part, dz, source):
    dz = np.asarray(dz, float)
    return dict(section=sec.name, layer=layer, kind=kind, part=part,
                d0=float(dz[:, 0].min()), d1=float(dz[:, 0].max()),
                zmin=float(dz[:, 1].min()), zmax=float(dz[:, 1].max()), source=source,
                sec_xy=dz, map_xyz=sec.path.to_map(dz[:, 0], dz[:, 1]))


def cloud_point_table(sec: Section):
    """All slab points of all clouds as columns (numpy arrays)."""
    cols = dict(section=[], layer=[], mode=[], d=[], z=[], offset=[], x=[], y=[])
    for cs in sec.clouds:
        n = len(cs)
        cols["section"] += [sec.name] * n
        cols["layer"] += [cs.name] * n
        cols["mode"] += [cs.mode] * n
        for k in ("d", "z", "offset", "x", "y"):
            cols[k].append(getattr(cs, k))
    for k in ("d", "z", "offset", "x", "y"):
        cols[k] = np.concatenate(cols[k]) if cols[k] else np.empty(0)
    return cols


# ------------------------------------------------- pandas / shapely wrappers

def _frame(rows, line_keys=(), ring_keys=()):
    import pandas as pd
    from shapely import LineString, Polygon
    out = []
    for r in rows:
        r = dict(r)
        if "map_xyz" in r:
            r["map_geom"] = LineString(r.pop("map_xyz"))
            r["sec_geom"] = LineString(r.pop("sec_xy"))
        if "map_ring" in r:
            r["map_geom"] = Polygon(r.pop("map_ring"), r.pop("map_holes", None))
            r["sec_geom"] = Polygon(r.pop("sec_ring"), r.pop("sec_holes", None))
        out.append(r)
    return pd.DataFrame(out)


def contacts(sec: Section, min_points=2):
    """contact_rows as a DataFrame with shapely `map_geom` / `sec_geom`."""
    return _frame(contact_rows(sec, min_points))


def units(sec: Section, min_thickness=0.0, names=None, skip_top=(), exclude=()):
    """unit_rows as a DataFrame with shapely `map_geom` / `sec_geom`."""
    return _frame(unit_rows(sec, min_thickness, names, skip_top, exclude))


def bodies(sec: Section):
    return _frame(body_rows(sec))


def traces(sec: Section):
    return _frame(trace_rows(sec))
