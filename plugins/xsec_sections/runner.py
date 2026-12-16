"""Build cross sections from a SectionConfig and the layers of a QGIS project,
using the xsec engine. Shared by the dock and the Processing algorithms."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np
from qgis.core import QgsCoordinateReferenceSystem, QgsMapLayer, QgsProject

from . import qgis_io as qio
from .config import InputItem, SectionConfig
from .xsec_engine import (Mesh, Surface, add_surface_trace, cut_by_bodies, cut_mesh, enforce_order,
                          exaggerate_relief, mesh_bounds,
                          extend_line, project_gaps, read_mesh, sample_section, slice_cloud,
                          smooth, transform_mesh)
from .xsec_engine.geom import Polyline


@dataclass
class Result:
    sections: list
    crs: QgsCoordinateReferenceSystem
    k: float                      # map distance -> z units
    styles: dict
    lines_only: list
    wells: list = field(default_factory=list)
    messages: list = field(default_factory=list)


class Cancelled(Exception):
    pass


class _Cache:
    """Least-recently-used cache with a memory budget (bytes)."""

    def __init__(self, budget):
        from collections import OrderedDict
        self.budget, self.d, self.used = budget, OrderedDict(), 0

    def get(self, key):
        v = self.d.get(key)
        if v is not None:
            self.d.move_to_end(key)
        return v

    def put(self, key, value, size):
        if key in self.d:
            self.used -= self.d.pop(key)[1]
        self.d[key] = (value, size)
        self.used += size
        while self.used > self.budget and len(self.d) > 1:
            _, (_, sz) = self.d.popitem(last=False)
            self.used -= sz

    def clear(self):
        self.d.clear()
        self.used = 0


_MESH_CACHE = _Cache(2 * 1024 ** 3)      # meshes in the section CRS: ~2 GB (40+ caverns stay loaded)
_BOUNDS: dict = {}                        # (path, mtime, size) -> mesh_bounds


def _file_key(path):
    st = os.stat(path)
    return (path, st.st_mtime, st.st_size)


def mesh_file_bounds(path):
    """(xmin, ymin, zmin, xmax, ymax, zmax) of a mesh file as stored (cached)."""
    key = _file_key(path)
    b = _BOUNDS.get(key)
    if b is None:
        b = _BOUNDS[key] = mesh_bounds(path)
    return b


def guess_mesh_crs(path, project=None):
    """Guess a mesh's CRS from the project layers whose extent holds it.

    Mesh files carry no CRS. The centre of the mesh's plan-view box is checked
    against every layer's extent in that layer's own CRS; the project CRS wins
    a tie. Returns (CRS or None, mesh box (xmin, ymin, xmax, ymax))."""
    project = project or QgsProject.instance()
    b = mesh_file_bounds(path)
    box = (b[0], b[1], b[3], b[4])
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    votes = {}
    for lyr in project.mapLayers().values():
        c = lyr.crs()
        if not c.isValid() or c.isGeographic():
            continue
        e = lyr.extent()
        if e.isNull() or e.isEmpty():
            continue
        mx, my = 0.25 * e.width() + 1.0, 0.25 * e.height() + 1.0
        if e.xMinimum() - mx <= cx <= e.xMaximum() + mx and e.yMinimum() - my <= cy <= e.yMaximum() + my:
            key = c.authid() or c.toWkt()
            votes.setdefault(key, [c, 0])[1] += 1
    if not votes:
        return None, box
    pc = project.crs()
    pk = pc.authid() or pc.toWkt()
    if pk in votes:
        return votes[pk][0], box
    return max(votes.values(), key=lambda v: v[1])[0], box


def load_mesh(item: InputItem, crs) -> Mesh:
    """Read a mesh file and put it in the section CRS and z units (cached)."""
    key = _file_key(item.path) + (item.crs, crs.authid() or crs.toWkt(), item.z_scale, item.z_offset)
    hit = _MESH_CACHE.get(key)
    m = hit[0] if hit is not None else None
    if m is None:
        raw = read_mesh(item.path)
        src = QgsCoordinateReferenceSystem(item.crs) if item.crs else None
        if src is not None and src.isValid() and src != crs:
            m = transform_mesh(raw, qio.crs_wkt(src), qio.crs_wkt(crs), item.z_scale, item.z_offset)
        else:
            m = transform_mesh(raw, None, None, item.z_scale, item.z_offset)
        _MESH_CACHE.put(key, m, m.V.nbytes + m.F.nbytes)
    return m


def styles_for(cfg: SectionConfig):
    from matplotlib.colors import to_rgba
    st = {}
    for it in cfg.items:
        r, g, b, _ = to_rgba(it.color)
        fill = None if it.role == "line" else (r, g, b, it.fill_alpha)
        st[it.name] = (it.color, fill)
    return st


_OVERRIDE: dict = {}


def _layer(project, layer_id, kind):
    lyr = (_OVERRIDE.get(layer_id) or project.mapLayer(layer_id)) if layer_id else None
    if lyr is None:
        return None
    if kind == "raster" and lyr.type() != QgsMapLayer.RasterLayer:
        return None
    if kind in ("points", "vector") and lyr.type() != QgsMapLayer.VectorLayer:
        return None
    return lyr


def resolve_lines(cfg: SectionConfig, project, crs):
    if cfg.line_source == "layer":
        lyr = _layer(project, cfg.line_layer_id, "vector")
        if lyr is None:
            raise ValueError("Choose a line layer for the section paths.")
        lines = qio.lines_from_layer(lyr, crs, cfg.name_field, cfg.selected_only)
        if not lines:
            raise ValueError(f"No line features in {lyr.name()}"
                             + (" (selection is empty)" if cfg.selected_only else "") + ".")
        return lines
    if len(cfg.drawn) < 2:
        raise ValueError("Draw a section line on the map first (or pick a line layer).")
    c = np.asarray(cfg.drawn, float)
    if cfg.drawn_crs:
        src = QgsCoordinateReferenceSystem(cfg.drawn_crs)
        if src.isValid() and src != crs:
            from qgis.core import QgsCoordinateTransform, QgsPointXY
            ct = QgsCoordinateTransform(src, crs, project)
            c = np.array([[p.x(), p.y()] for p in (ct.transform(QgsPointXY(*xy)) for xy in c)])
    return [("A", c)]


def _cell_in_crs(lyr, crs, project):
    """A raster layer's cell size in units of `crs`."""
    r = float(min(lyr.rasterUnitsPerPixelX(), lyr.rasterUnitsPerPixelY()))
    if lyr.crs() == crs or not lyr.crs().isValid():
        return r
    from qgis.core import QgsCoordinateTransform, QgsPointXY
    ct = QgsCoordinateTransform(lyr.crs(), crs, project)
    c = lyr.extent().center()
    a = ct.transform(QgsPointXY(c.x(), c.y()))
    b = ct.transform(QgsPointXY(c.x() + r, c.y()))
    e = ct.transform(QgsPointXY(c.x(), c.y() + r))
    return float(min(np.hypot(b.x() - a.x(), b.y() - a.y()), np.hypot(e.x() - a.x(), e.y() - a.y())))


