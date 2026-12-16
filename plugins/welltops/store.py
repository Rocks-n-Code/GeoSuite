"""The tops GeoPackage (see SCHEMA.md at the suite root): read and write with
OGR, so it works inside QGIS and in plain GDAL Python.

Layers:
  tops       Point Z   one row per (api10, top); z = elevation (ft)
  top_defs   table     top names, colours, stratigraphic order
  wells      Point     wells used in sections: KB, log image choice
  xsections  LineString  saved sections (well order)
  welltops_meta table  key/value (schema version, units)
"""
from __future__ import annotations

import os

from osgeo import ogr, osr

from .core.tops import Pick, TopDef, Well

ogr.UseExceptions()
osr.UseExceptions()
SCHEMA_VERSION = "1"

F = ogr.OFTString
R = ogr.OFTReal
INT = ogr.OFTInteger

FIELDS = {
    "tops": [("api10", F), ("api", F), ("well_name", F), ("top", F), ("md_ft", R), ("tvd_ft", R),
             ("kb_ft", R), ("kb_ref", F), ("kb_source", F), ("elev_ft", R), ("x", R), ("y", R),
             ("lon", R), ("lat", R), ("source", F), ("interpreter", F), ("picked_at", F),
             ("quality", INT), ("comment", F), ("log_image", F), ("log_section", INT)],
    "top_defs": [("name", F), ("color", F), ("ord", INT), ("kind", F), ("description", F), ("width", R)],
    "wells": [("api10", F), ("api", F), ("name", F), ("x", R), ("y", R), ("lon", R), ("lat", R),
              ("kb_ft", R), ("kb_ref", F), ("kb_source", F), ("td_ft", R), ("log_image", F),
              ("log_section", INT), ("las_path", F), ("status", F), ("status_by", F), ("status_at", F)],
    "xsections": [("name", F), ("apis", F), ("datum", F), ("created", F), ("projected", INT)],
    "welltops_meta": [("key", F), ("value", F)],
}
GEOM = {"tops": ogr.wkbPoint25D, "wells": ogr.wkbPoint, "xsections": ogr.wkbLineString,
        "top_defs": ogr.wkbNone, "welltops_meta": ogr.wkbNone}


def _srs(crs_wkt_or_auth: str):
    s = osr.SpatialReference()
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    if crs_wkt_or_auth.upper().startswith("EPSG:"):
        s.ImportFromEPSG(int(crs_wkt_or_auth.split(":")[1]))
    else:
        s.ImportFromWkt(crs_wkt_or_auth)
    return s


def _get(f, k, default=None):
    i = f.GetFieldIndex(k)
    if i < 0 or not f.IsFieldSetAndNotNull(i):
        return default
    return f.GetField(i)


def _set(f, k, v):
    if v is None or v == "" and f.GetFieldDefnRef(f.GetFieldIndex(k)).GetType() != F:
        f.SetFieldNull(k)
    else:
        f.SetField(k, v)


