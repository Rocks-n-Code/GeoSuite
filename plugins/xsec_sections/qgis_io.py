"""QGIS <-> numpy: read section lines, point clouds and wells from layers;
turn the engine's feature tables into memory layers and GeoPackages."""
from __future__ import annotations

import numpy as np
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsFeatureRequest,
    QgsField,
    QgsFields,
    QgsGeometry,
    QgsLineString,
    QgsPoint,
    QgsPolygon,
    QgsProject,
    QgsRectangle,
    QgsUnitTypes,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QVariant


def letters(i):
    """0 -> A, 25 -> Z, 26 -> AA (sections are A-A', B-B', ...)."""
    s = ""
    while True:
        s = chr(65 + i % 26) + s
        i = i // 26 - 1
        if i < 0:
            return s


# ------------------------------------------------------------------ CRS

def section_crs(project, line_layer=None, raster_layers=()):
    """The working CRS: the project's when projected, else the line layer's or
    the first projected raster's."""
    cands = [project.crs()]
    if line_layer is not None:
        cands.append(line_layer.crs())
    cands += [r.crs() for r in raster_layers]
    for c in cands:
        if c.isValid() and not c.isGeographic():
            return c
    raise ValueError("Cross sections need a projected CRS. Set a projected project CRS "
                     "(Project > Properties > CRS).")


def dist_to_z_factor(crs: QgsCoordinateReferenceSystem, zunits="ft"):
    """Multiplier from map distance to elevation units (so the VE is true)."""
    target = QgsUnitTypes.DistanceFeet if zunits == "ft" else QgsUnitTypes.DistanceMeters
    try:
        return QgsUnitTypes.fromUnitToUnitFactor(crs.mapUnits(), target)
    except Exception:
        return 1.0


def crs_wkt(crs):
    return crs.toWkt(QgsCoordinateReferenceSystem.WKT_PREFERRED) if hasattr(
        QgsCoordinateReferenceSystem, "WKT_PREFERRED") else crs.toWkt()


# ---------------------------------------------------------------- lines

def geometry_paths(geom: QgsGeometry):
    """Polyline parts of a (multi)line geometry, connected parts merged, as
    (n, 2) arrays."""
    if geom is None or geom.isEmpty():
        return []
    if QgsWkbTypes.geometryType(geom.wkbType()) != QgsWkbTypes.LineGeometry:
        return []
    g = geom.mergeLines() if geom.isMultipart() else geom
    parts = g.asMultiPolyline() if g.isMultipart() else [g.asPolyline()]
    return [np.array([(p.x(), p.y()) for p in part]) for part in parts if len(part) >= 2]


def lines_from_layer(layer: QgsVectorLayer, crs, name_field="", selected_only=False):
    """[(name, (n, 2) coords in crs)] for the line features of a layer."""
    ct = QgsCoordinateTransform(layer.crs(), crs, QgsProject.instance())
    feats = layer.selectedFeatures() if selected_only else layer.getFeatures()
    out = []
    for i, f in enumerate(feats):
        g = QgsGeometry(f.geometry())
        if g.isEmpty():
            continue
        g.transform(ct)
        parts = geometry_paths(g)
        base = str(f[name_field]) if name_field and f.fieldNameIndex(name_field) >= 0 else letters(len(out))
        for k, p in enumerate(parts):
            out.append((base if len(parts) == 1 else f"{base}_{k + 1}", p))
    return out


# --------------------------------------------------------------- points

def path_rect(coords, pad):
    c = np.asarray(coords, float)
    return QgsRectangle(c[:, 0].min() - pad, c[:, 1].min() - pad,
                        c[:, 0].max() + pad, c[:, 1].max() + pad)


def read_points(layer: QgsVectorLayer, crs, rect=None, z_field="", feedback=None):
    """x, y, z arrays (section CRS) of every vertex of every feature in `rect`
    (section CRS). z is the geometry Z, or `z_field` when given."""
    req = QgsFeatureRequest()
    req.setDestinationCrs(crs, QgsProject.instance().transformContext())
    if rect is not None:
        req.setFilterRect(rect)
    zi = layer.fields().indexOf(z_field) if z_field else -1
    if zi >= 0:
        req.setSubsetOfAttributes([zi])
    else:
        req.setNoAttributes()
    xs, ys, zs = [], [], []
    for n, f in enumerate(layer.getFeatures(req)):
        if feedback is not None and n % 20000 == 0 and feedback.isCanceled():
            break
        g = f.geometry()
        if g.isEmpty():
            continue
        zval = None
        if zi >= 0:
            try:
                zval = float(f.attribute(zi))
            except (TypeError, ValueError):
                continue
        for v in g.vertices():
            xs.append(v.x())
            ys.append(v.y())
            zs.append(zval if zval is not None else (v.z() if v.is3D() else np.nan))
    return np.array(xs, float), np.array(ys, float), np.array(zs, float)


def has_z(layer: QgsVectorLayer):
    return QgsWkbTypes.hasZ(layer.wkbType())


def guess_z_field(layer: QgsVectorLayer):
    """A numeric field that looks like an elevation, for 2D point layers."""
    names = [f.name() for f in layer.fields() if f.isNumeric()]
    for want in ("z", "elev", "elevation", "z_ft", "z_m", "tvdss", "ss", "subsea", "depth_ss"):
        for n in names:
            if n.lower() == want:
                return n
    for n in names:
        if n.lower().startswith(("z", "elev")):
            return n
    return ""