def working_crs(cfg, project):
    line_layer = _layer(project, cfg.line_layer_id, "vector") if cfg.line_source == "layer" else None
    rasters = [lyr for it in cfg.enabled("raster") if (lyr := _layer(project, it.layer_id, "raster"))]
    return qio.section_crs(project, line_layer, rasters)


def build(cfg: SectionConfig, project=None, feedback=None, only=None, layers=None, lines=None,
          crs=None) -> Result:
    """Sample every section of `cfg`. `only`: build just the section with this
    name. `feedback`: QgsFeedback-like (isCanceled, setProgress, pushInfo).
    `layers`: {layer id: layer} for layers that are not in the project
    (Processing inputs); `lines`: [(name, coords)] in `crs`, instead of the
    configured path."""
    project = project or QgsProject.instance()
    saved = dict(_OVERRIDE)                     # nested/overlapping builds keep their layers
    _OVERRIDE.update(layers or {})
    try:
        return _build(cfg, project, feedback, only, lines, crs)
    finally:
        _OVERRIDE.clear()
        _OVERRIDE.update(saved)


def _build(cfg, project, feedback, only, given_lines, crs):
    msgs = []
    crs = crs or working_crs(cfg, project)
    wkt = qio.crs_wkt(crs)
    k = cfg.dist_scale or qio.dist_to_z_factor(crs, cfg.zunits)

    surfaces, lines_only, res_layers = [], [], []
    for it in cfg.enabled("raster"):
        lyr = _layer(project, it.layer_id, "raster")
        if lyr is None:
            msgs.append(f"{it.name}: raster layer not found; skipped")
            continue
        if lyr.providerType() != "gdal":
            msgs.append(f"{it.name}: only GDAL rasters can be sampled; skipped")
            continue
        surfaces.append(Surface(lyr.source(), it.name, z_scale=it.z_scale, z_offset=it.z_offset))
        res_layers.append(lyr)
        if it.role == "line":
            lines_only.append(it.name)

    lines = given_lines if given_lines is not None else resolve_lines(cfg, project, crs)
    if not lines:
        raise ValueError("No section lines.")
    seen, named = set(), []
    for n, c in lines:                          # unique, non-empty names
        n = str(n).strip() if n is not None and str(n).strip() not in ("", "NULL") else "A"
        base, i = n, 2
        while n in seen:
            n, i = f"{base}_{i}", i + 1
        seen.add(n)
        named.append((n, c))
    lines = named
    if only:
        lines = [ly for ly in lines if ly[0] == only] or lines[:1]
    if cfg.extend:
        lines = [(n, np.asarray(extend_line(c, cfg.extend).coords)[:, :2]) for n, c in lines]

    step = cfg.step
    if not step:
        horizon_res = []
        for lyr in res_layers:
            try:
                horizon_res.append(_cell_in_crs(lyr, crs, project))
            except Exception:  # noqa: BLE001
                horizon_res.append(None)                      # unknown cell size
        horizon_res = [r for r in horizon_res if r]
        longest = max(Polyline(c).length for _, c in lines)
        step = min(horizon_res) if horizon_res else longest / 500.0
        step = max(step, longest / 5000.0)        # at most ~5000 stations

    wells = []
    if cfg.wells_layer_id:
        wl = _layer(project, cfg.wells_layer_id, "vector")
        if wl is not None:
            wells = qio.read_wells(wl, crs, cfg.wells_name_field, cfg.wells_top_field,
                                   cfg.wells_base_field)

    sections = []
    far_meshes = set()
    n = len(lines)
    for i, (name, coords) in enumerate(lines):
        if feedback is not None and feedback.isCanceled():
            raise Cancelled()
        path = Polyline(coords)
        sec = sample_section(coords, surfaces, name=name, crs=wkt, step=step, swath=cfg.swath,
                             swath_n=cfg.swath_n, stat=cfg.stat, method=cfg.method,
                             null_values=cfg.null_values(), order=cfg.order)
        for it in cfg.enabled("raster"):
            if it.relief not in (None, 1, 1.0) and it.name in sec.z:
                exaggerate_relief(sec, it.name, it.relief, it.relief_about)
        slab0 = cfg.slab or max(2 * step, 0.01 * path.length)
        deferred = []                 # bodies closed at the base of the whole section
        for it in cfg.enabled("points"):
            lyr = _layer(project, it.layer_id, "points")
            if lyr is None:
                msgs.append(f"{it.name}: point layer not found; skipped")
                continue
            hw = it.slab or slab0
            x, y, z = qio.read_points(lyr, crs, qio.path_rect(coords, hw), it.z_field, feedback)
            if not np.isfinite(z).any() and len(z):
                msgs.append(f"{it.name}: points have no Z; set a Z field")
            z = z * it.z_scale + it.z_offset
            mode = {"horizon": "surface"}.get(it.role, it.role)
            if mode == "body" and it.close_base:
                mode = "points"
            cs = slice_cloud(path, x, y, z, hw, name=it.name, mode=mode, k=k,
                             close_base=it.close_base, trace_step=max(step, hw / 2),
                             trace_stat=it.trace_stat, source=lyr.source())
            sec.clouds.append(cs)
            if it.relief not in (None, 1, 1.0):
                exaggerate_relief(sec, it.name, it.relief, it.relief_about)
            if it.role == "horizon" and cs.trace_d is not None:
                if np.isfinite(cs.trace_z).any():
                    add_surface_trace(sec, cs)
                else:
                    msgs.append(f"{name}: {it.name} has no points within the slab")
                cs.trace_d = cs.trace_z = None        # drawn as a contact instead
            if it.role == "body" and it.close_base:
                deferred.append(cs)
        for it in cfg.enabled("mesh"):
            try:
                mesh = load_mesh(it, crs)
            except Exception as e:  # noqa: BLE001
                msgs.append(f"{it.name}: {e}")
                continue
            cut = cut_mesh(path, mesh, name=it.name)
            sec.meshes.append(cut)
            if not len(cut) and it.name not in far_meshes:
                V = mesh.V
                lo, hi = path.xy.min(axis=0), path.xy.max(axis=0)
                gap = max(0.0, V[:, 0].min() - hi[0], lo[0] - V[:, 0].max(),
                          V[:, 1].min() - hi[1], lo[1] - V[:, 1].max())
                if gap > path.length:
                    far_meshes.add(it.name)
                    msgs.append(f"{it.name}: the mesh is {gap:,.0f} map units from section {name}; "
                                f"check its CRS ({it.crs or 'not set = section CRS'}) and z scale.")
        if deferred:
            from .xsec_engine.clouds import outline_rings
            from .xsec_engine.plot import section_limits
            base = section_limits(sec)[0]
            for cs in deferred:
                cs.mode = "body"
                if len(cs) >= 4:
                    cs.outlines, cs.holes = outline_rings(cs.d, cs.z, k=k, close_base=True, base_z=base,
                                                          d_range=(0.0, path.length))
        if cfg.project_gaps:
            project_gaps(sec, skip=lines_only)
        cutters = [it.name for it in cfg.items if it.enabled and it.cuts and it.kind in ("points", "mesh")]
        if cutters:
            cut_by_bodies(sec, bodies=cutters, skip=lines_only)
        if cfg.smooth:
            smooth(sec, cfg.smooth)
        if cfg.enforce_order:
            enforce_order(sec, skip=lines_only)
        sections.append(sec)
        if feedback is not None:
            feedback.setProgress(100.0 * (i + 1) / n)
    return Result(sections=sections, crs=crs, k=k, styles=styles_for(cfg),
                  lines_only=lines_only, wells=wells, messages=msgs)