class TopsStore:
    def __init__(self, path: str):
        self.path = path
        self.ds = ogr.Open(path, 1)
        if self.ds is None:
            raise IOError(f"can't open {path}")
        self._check()

    # ------------------------------------------------------------ create
    @classmethod
    def create(cls, path: str, crs: str, defs: list[TopDef] = ()) -> "TopsStore":
        """crs: 'EPSG:xxxx' or WKT. Fails when the file exists."""
        if os.path.exists(path):
            raise FileExistsError(path)
        drv = ogr.GetDriverByName("GPKG")
        ds = drv.CreateDataSource(path)
        srs = _srs(crs)
        for name, fields in FIELDS.items():
            lyr = ds.CreateLayer(name, srs if GEOM[name] != ogr.wkbNone else None, GEOM[name],
                                 options=["SPATIAL_INDEX=YES"] if GEOM[name] != ogr.wkbNone else [])
            for fn, ft in fields:
                lyr.CreateField(ogr.FieldDefn(fn, ft))
        meta = ds.GetLayerByName("welltops_meta")
        for k, v in (("schema", SCHEMA_VERSION), ("z_units", "ft"), ("depth_units", "ft"),
                     ("depth_reference", "kb"), ("app", "Well Tops QGIS plugin")):
            f = ogr.Feature(meta.GetLayerDefn())
            f.SetField("key", k)
            f.SetField("value", v)
            meta.CreateFeature(f)
        for i, d in enumerate(defs):
            cls._write_def(ds.GetLayerByName("top_defs"), d, i)
        ds.ExecuteSQL("CREATE UNIQUE INDEX IF NOT EXISTS tops_api_top ON tops(api10, top)")
        ds.ExecuteSQL("CREATE UNIQUE INDEX IF NOT EXISTS wells_api ON wells(api10)")
        ds = None
        return cls(path)

    def _check(self):
        for name, fields in FIELDS.items():
            lyr = self.ds.GetLayerByName(name)
            if lyr is None:
                srs = self.srs()
                lyr = self.ds.CreateLayer(name, srs if GEOM[name] != ogr.wkbNone else None, GEOM[name])
            have = {lyr.GetLayerDefn().GetFieldDefn(i).GetName()
                    for i in range(lyr.GetLayerDefn().GetFieldCount())}
            for fn, ft in fields:
                if fn not in have:
                    lyr.CreateField(ogr.FieldDefn(fn, ft))

    def close(self):
        self.ds = None

    def srs(self):
        return self.ds.GetLayerByName("tops").GetSpatialRef()

    def crs_wkt(self) -> str:
        s = self.srs()
        return s.ExportToWkt() if s is not None else ""

    def crs_authid(self) -> str:
        s = self.srs()
        if s is None:
            return ""
        a, c = s.GetAuthorityName(None), s.GetAuthorityCode(None)
        return f"{a}:{c}" if a and c else ""

    # -------------------------------------------------------------- defs
    @staticmethod
    def _write_def(lyr, d: TopDef, order: int):
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("name", d.name)
        f.SetField("color", d.color)
        f.SetField("ord", order)
        f.SetField("kind", d.kind)
        f.SetField("description", d.description)
        f.SetField("width", float(d.width))
        lyr.CreateFeature(f)

    def defs(self) -> list[TopDef]:
        lyr = self.ds.GetLayerByName("top_defs")
        out = []
        lyr.ResetReading()
        for f in lyr:
            out.append(TopDef(name=_get(f, "name", ""), color=_get(f, "color", "#d62728"),
                              order=_get(f, "ord", 0), kind=_get(f, "kind", "top") or "top",
                              description=_get(f, "description", "") or "", width=_get(f, "width", 2.0) or 2.0))
        out.sort(key=lambda d: d.order)
        return out

    def save_defs(self, defs: list[TopDef]):
        lyr = self.ds.GetLayerByName("top_defs")
        self.ds.StartTransaction()
        lyr.ResetReading()
        for fid in [f.GetFID() for f in lyr]:
            lyr.DeleteFeature(fid)
        for i, d in enumerate(defs):
            self._write_def(lyr, d, i)
        self.ds.CommitTransaction()

    def rename_top(self, old: str, new: str):
        lyr = self.ds.GetLayerByName("tops")
        lyr.SetAttributeFilter(f"top = {_q(old)}")
        feats = list(lyr)
        lyr.SetAttributeFilter(None)
        for f in feats:
            f.SetField("top", new)
            lyr.SetFeature(f)

    def delete_top_picks(self, name: str):
        self._delete_where("tops", f"top = {_q(name)}")

    # ------------------------------------------------------------- picks
    def picks(self) -> list[Pick]:
        lyr = self.ds.GetLayerByName("tops")
        lyr.ResetReading()
        out = []
        for f in lyr:
            out.append(Pick(api10=_get(f, "api10", ""), top=_get(f, "top", ""), md=_get(f, "md_ft", 0.0),
                            source=_get(f, "source", "pick") or "pick", interpreter=_get(f, "interpreter", "") or "",
                            picked_at=_get(f, "picked_at", "") or "", quality=_get(f, "quality", 0) or 0,
                            comment=_get(f, "comment", "") or "", log_image=_get(f, "log_image", "") or "",
                            log_section=_get(f, "log_section", -1), fid=f.GetFID()))
        return out

    def _delete_where(self, layer: str, where: str):
        """Delete the features of a layer that match an attribute filter."""
        lyr = self.ds.GetLayerByName(layer)
        lyr.SetAttributeFilter(where)
        fids = [f.GetFID() for f in lyr]
        lyr.SetAttributeFilter(None)
        for fid in fids:
            lyr.DeleteFeature(fid)

    def _find(self, layer: str, where: str):
        lyr = self.ds.GetLayerByName(layer)
        lyr.SetAttributeFilter(where)
        lyr.ResetReading()
        f = lyr.GetNextFeature()
        lyr.SetAttributeFilter(None)
        return lyr, f

    def save_pick(self, p: Pick, w: Well):
        """Insert or update the pick of (api10, top)."""
        lyr, f = self._find("tops", f"api10 = {_q(p.api10)} AND top = {_q(p.top)}")
        new = f is None
        if new:
            f = ogr.Feature(lyr.GetLayerDefn())
        elev = w.elevation(p.md)
        vals = dict(api10=p.api10, api=w.api, well_name=w.name, top=p.top, md_ft=float(p.md),
                    tvd_ft=float(p.md), kb_ft=w.kb, kb_ref=w.kb_ref, kb_source=w.kb_source, elev_ft=elev,
                    x=w.x, y=w.y, lon=w.lon, lat=w.lat, source=p.source, interpreter=p.interpreter,
                    picked_at=p.picked_at, quality=int(p.quality), comment=p.comment,
                    log_image=p.log_image, log_section=int(p.log_section))
        for k, v in vals.items():
            _set(f, k, v)
        g = ogr.Geometry(ogr.wkbPoint25D)
        g.AddPoint(float(w.x), float(w.y), float(elev) if elev is not None else 0.0)
        f.SetGeometry(g)
        if new:
            lyr.CreateFeature(f)
        else:
            lyr.SetFeature(f)
        p.fid = f.GetFID()
        return p

    def delete_pick(self, api10: str, top: str):
        self._delete_where("tops", f"api10 = {_q(api10)} AND top = {_q(top)}")

    def update_well_picks(self, w: Well):
        """Recompute kb/elevation/xy of all picks of a well (after a KB change)."""
        lyr = self.ds.GetLayerByName("tops")
        lyr.SetAttributeFilter(f"api10 = {_q(w.api10)}")
        lyr.ResetReading()
        feats = list(lyr)
        lyr.SetAttributeFilter(None)
        for f in feats:
            md = _get(f, "md_ft", 0.0)
            elev = w.elevation(md)
            for k, v in dict(kb_ft=w.kb, kb_ref=w.kb_ref, kb_source=w.kb_source, elev_ft=elev,
                             x=w.x, y=w.y, lon=w.lon, lat=w.lat, api=w.api, well_name=w.name).items():
                _set(f, k, v)
            g = ogr.Geometry(ogr.wkbPoint25D)
            g.AddPoint(float(w.x), float(w.y), float(elev) if elev is not None else 0.0)
            f.SetGeometry(g)
            lyr.SetFeature(f)

    # ------------------------------------------------------------- wells
    def wells(self) -> dict[str, Well]:
        lyr = self.ds.GetLayerByName("wells")
        lyr.ResetReading()
        out = {}
        for f in lyr:
            w = Well(api10=_get(f, "api10", ""), api=_get(f, "api", "") or "", name=_get(f, "name", "") or "",
                     x=_get(f, "x", 0.0), y=_get(f, "y", 0.0), lon=_get(f, "lon"), lat=_get(f, "lat"),
                     kb=_get(f, "kb_ft"), kb_ref=_get(f, "kb_ref", "") or "",
                     kb_source=_get(f, "kb_source", "") or "", td=_get(f, "td_ft"),
                     log_image=_get(f, "log_image", "") or "", log_section=_get(f, "log_section", -1),
                     las_path=_get(f, "las_path", "") or "", status=_get(f, "status", "") or "",
                     status_by=_get(f, "status_by", "") or "", status_at=_get(f, "status_at", "") or "")
            out[w.api10] = w
        return out

    def save_well(self, w: Well):
        lyr, f = self._find("wells", f"api10 = {_q(w.api10)}")
        new = f is None
        if new:
            f = ogr.Feature(lyr.GetLayerDefn())
        for k, v in dict(api10=w.api10, api=w.api, name=w.name, x=w.x, y=w.y, lon=w.lon, lat=w.lat,
                         kb_ft=w.kb, kb_ref=w.kb_ref, kb_source=w.kb_source, td_ft=w.td,
                         log_image=w.log_image, log_section=int(w.log_section), las_path=w.las_path,
                         status=w.status, status_by=w.status_by, status_at=w.status_at).items():
            _set(f, k, v)
        g = ogr.Geometry(ogr.wkbPoint)
        g.AddPoint_2D(float(w.x), float(w.y))
        f.SetGeometry(g)
        if new:
            lyr.CreateFeature(f)
        else:
            lyr.SetFeature(f)

    # --------------------------------------------------------- sections
    def sections(self) -> dict[str, tuple[list[str], str]]:
        lyr = self.ds.GetLayerByName("xsections")
        lyr.ResetReading()
        return {(_get(f, "name", "") or ""): ([a for a in (_get(f, "apis", "") or "").split(",") if a],
                                              _get(f, "datum", "subsea") or "subsea") for f in lyr}

    def section_line(self, name: str):
        """((x0, y0), (x1, y1)) of a section saved as projected onto a line, else None."""
        lyr, f = self._find("xsections", f"name = {_q(name)}")
        if f is None or not _get(f, "projected", 0):
            return None
        g = f.GetGeometryRef()
        if g is None or g.GetPointCount() < 2:
            return None
        return (g.GetX(0), g.GetY(0)), (g.GetX(1), g.GetY(1))

    def save_section(self, name: str, wells: list[Well], datum: str, created: str = "", line=None):
        """line: ((x0, y0), (x1, y1)) when the wells are projected onto a line."""
        lyr, f = self._find("xsections", f"name = {_q(name)}")
        new = f is None
        if new:
            f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField("name", name)
        f.SetField("apis", ",".join(w.api10 for w in wells))
        f.SetField("datum", datum)
        f.SetField("created", created)
        f.SetField("projected", 1 if line else 0)
        if line:
            g = ogr.Geometry(ogr.wkbLineString)
            for x, y in line:
                g.AddPoint_2D(float(x), float(y))
            f.SetGeometry(g)
        elif len(wells) >= 2:
            g = ogr.Geometry(ogr.wkbLineString)
            for w in wells:
                g.AddPoint_2D(float(w.x), float(w.y))
            f.SetGeometry(g)
        if new:
            lyr.CreateFeature(f)
        else:
            lyr.SetFeature(f)

    def delete_section(self, name: str):
        self._delete_where("xsections", f"name = {_q(name)}")


def _q(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"
