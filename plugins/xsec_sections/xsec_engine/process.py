"""Clean-up of sampled surfaces: gap projection, smoothing, stratigraphic order."""
from __future__ import annotations

import numpy as np

from .sample import Section


def project_gaps(sec: Section, min_overlap=3, skip=()):
    """Fill gaps in a surface by hanging it off a neighbouring surface.

    Where surface S has no data but the reference surface R does,
    S = R - mean(R - S) over the stations where both exist; that is, S keeps its
    average distance from R. The reference is the nearest surface above that
    has data at the gap (top-down pass), then the nearest below (bottom-up
    pass) for anything still empty. Filled stations are flagged in
    `sec.filled`, and plots draw them dashed.

    This is the notebook's `project_z_values`, generalised to partial references.
    `skip`: surfaces that are never filled or used as a reference (e.g. a DEM).
    """
    names = [n for n in sec.names if n not in set(skip)]
    for passes in (names, names[::-1]):
        for i, n in enumerate(passes):
            z = sec.z[n]
            gap = ~np.isfinite(z)
            if not gap.any() or gap.all():
                continue
            for ref in passes[:i][::-1]:          # nearest first
                r = sec.z[ref]
                both = np.isfinite(r) & np.isfinite(z) & ~sec.filled[n]
                if both.sum() < min_overlap:
                    continue
                dz = np.mean(r[both] - z[both])
                todo = gap & np.isfinite(r)
                if todo.any():
                    z[todo] = r[todo] - dz
                    sec.filled[n] = sec.filled[n] | todo
                    gap = ~np.isfinite(z)
                if not gap.any():
                    break
    return sec


def smooth(sec: Section, window: float, names=None, polyorder=2):
    """Savitzky-Golay smoothing over `window` map units (0 = off). NaN runs are left alone."""
    try:
        from scipy.signal import savgol_filter
    except ImportError:
        savgol_filter = _savgol

    if not window or len(sec.dist) < 5:
        return sec
    step = float(np.median(np.diff(sec.dist)))
    w = int(round(window / step)) | 1
    if w <= polyorder + 1:
        return sec
    for n in names or sec.names:
        z = sec.z[n]
        for a, b in _runs(np.isfinite(z)):
            if b - a >= w:
                z[a:b] = savgol_filter(z[a:b], w, polyorder)
    return sec


def _savgol(y, w, polyorder):
    """Savitzky-Golay without scipy: least-squares polynomial on each window
    (the ends use the first/last full window's fit, as scipy's mode='interp')."""
    y = np.asarray(y, float)
    h = w // 2
    t = np.arange(-h, h + 1, dtype=float)
    A = np.vander(t, polyorder + 1, increasing=True)
    coef = np.linalg.pinv(A)[0]                      # value at the window centre
    out = np.convolve(y, coef[::-1], mode="same")
    for lo, hi, ts in ((0, h, np.arange(0, h)), (len(y) - h, len(y), np.arange(w - h, w))):
        seg = y[:w] if lo == 0 else y[-w:]
        p = np.linalg.lstsq(A, seg, rcond=None)[0]
        out[lo:hi] = np.vander(ts - h, polyorder + 1, increasing=True) @ p
    return out


def enforce_order(sec: Section, skip=()):
    """No crossings: each surface is clipped so it is never above the one over it
    (pinch-outs become zero thickness). `skip` surfaces (e.g. DEM) are left as is
    and don't clip the others."""
    above = None
    for n in sec.names:
        if n in set(skip):
            continue
        z = sec.z[n]
        if above is not None:
            m = np.isfinite(z) & np.isfinite(above) & (z > above)
            z[m] = above[m]
            above = np.where(np.isfinite(z), z, above)
        else:
            above = z.copy()
    return sec


def cut_by_bodies(sec: Section, bodies=None, skip=(), blank=False):
    """Horizons stop at body outlines (a salt diapir pierces the beds).

    `bodies`: names of point clouds / meshes whose outlines cut (None = all).
    The outlines are kept in `sec.cutters` and the stations inside them in
    `sec.cut_mask`. Contacts and units are then clipped exactly against the
    outlines when they are built (with shapely; without it, the masked
    stations are dropped). Units keep filling up to the body, e.g. the beds
    dragged up against a salt flank. With blank=True the stations inside are
    set to NaN instead (the old behaviour).

    Run it after project_gaps (gaps hung off neighbouring horizons are clipped
    too) and before enforce_order. Returns {surface: stations inside}."""
    from .geom import points_in_ring
    rings = [r for cs in sec.clouds if bodies is None or cs.name in bodies for r in cs.outlines]
    rings += [p for mc in sec.meshes if bodies is None or mc.name in bodies
              for p, c in zip(mc.pieces, mc.closed) if c]
    out = {}
    if not rings:
        return out
    sec.cutters = list(sec.cutters) + [np.asarray(r, float) for r in rings]
    d = sec.dist
    for n in sec.names:
        if n in set(skip):
            continue
        z = sec.z[n]
        ok = np.isfinite(z)
        if not ok.any():
            continue
        inside = np.zeros(len(z), bool)
        for r in rings:
            box = ((d >= r[:, 0].min()) & (d <= r[:, 0].max()) & ok &
                   (z >= r[:, 1].min()) & (z <= r[:, 1].max()))
            if box.any():
                inside[box] |= points_in_ring(d[box], z[box], r)
        prev = sec.cut_mask.get(n)
        sec.cut_mask[n] = inside if prev is None else (prev | inside)
        if inside.any():
            if blank:
                z[inside] = np.nan
                sec.filled[n] = sec.filled[n] & ~inside
            out[n] = int(inside.sum())
    if blank:
        sec.cutters = []
        sec.cut_mask = {}
    return out


def exaggerate_relief(sec: Section, name, factor, about=None):
    """Exaggerate the relief of one surface (e.g. the ground) by `factor`
    about a centre elevation, which stays put: z' = c + factor * (z - c).
    `about`: the centre; None = the middle of the surface's range on this
    section. Works on a sampled surface (`sec.z`) or a point cloud (points,
    trace and outlines). Returns the centre used; None if nothing to do."""
    if factor is None or factor == 1:
        return None
    if name in sec.z:
        z = sec.z[name]
        ok = np.isfinite(z)
        if not ok.any():
            return None
        c = 0.5 * (np.nanmin(z) + np.nanmax(z)) if about is None else float(about)
        sec.z[name] = c + factor * (z - c)
        if name in sec.z_std:
            sec.z_std[name] = sec.z_std[name] * abs(factor)
    else:
        cs = next((c for c in sec.clouds if c.name == name), None)
        if cs is None:
            return None
        zs = [cs.z] + ([cs.trace_z] if cs.trace_z is not None else [])
        allz = np.concatenate([np.asarray(v, float).ravel() for v in zs]) if zs else np.empty(0)
        allz = allz[np.isfinite(allz)]
        if not len(allz):
            return None
        c = 0.5 * (allz.min() + allz.max()) if about is None else float(about)
        f = lambda v: c + factor * (np.asarray(v, float) - c)  # noqa: E731
        cs.z = f(cs.z)
        if cs.trace_z is not None:
            cs.trace_z = f(cs.trace_z)
        for rings in (cs.outlines, cs.holes):
            for r in rings or []:
                r[:, 1] = f(r[:, 1])
    sec.relief[name] = (float(factor), float(c))
    return c


def _runs(mask):
    """[start, stop) index pairs of True runs."""
    m = np.concatenate([[False], np.asarray(mask, bool), [False]])
    d = np.diff(m.astype(int))
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))