def summary(sec):
    """One line per section for logs."""
    parts = [f"{sec.name}: {sec.path.length:,.0f} long, {len(sec.dist)} stations"]
    if sec.names:
        parts.append(f"{len(sec.names)} horizons")
    for cs in sec.clouds:
        parts.append(f"{cs.name} {len(cs)} pts" + (f", {len(cs.outlines)} outline(s)" if cs.outlines else ""))
    for mc in sec.meshes:
        parts.append(f"{mc.name} {len(mc)} cut(s)")
    return "; ".join(parts)


def plot(res: Result, sec, ax, cfg: SectionConfig, ve=None, adjustable="box"):
    from .xsec_engine import plot_section
    ve = cfg.ve if ve is None else ve
    mo = cfg.wells_max_offset or 0.05 * sec.path.length
    # styles from the current settings: colour edits show without rebuilding
    return plot_section(sec, ax=ax, styles=styles_for(cfg), ve=ve, lines_only=res.lines_only,
                        unit_kw=dict(min_thickness=cfg.min_thickness),
                        wells=res.wells or None, well_max_offset=mo,
                        well_top_field="top" if cfg.wells_top_field else None,
                        well_base_field="base" if cfg.wells_base_field else None,
                        zunits=cfg.zunits, dist_scale=res.k, show_points=cfg.show_points,
                        point_size=cfg.point_size, adjustable=adjustable,
                        legend_names=cfg.groups())


def export_tables(res: Result, cfg: SectionConfig):
    from .xsec_engine.export import LAYERS, feature_layers
    tables = feature_layers(res.sections, unit_kw=dict(min_thickness=cfg.min_thickness,
                                                       exclude=tuple(res.lines_only)))
    groups = cfg.groups()
    if groups:
        for feats in tables.values():
            for attrs, _ in feats:
                n = attrs.get("layer") or attrs.get("surface") or attrs.get("top")
                if n is not None and "section" in attrs:
                    attrs["group"] = groups.get(n, "")
    return tables, LAYERS
