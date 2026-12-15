"""Sample gridded surfaces (GeoTIFFs) along a section path or a swath around it."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from typing import TYPE_CHECKING

from .geom import Polyline

if TYPE_CHECKING:                  # shapely is optional at run time
    from shapely.geometry import LineString
from .paths import Stations, stations

DATE_TAG = re.compile(r"^(.+?)_(?:19|20)\d{4,6}(?:_|$)")


def surface_name(path) -> str:
    """Name a surface from its file name: text before a _YYYYMM(DD) tag, else the stem.

    'B5a_b_202412_Lv4nearest_3.tif' -> 'B5a_b';  'dem_10m.tif' -> 'dem_10m'.
    """
    stem = Path(path).stem
    m = DATE_TAG.match(stem)
    return m.group(1) if m else stem


@dataclass
class Surface:
    """One gridded horizon. z_scale/z_offset convert the raster value to section
    elevation units (e.g. z_scale=3.28084 for a DEM in metres on a feet section)."""
    path: str
    name: str | None = None
    z_scale: float = 1.0
    z_offset: float = 0.0
    band: int = 1

    def __post_init__(self):
        self.path = str(self.path)
        if not self.name:
            self.name = surface_name(self.path)


@dataclass
class Section:
    """Sampled cross section. Surfaces are kept in order, top to bottom."""
    name: str
    line: LineString
    crs: object
    st: Stations
    z: dict = field(default_factory=dict)         # name -> elevation per station (NaN = no data)
    z_std: dict = field(default_factory=dict)     # swath spread (std) per station
    z_n: dict = field(default_factory=dict)       # swath samples used per station
    filled: dict = field(default_factory=dict)    # name -> bool mask of stations filled by projection
    sources: dict = field(default_factory=dict)   # name -> raster path
    swath: float = 0.0
    clouds: list = field(default_factory=list)    # CloudSlice: point clouds cut by a slab
    meshes: list = field(default_factory=list)    # MeshCut: meshes cut by the section plane
    cutters: list = field(default_factory=list)   # (d, z) rings that cut horizons (salt), see cut_by_bodies
    cut_mask: dict = field(default_factory=dict)  # name -> stations inside a cutter
    relief: dict = field(default_factory=dict)    # name -> (factor, centre) of exaggerate_relief

    def __post_init__(self):
        self.path = self.line if isinstance(self.line, Polyline) else Polyline(self.line)

    @property
    def names(self):
        return list(self.z)

    @property
    def dist(self):
        return self.st.dist

    def add_series(self, name, z, source="", std=None, n=None, position=None):
        """Add a horizon given directly as elevations at the stations (e.g. a
        trace through a point cloud). `position`: index in the top-down order
        (default: by mean elevation among the existing surfaces)."""
        z = np.asarray(z, float).copy()
        if z.shape != self.dist.shape:
            raise ValueError("series must have one value per station")
        if name in self.z:
            raise ValueError(f"duplicate surface name {name!r}")
        items = {k: (self.z[k], self.z_std.get(k), self.z_n.get(k), self.filled.get(k),
                     self.sources.get(k)) for k in self.z}
        new = (z, np.zeros(len(z)) if std is None else np.asarray(std, float),
               np.isfinite(z).astype(int) if n is None else np.asarray(n),
               np.zeros(len(z), bool), source)
        keys = list(items)
        if position is None:
            m = np.nanmean(z) if np.isfinite(z).any() else -np.inf
            position = len(keys)
            for i, k in enumerate(keys):
                zk = self.z[k]
                if np.isfinite(zk).any() and np.nanmean(zk) < m:
                    position = i
                    break
        keys.insert(position, name)
        items[name] = new
        for d in (self.z, self.z_std, self.z_n, self.filled, self.sources):
            d.clear()
        for k in keys:
            zz, sd, nn, ff, src = items[k]
            self.z[k] = zz
            self.z_std[k] = sd if sd is not None else np.zeros(len(zz))
            self.z_n[k] = nn if nn is not None else np.isfinite(zz).astype(int)
            self.filled[k] = ff if ff is not None else np.zeros(len(zz), bool)
            self.sources[k] = src or ""
        return self

    def to_frame(self):
        import pandas as pd
        df = pd.DataFrame({"dist": self.st.dist, "x": self.st.x, "y": self.st.y})
        for n, z in self.z.items():
            df[n] = z
            if n in self.filled and self.filled[n].any():
                df[f"{n}_projected"] = self.filled[n]
            if self.swath and n in self.z_std:
                df[f"{n}_std"] = self.z_std[n]
                df[f"{n}_n"] = self.z_n[n]
        return df


# ---------------------------------------------------------------- raster I/O
# rasterio is used when installed (the geo3d/CLI environment); otherwise GDAL's
# own Python bindings (always present inside QGIS).

def _have_rasterio():
    try:
        import rasterio  # noqa: F401
        return True
    except ImportError:
        return False


class _Raster:
    """Minimal read-only raster: transform (GDAL 6-tuple), crs (WKT), size, nodata, window reads."""

    def __init__(self, path, band=1):
        self.path = str(path)
        self.band = band
        if _have_rasterio():
            import rasterio
            self._r = rasterio.open(self.path)
            t = self._r.transform
            self.gt = (t.c, t.a, t.b, t.f, t.d, t.e)
            self.crs = self._r.crs.to_wkt() if self._r.crs else None
            self.width, self.height = self._r.width, self._r.height
            self.nodata = self._r.nodatavals[band - 1]
        else:
            from osgeo import gdal
            gdal.UseExceptions()
            self._g = gdal.Open(self.path)
            if self._g is None:
                raise IOError(f"cannot open raster {self.path}")
            self._r = None
            self.gt = self._g.GetGeoTransform()
            self.crs = self._g.GetProjection() or None
            self.width, self.height = self._g.RasterXSize, self._g.RasterYSize
            self.nodata = self._g.GetRasterBand(band).GetNoDataValue()

    @property
    def res(self):
        return abs(self.gt[1]), abs(self.gt[5])

    def colrow(self, x, y):
        """Fractional (col, row) of map points; pixel centres are at .5."""
        g = self.gt
        det = g[1] * g[5] - g[2] * g[4]
        with np.errstate(invalid="ignore", over="ignore"):    # inf from failed transforms
            dx, dy = x - g[0], y - g[3]
            col = (g[5] * dx - g[2] * dy) / det
            row = (-g[4] * dx + g[1] * dy) / det
        return col, row

    def read(self, c0, r0, w, h):
        if self._r is not None:
            from rasterio.windows import Window
            a = self._r.read(self.band, window=Window(c0, r0, w, h), masked=True)
            return a.astype(float).filled(np.nan)
        b = self._g.GetRasterBand(self.band)
        a = b.ReadAsArray(int(c0), int(r0), int(w), int(h)).astype(float)
        m = b.GetMaskBand().ReadAsArray(int(c0), int(r0), int(w), int(h))
        a[m == 0] = np.nan
        if self.nodata is not None:
            a[a == self.nodata] = np.nan
        return a

    def close(self):
        if self._r is not None:
            self._r.close()
        self._g = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def transform_xy(xs, ys, src_crs, dst_crs):
    """Reproject coordinate arrays between two CRS (any user input: EPSG:xxxx, WKT...)."""
    xs = np.asarray(xs, float)
    ys = np.asarray(ys, float)
    if src_crs is None or dst_crs is None or not crs_differs(src_crs, dst_crs):
        return xs, ys
    try:
        from pyproj import Transformer
        t = Transformer.from_crs(_crs_input(src_crs), _crs_input(dst_crs), always_xy=True)
        fx, fy = t.transform(xs.ravel(), ys.ravel())
    except ImportError:
        from osgeo import osr
        s, d = _osr(src_crs), _osr(dst_crs)
        ct = osr.CoordinateTransformation(s, d)
        pts = ct.TransformPoints(np.column_stack([xs.ravel(), ys.ravel()]).tolist())
        fx = np.array([p[0] for p in pts]); fy = np.array([p[1] for p in pts])
    return np.reshape(fx, xs.shape), np.reshape(fy, ys.shape)


def _crs_input(c):
    if hasattr(c, "to_wkt"):
        return c.to_wkt()
    if hasattr(c, "toWkt"):          # QgsCoordinateReferenceSystem
        return c.toWkt()
    return str(c)


def _osr(c):
    from osgeo import osr
    r = osr.SpatialReference()
    r.SetFromUserInput(_crs_input(c))
    r.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return r


def crs_differs(a, b):
    try:
        from pyproj import CRS
        return not CRS.from_user_input(_crs_input(a)).equals(CRS.from_user_input(_crs_input(b)),
                                                             ignore_axis_order=True)
    except ImportError:
        try:
            return not _osr(a).IsSame(_osr(b))
        except Exception:
            return _crs_input(a) != _crs_input(b)


_crs_differs = crs_differs   # old name


def bilinear(a, rr, cc, order=1):
    """Sample array `a` at fractional (row, col) (pixel-centre = integer).
    NaN cells poison the samples that use them (as scipy map_coordinates does)."""
    rr = np.clip(rr, 0, a.shape[0] - 1)
    cc = np.clip(cc, 0, a.shape[1] - 1)
    if order == 0:
        return a[np.round(rr).astype(int), np.round(cc).astype(int)]
    r0 = np.minimum(np.floor(rr).astype(int), a.shape[0] - 2) if a.shape[0] > 1 else np.zeros(rr.shape, int)
    c0 = np.minimum(np.floor(cc).astype(int), a.shape[1] - 2) if a.shape[1] > 1 else np.zeros(cc.shape, int)
    r1 = np.minimum(r0 + 1, a.shape[0] - 1)
    c1 = np.minimum(c0 + 1, a.shape[1] - 1)
    fr, fc = rr - r0, cc - c0
    out = (a[r0, c0] * (1 - fr) * (1 - fc) + a[r0, c1] * (1 - fr) * fc +
           a[r1, c0] * fr * (1 - fc) + a[r1, c1] * fr * fc)
    # exact hits on a node with NaN neighbours at zero weight should not be NaN
    exact = (fr == 0) & (fc == 0)
    out = np.where(exact, a[r0, c0], out)
    return out


def _read_values(src, xs, ys, method, null_values=()):
    """Raster values at map points (already in the raster CRS). NaN outside / nodata."""
    col, row = src.colrow(np.asarray(xs, float), np.asarray(ys, float))
    col = col - 0.5   # pixel-centre coordinates
    row = row - 0.5
    out = np.full(col.shape, np.nan)
    ok = np.isfinite(col) & np.isfinite(row)
    if not ok.any():
        return out
    pad = 2
    c0 = int(max(np.floor(col[ok].min()) - pad, 0))
    r0 = int(max(np.floor(row[ok].min()) - pad, 0))
    c1 = int(min(np.ceil(col[ok].max()) + pad + 1, src.width))
    r1 = int(min(np.ceil(row[ok].max()) + pad + 1, src.height))
    if c1 <= c0 or r1 <= r0:
        return out
    a = src.read(c0, r0, c1 - c0, r1 - r0)
    for nv in null_values or ():          # before interpolating, so holes don't bleed
        a[a == nv] = np.nan               # exact: a horizon at -9998.95 is data
    order = 0 if method == "nearest" else 1
    rr, cc = row - r0, col - c0
    if order == 0:
        rr, cc = np.round(rr), np.round(cc)
    inside = ok & (rr >= -0.5) & (cc >= -0.5) & (rr <= a.shape[0] - 0.5) & (cc <= a.shape[1] - 0.5)
    if inside.any():
        out[inside] = bilinear(a, rr[inside], cc[inside], order)
    return out


def sample_surface(surface: Surface, xs, ys, crs=None, method="bilinear", null_values=(0.0,)):
    """Elevations of one surface at map points given in `crs` (default: raster CRS)."""
    xs = np.asarray(xs, float)
    ys = np.asarray(ys, float)
    with _Raster(surface.path, surface.band) as src:
        if crs is not None and src.crs is not None:
            sx, sy = transform_xy(xs, ys, crs, src.crs)
        else:
            sx, sy = xs, ys
        v = _read_values(src, sx, sy, method, null_values)
    return v * surface.z_scale + surface.z_offset


def raster_crs(path):
    with _Raster(path) as src:
        return src.crs


def raster_res(path):
    with _Raster(path) as src:
        return float(min(src.res))


def sample_section(line, surfaces, *, name="A", crs=None, step=None,
                   swath=0.0, swath_n=9, stat="mean", method="bilinear",
                   null_values=(0.0,), order="given"):
    """Sample every surface along `line` (in `crs`; default: first raster's CRS).

    step     station spacing; default = the first raster's cell size.
    swath    total width of a band centred on the path. With swath > 0 each
             station is the `stat` (mean or median) of `swath_n` samples spread
             across the band perpendicular to the path, i.e. the average of
             `swath_n` parallel paths. The std and sample count are kept.
    method   'bilinear' or 'nearest'.
    null_values  raster values treated as no data in addition to the file's
             nodata (the old notebooks wrote 0 for 'no surface here').
    order    'given' keeps the surface order; 'z' sorts top-down by mean elevation.
    """
    surfaces = [s if isinstance(s, Surface) else Surface(s) for s in (surfaces or [])]
    if not surfaces and step is None:
        raise ValueError("give a step when there are no raster surfaces")
    names = [s.name for s in surfaces]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        raise ValueError(f"duplicate surface names {sorted(dup)}; give each a name")
    if crs is None and surfaces:
        crs = raster_crs(surfaces[0].path)
    if step is None:
        step = raster_res(surfaces[0].path)

    st = stations(line, step)
    if swath and swath > 0:
        off = np.linspace(-swath / 2, swath / 2, max(int(swath_n), 2))
    else:
        off = np.array([0.0])
    X = st.x[:, None] + st.nx[:, None] * off[None, :]
    Y = st.y[:, None] + st.ny[:, None] * off[None, :]

    sec = Section(name=name, line=line, crs=crs, st=st, swath=float(swath or 0.0))
    agg = np.nanmedian if stat == "median" else np.nanmean
    for s in surfaces:
        v = sample_surface(s, X, Y, crs=crs, method=method, null_values=null_values)
        n = np.isfinite(v).sum(axis=1)
        with np.errstate(all="ignore"):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                z = agg(v, axis=1) if v.shape[1] > 1 else v[:, 0]
                sd = np.nanstd(v, axis=1) if v.shape[1] > 1 else np.zeros(len(z))
        sec.z[s.name] = z
        sec.z_std[s.name] = sd
        sec.z_n[s.name] = n
        sec.filled[s.name] = np.zeros(len(z), bool)
        sec.sources[s.name] = s.path

    if order == "z":
        mean = {k: (np.nanmean(v) if np.isfinite(v).any() else -np.inf) for k, v in sec.z.items()}
        keys = sorted(sec.z, key=lambda k: mean[k], reverse=True)
        for d in (sec.z, sec.z_std, sec.z_n, sec.filled, sec.sources):
            items = {k: d[k] for k in keys}
            d.clear()
            d.update(items)
    return sec