def read_wells(layer: QgsVectorLayer, crs, name_field="", top_field="", base_field=""):
    ct = QgsCoordinateTransform(layer.crs(), crs, QgsProject.instance())
    out = []
    for i, f in enumerate(layer.getFeatures()):
        g = QgsGeometry(f.geometry())
        if g.isEmpty():
            continue
        g.transform(ct)
        p = g.vertexAt(0)
        w = dict(name=str(f[name_field]) if name_field else str(f.id()), x=p.x(), y=p.y())
        for key, fld in (("top", top_field), ("base", base_field)):
            if fld:
                try:
                    w[key] = float(f[fld])
                except (TypeError, ValueError):
                    pass
        out.append(w)
    return out


# --------------------------------------------------------------- output

_WKB = {
    "Point": QgsWkbTypes.Point, "PointZ": QgsWkbTypes.PointZ,
    "LineString": QgsWkbTypes.LineString, "LineStringZ": QgsWkbTypes.LineStringZ,
    "Polygon": QgsWkbTypes.Polygon, "PolygonZ": QgsWkbTypes.PolygonZ,
}


def _qvariant_type(v):
    if isinstance(v, (bool, np.bool_)):
        return QVariant.Bool
    if isinstance(v, (int, np.integer)):
        return QVariant.LongLong
    if isinstance(v, (float, np.floating)):
        return QVariant.Double
    return QVariant.String


def _py(v):
    if isinstance(v, np.generic):
        return v.item()
    return v


def make_geometry(gtype, coords):
    if isinstance(coords, list):                 # polygon: exterior + holes
        poly = QgsPolygon()
        poly.setExteriorRing(_ring(coords[0]))
        for h in coords[1:]:
            poly.addInteriorRing(_ring(h))
        return QgsGeometry(poly)
    c = np.asarray(coords, float)
    z = c.shape[1] > 2
    if gtype.startswith("Point"):
        return QgsGeometry(QgsPoint(*c[0][:3]) if z else QgsPoint(c[0][0], c[0][1]))
    line = QgsLineString(c[:, 0].tolist(), c[:, 1].tolist(), c[:, 2].tolist()) if z else \
        QgsLineString(c[:, 0].tolist(), c[:, 1].tolist())
    if gtype.startswith("LineString"):
        return QgsGeometry(line)
    poly = QgsPolygon()
    poly.setExteriorRing(line)
    return QgsGeometry(poly)


def _ring(c):
    c = np.asarray(c, float)
    if c.shape[1] > 2:
        return QgsLineString(c[:, 0].tolist(), c[:, 1].tolist(), c[:, 2].tolist())
    return QgsLineString(c[:, 0].tolist(), c[:, 1].tolist())


def memory_layer(name, gtype, crs, feats):
    """A memory layer from [(attrs, coords)]. crs None = no CRS (section space)."""
    keys = []
    types = {}
    for attrs, _ in feats:
        for k, v in attrs.items():
            if k not in types:
                keys.append(k)
                types[k] = _qvariant_type(v)
    fields = QgsFields()
    for k in keys:
        fields.append(QgsField(k, types[k]))
    uri = QgsWkbTypes.displayString(_WKB[gtype])
    if crs is not None and crs.isValid():
        uri += "?crs=" + (crs.authid() or "wkt:" + crs.toWkt())
    lyr = QgsVectorLayer(uri, name, "memory")
    pr = lyr.dataProvider()
    pr.addAttributes(fields)
    lyr.updateFields()
    out = []
    for attrs, coords in feats:
        f = QgsFeature(lyr.fields())
        f.setAttributes([_py(attrs.get(k)) for k in keys])
        f.setGeometry(make_geometry(gtype, coords))
        out.append(f)
    pr.addFeatures(out)
    lyr.updateExtents()
    return lyr


def feature_layers_to_memory(tables, layer_specs, crs, prefix=""):
    """{layer name: QgsVectorLayer} from engine.feature_layers() output."""
    out = {}
    for name, feats in tables.items():
        gtype, space = layer_specs[name]
        out[name] = memory_layer(prefix + name, gtype, crs if space == "map" else None, feats)
    return out


def write_gpkg(layers: dict, path):
    """Write memory layers into one GeoPackage (replacing the file).
    Returns {layer name: uri}."""
    import os
    target = os.path.normcase(os.path.abspath(path))
    for lyr in QgsProject.instance().mapLayers().values():
        src = lyr.source().split("|")[0]
        if src and os.path.normcase(os.path.abspath(src)) == target:
            raise IOError(f"{path} is open in the project (layer '{lyr.name()}'). Remove its layers "
                          "or choose another file.")
    final, path = path, path + ".tmp.gpkg"
    for p in (path, path + "-wal", path + "-shm"):
        if os.path.exists(p):
            os.remove(p)
    uris = {}
    ctx = QgsProject.instance().transformContext()
    for i, (name, lyr) in enumerate(layers.items()):
        opts = QgsVectorFileWriter.SaveVectorOptions()
        opts.driverName = "GPKG"
        opts.layerName = name
        opts.fileEncoding = "UTF-8"
        opts.actionOnExistingFile = (QgsVectorFileWriter.CreateOrOverwriteFile if i == 0
                                     else QgsVectorFileWriter.CreateOrOverwriteLayer)
        res = QgsVectorFileWriter.writeAsVectorFormatV3(lyr, path, ctx, opts)
        err = res[0] if isinstance(res, tuple) else res
        if err != QgsVectorFileWriter.NoError:
            msg = res[1] if isinstance(res, tuple) and len(res) > 1 else str(err)
            raise IOError(f"writing layer {name} to {path}: {msg}")
        uris[name] = f"{final}|layername={name}"
    try:
        os.replace(path, final)
    except OSError as e:
        raise IOError(f"could not replace {final} (open in another program?): {e}") from e
    return uris


def safe_name(name):
    """A section name usable in a file name."""
    import re
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(name)).strip(" ._")
    return s or "section"
