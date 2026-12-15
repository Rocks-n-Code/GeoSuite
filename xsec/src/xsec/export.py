"""Write sections to a GeoPackage (Z geometry) and CSV.

`feature_layers()` is backend-neutral (numpy only): it returns every output
layer as attribute dicts plus coordinate arrays. `to_geopackage()` writes them
with geopandas; the QGIS plugin writes the same layers with QgsVectorFileWriter.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .build import body_rows, cloud_point_table, contact_rows, trace_rows, unit_rows

# layer -> (geometry type, space). Map space is in the section CRS with Z;
# section space is x = distance along the section, y = elevation, no CRS.
LAYERS = {
    "lines": ("LineString", "map"),
    "labels": ("Point", "map"),
    "contacts": ("LineStringZ", "map"),
    "units": ("PolygonZ", "map"),
    "bodies": ("PolygonZ", "map"),
    "traces": ("LineStringZ", "map"),
    "cloud_points": ("PointZ", "map"),
    "section_contacts": ("LineString", "section"),
    "section_units": ("Polygon", "section"),
    "section_bodies": ("Polygon", "section"),
    "section_traces": ("LineString", "section"),
    "section_points": ("Point", "section"),
}


def feature_layers(sections, unit_kw=None, section_space=True, points=True):
    """{layer: [(attrs, coords)]}; coords is an (n, 2|3) array (a ring for
    polygons, one row for points), or for a polygon with holes a list
    [exterior, hole, ...]."""
    unit_kw = unit_kw or {}
    out = {k: [] for k in LAYERS}
    for s in sections:
        step = float(s.dist[1] - s.dist[0]) if len(s.dist) > 1 else 0.0
        out["lines"].append((dict(section=s.name, label0=s.name, label1=s.name + "'",
                                  length=float(s.path.length), swath=s.swath, step=step,
                                  slab=max([c.halfwidth for c in s.clouds], default=0.0)),
                             s.path.xy))
        out["labels"].append((dict(section=s.name, label=s.name), s.path.xy[:1]))
        out["labels"].append((dict(section=s.name, label=s.name + "'"), s.path.xy[-1:]))
        for layer, rows, mk, sk in (("contacts", contact_rows(s), "map_xyz", "sec_xy"),
                                    ("units", unit_rows(s, **unit_kw), "map_ring", "sec_ring"),
                                    ("bodies", body_rows(s), "map_ring", "sec_ring"),
                                    ("traces", trace_rows(s), "map_xyz", "sec_xy")):
            for r in rows:
                attrs = {a: v for a, v in r.items() if not isinstance(v, (np.ndarray, list))}
                mh, sh = r.get("map_holes"), r.get("sec_holes")
                out[layer].append((attrs, [r[mk]] + list(mh) if mh else r[mk]))
                if section_space:
                    out["section_" + layer].append((attrs, [r[sk]] + list(sh) if sh else r[sk]))
        if points:
            t = cloud_point_table(s)
            for i in range(len(t["d"])):
                attrs = dict(section=t["section"][i], layer=t["layer"][i], mode=t["mode"][i],
                             d=float(t["d"][i]), offset=float(t["offset"][i]), z=float(t["z"][i]))
                out["cloud_points"].append((attrs, np.array([[t["x"][i], t["y"][i], t["z"][i]]])))
                if section_space:
                    out["section_points"].append((attrs, np.array([[t["d"][i], t["z"][i]]])))
    return {k: v for k, v in out.items() if v}


def _shape(gtype, coords):
    from shapely import LineString, Point, Polygon
    if gtype.startswith("Point"):
        return Point(coords[0])
    if gtype.startswith("LineString"):
        return LineString(coords)
    if isinstance(coords, list):              # exterior + holes
        return Polygon(coords[0], coords[1:])
    return Polygon(coords)


def to_geopackage(sections, path, unit_kw=None, section_space=True, mode="w", points=True):
    """Write one or more sections to `path` (needs geopandas).

    Map-space layers (section CRS, Z geometry):
      lines         the section path with its length, swath, step and slab
      labels        A / A' points at the line ends
      contacts      LineString Z of every surface (kind = sampled / projected)
      units         Polygon Z curtains between consecutive surfaces
      bodies        Polygon Z curtains of point-cloud outlines and closed mesh cuts
      traces        LineString Z of point-cloud surface traces and open mesh cuts
      cloud_points  Point Z of every point-cloud point inside the slab (d, offset)
    Section-space layers (x = distance along section, y = elevation, no CRS):
      section_contacts, section_units, section_bodies, section_traces, section_points
    mode 'w' replaces the file; 'a' appends to existing layers.
    """
    import warnings

    import geopandas as gpd

    path = Path(path)
    if mode == "w" and path.exists():
        path.unlink()
    crs = sections[0].crs
    for layer, feats in feature_layers(sections, unit_kw, section_space, points).items():
        gtype, space = LAYERS[layer]
        rows = [dict(a, geometry=_shape(gtype, c)) for a, c in feats]
        g = gpd.GeoDataFrame(rows, geometry="geometry", crs=crs if space == "map" else None)
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=".*crs.*was not provided")
            # one write per layer; "w" adds the layer to an existing file (fiona and pyogrio)
            g.to_file(path, layer=layer, driver="GPKG", mode="w")
    return path


def end_labels(sections):
    """Points for the A / A' labels at each end of each section line."""
    import geopandas as gpd
    from shapely import Point
    rows = []
    for s in sections:
        rows.append(dict(section=s.name, label=s.name, geometry=Point(s.path.xy[0])))
        rows.append(dict(section=s.name, label=s.name + "'", geometry=Point(s.path.xy[-1])))
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=sections[0].crs)


def to_csv(sec, path):
    """Station table: dist, x, y and one column per surface (+ projected flags / swath stats)."""
    sec.to_frame().to_csv(path, index=False, float_format="%.3f")
    return path
