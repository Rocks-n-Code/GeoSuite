"""Processing algorithms: full cross sections (GeoPackage + figures), a point-cloud
slab along lines, and mesh cuts along lines."""
from __future__ import annotations

import os

import numpy as np
from qgis.core import (
    QgsProcessingParameterDefinition,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsFeatureSink,
    QgsField,
    QgsFields,
    QgsGeometry,
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterCrs,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource,
    QgsProcessingParameterField,
    QgsProcessingParameterFile,
    QgsProcessingParameterFileDestination,
    QgsProcessingParameterFolderDestination,
    QgsProcessingParameterMultipleLayers,
    QgsProcessingParameterNumber,
    QgsProcessingParameterString,
    QgsProject,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QCoreApplication, QVariant

from .. import qgis_io as qio
from ..config import InputItem, SectionConfig


def tr(s):
    return QCoreApplication.translate("XsecProcessing", s)


def _lines_from_source(source, crs, name_field, context, feedback):
    ct = QgsCoordinateTransform(source.sourceCrs(), crs, context.transformContext())
    out = []
    for f in source.getFeatures():
        if feedback.isCanceled():
            break
        g = QgsGeometry(f.geometry())
        if g.isEmpty():
            continue
        g.transform(ct)
        parts = qio.geometry_paths(g)
        base = str(f[name_field]) if name_field else qio.letters(len(out))
        for k, p in enumerate(parts):
            out.append((base if len(parts) == 1 else f"{base}_{k + 1}", p))
    return out


def _working_crs(source, context, rasters=()):
    for c in [context.project().crs() if context.project() else None, source.sourceCrs()] + \
             [r.crs() for r in rasters]:
        if c is not None and c.isValid() and not c.isGeographic():
            return c
    raise QgsProcessingException(tr("Cross sections need a projected CRS (project, line layer or raster)."))


class _Base(QgsProcessingAlgorithm):
    def group(self):
        return tr("Cross sections")

    def groupId(self):  # noqa: N802
        return "sections"

    def flags(self):
        # reads project layers and shares the plugin's mesh cache: run in the main thread
        return super().flags() | QgsProcessingAlgorithm.FlagNoThreading

    def createInstance(self):  # noqa: N802
        return type(self)()

    def tr(self, s):
        return tr(s)


# =========================================================================
class SectionsAlgorithm(_Base):
    LINES, NAME_FIELD, EXTEND = "LINES", "NAME_FIELD", "EXTEND"
    RASTERS, RASTER_ORDER, RASTER_Z_SCALE = "RASTERS", "RASTER_ORDER", "RASTER_Z_SCALE"
    LINE_RASTERS, LINE_Z_SCALE = "LINE_RASTERS", "LINE_Z_SCALE"
    LINE_RELIEF = "LINE_RELIEF"
    BODIES, SURFACES, SURFACE_HORIZON, CLOSE_BASE, POINT_Z_FIELD = (
        "POINT_BODIES", "POINT_SURFACES", "SURFACES_AS_HORIZONS", "CLOSE_BASE", "POINT_Z_FIELD")
    CUTS = "BODIES_CUT_HORIZONS"
    MESHES, MESH_CRS, MESH_Z_SCALE = "MESHES", "MESH_CRS", "MESH_Z_SCALE"
    STEP, SWATH, SWATH_N, SLAB = "STEP", "SWATH", "SWATH_N", "SLAB"
    PROJECT, ORDER, SMOOTH, MIN_TH, KEEP_ZERO = "PROJECT_GAPS", "ENFORCE_ORDER", "SMOOTH", "MIN_THICKNESS", "KEEP_ZERO"
    ZUNITS, VE, FIGS, STYLES = "ZUNITS", "VE", "FIGURES", "STYLES"
    OUT_GPKG, OUT_DIR, LOAD = "OUTPUT_GPKG", "OUTPUT_FOLDER", "LOAD_LAYERS"
    FIG_FORMATS = ["svg", "png", "pdf"]

    def name(self):
        return "crosssections"

    def displayName(self):  # noqa: N802
        return tr("Cross sections (rasters, point clouds, meshes)")

    def shortHelpString(self):  # noqa: N802
        return tr(
            "Samples raster horizons, point clouds and meshes along every line of a layer and writes "
            "a GeoPackage of 3D section curtains (contacts LineString Z, units and bodies Polygon Z, "
            "cloud points Point Z) plus section-space layers (distance, elevation), and optionally "
            "SVG/PNG/PDF figures.\n\n"
            "Horizons are listed top to bottom (or sorted by mean elevation). Point clouds are cut "
            "with a slab of the given half-width: 'bodies' (sonar caverns, salt shells) get outline "
            "polygons; 'surfaces' (top of caprock) get a trace line, optionally added to the horizon "
            "stack. Meshes (STL, GOCAD .ts, OBJ) are cut exactly by the section plane.\n\n"
            "Distances are in the units of the working CRS (the project CRS when projected, else the "
            "line layer's). Elevation units: the unit of the data, used for the true-scale VE.")

    def initAlgorithm(self, config=None):  # noqa: N802
        P = self.addParameter
        P(QgsProcessingParameterFeatureSource(self.LINES, tr("Section lines"),
                                              [QgsProcessing.TypeVectorLine]))
        P(QgsProcessingParameterField(self.NAME_FIELD, tr("Section name field"), parentLayerParameterName=self.LINES,
                                      optional=True))
        P(QgsProcessingParameterNumber(self.EXTEND, tr("Extend line ends by (map units)"),
                                       QgsProcessingParameterNumber.Double, 0.0, minValue=0.0))
        P(QgsProcessingParameterMultipleLayers(self.RASTERS, tr("Horizon rasters (top to bottom)"),
                                               QgsProcessing.TypeRaster, optional=True))
        P(QgsProcessingParameterEnum(self.RASTER_ORDER, tr("Horizon order"),
                                     [tr("As listed"), tr("By mean elevation")], defaultValue=1))
        P(QgsProcessingParameterNumber(self.RASTER_Z_SCALE, tr("Horizon z scale"),
                                       QgsProcessingParameterNumber.Double, 1.0))
        P(QgsProcessingParameterMultipleLayers(self.LINE_RASTERS, tr("Rasters drawn as lines only (e.g. DEM)"),
                                               QgsProcessing.TypeRaster, optional=True))
        P(QgsProcessingParameterNumber(self.LINE_Z_SCALE, tr("Line-raster z scale (e.g. 3.28084 for a metre DEM)"),
                                       QgsProcessingParameterNumber.Double, 1.0))
        p = QgsProcessingParameterNumber(self.LINE_RELIEF, tr("Line-raster relief exaggeration about the middle of "
                                                              "its range (e.g. 10 for the ground; 1 = off)"),
                                         QgsProcessingParameterNumber.Double, 1.0, minValue=0.01)
        p.setFlags(p.flags() | QgsProcessingParameterDefinition.FlagAdvanced)
        P(p)
        P(QgsProcessingParameterMultipleLayers(self.BODIES, tr("Point clouds: bodies (sonar, salt shells)"),
                                               QgsProcessing.TypeVectorPoint, optional=True))
        P(QgsProcessingParameterMultipleLayers(self.SURFACES, tr("Point clouds: surfaces (top of caprock)"),
                                               QgsProcessing.TypeVectorPoint, optional=True))
        P(QgsProcessingParameterBoolean(self.SURFACE_HORIZON, tr("Add surface traces to the horizon stack"), False))
        P(QgsProcessingParameterBoolean(self.CLOSE_BASE, tr("Close body bases (shells open at the bottom)"), False))
        P(QgsProcessingParameterBoolean(self.CUTS, tr("Point bodies cut horizons (salt)"), False))
        P(QgsProcessingParameterString(self.POINT_Z_FIELD, tr("Point elevation field (empty = geometry Z)"),
                                       "", optional=True))
        P(QgsProcessingParameterMultipleLayers(self.MESHES, tr("Mesh files (STL, GOCAD .ts, OBJ)"),
                                               QgsProcessing.TypeFile, optional=True))
        P(QgsProcessingParameterCrs(self.MESH_CRS, tr("Mesh CRS (empty = working CRS)"), optional=True))
        P(QgsProcessingParameterNumber(self.MESH_Z_SCALE, tr("Mesh z scale"),
                                       QgsProcessingParameterNumber.Double, 1.0))
        P(QgsProcessingParameterNumber(self.STEP, tr("Station step (0 = finest raster cell)"),
                                       QgsProcessingParameterNumber.Double, 0.0, minValue=0.0))
        P(QgsProcessingParameterNumber(self.SWATH, tr("Swath width (0 = none)"),
                                       QgsProcessingParameterNumber.Double, 0.0, minValue=0.0))
        P(QgsProcessingParameterNumber(self.SWATH_N, tr("Swath paths"), QgsProcessingParameterNumber.Integer, 9,
                                       minValue=2))
        P(QgsProcessingParameterNumber(self.SLAB, tr("Point slab half-width (0 = 1 % of length)"),
                                       QgsProcessingParameterNumber.Double, 0.0, minValue=0.0))
        P(QgsProcessingParameterBoolean(self.PROJECT, tr("Fill horizon gaps from neighbours"), True))
        P(QgsProcessingParameterBoolean(self.ORDER, tr("Keep stratigraphic order"), True))
        P(QgsProcessingParameterNumber(self.SMOOTH, tr("Smoothing window (0 = off)"),
                                       QgsProcessingParameterNumber.Double, 0.0, minValue=0.0))
        P(QgsProcessingParameterNumber(self.MIN_TH, tr("Min unit thickness"),
                                       QgsProcessingParameterNumber.Double, 0.0, minValue=0.0))
        P(QgsProcessingParameterBoolean(self.KEEP_ZERO, tr("Raster value 0 is data"), False))
        P(QgsProcessingParameterEnum(self.ZUNITS, tr("Elevation units"), ["ft", "m"], defaultValue=0))
        P(QgsProcessingParameterNumber(self.VE, tr("Vertical exaggeration for figures (0 = auto)"),
                                       QgsProcessingParameterNumber.Double, 5.0, minValue=0.0))
        P(QgsProcessingParameterEnum(self.FIGS, tr("Figure formats"), self.FIG_FORMATS, allowMultiple=True,
                                     defaultValue=[0, 1], optional=True))
        P(QgsProcessingParameterFile(self.STYLES, tr("Styles JSON {name: [line colour, fill colour]}"),
                                     extension="json", optional=True))
        P(QgsProcessingParameterBoolean(self.LOAD, tr("Add the map layers to the project"), True))
        P(QgsProcessingParameterFileDestination(self.OUT_GPKG, tr("Output GeoPackage"), "GeoPackage (*.gpkg)"))
        P(QgsProcessingParameterFolderDestination(self.OUT_DIR, tr("Figures folder"), optional=True))

    def processAlgorithm(self, parameters, context, feedback):  # noqa: N802
        from .. import runner
        src = self.parameterAsSource(parameters, self.LINES, context)
        if src is None:
            raise QgsProcessingException(tr("No section lines"))
        name_field = self.parameterAsString(parameters, self.NAME_FIELD, context)
        rasters = self.parameterAsLayerList(parameters, self.RASTERS, context)
        lrasters = self.parameterAsLayerList(parameters, self.LINE_RASTERS, context)
        bodies = self.parameterAsLayerList(parameters, self.BODIES, context)
        surfs = self.parameterAsLayerList(parameters, self.SURFACES, context)
        meshes = self.parameterAsFileList(parameters, self.MESHES, context) if hasattr(
            self, "parameterAsFileList") else [ly if isinstance(ly, str) else ly.source()
                                               for ly in parameters.get(self.MESHES) or []]
        mesh_crs = self.parameterAsCrs(parameters, self.MESH_CRS, context)
        crs = _working_crs(src, context, rasters + lrasters)
        lines = _lines_from_source(src, crs, name_field, context, feedback)
        if not lines:
            raise QgsProcessingException(tr("The line layer has no line features"))

        cfg = SectionConfig(extend=self.parameterAsDouble(parameters, self.EXTEND, context),
                            step=self.parameterAsDouble(parameters, self.STEP, context),
                            swath=self.parameterAsDouble(parameters, self.SWATH, context),
                            swath_n=self.parameterAsInt(parameters, self.SWATH_N, context),
                            slab=self.parameterAsDouble(parameters, self.SLAB, context),
                            order="z" if self.parameterAsEnum(parameters, self.RASTER_ORDER, context) == 1 else "given",
                            project_gaps=self.parameterAsBool(parameters, self.PROJECT, context),
                            enforce_order=self.parameterAsBool(parameters, self.ORDER, context),
                            smooth=self.parameterAsDouble(parameters, self.SMOOTH, context),
                            min_thickness=self.parameterAsDouble(parameters, self.MIN_TH, context),
                            keep_zero=self.parameterAsBool(parameters, self.KEEP_ZERO, context),
                            zunits=["ft", "m"][self.parameterAsEnum(parameters, self.ZUNITS, context)],
                            ve=self.parameterAsDouble(parameters, self.VE, context))
        layers = {}
        zs = self.parameterAsDouble(parameters, self.RASTER_Z_SCALE, context)
        lzs = self.parameterAsDouble(parameters, self.LINE_Z_SCALE, context)
        lrel = self.parameterAsDouble(parameters, self.LINE_RELIEF, context) or 1.0
        for lyr, role, scale in [(ly, "line", lzs) for ly in lrasters] + [(ly, "horizon", zs) for ly in rasters]:
            layers[lyr.id()] = lyr
            cfg.items.append(InputItem(kind="raster", name=cfg.unique_name(lyr.name()), layer_id=lyr.id(),
                                       role=role, z_scale=scale, color=cfg.next_color(),
                                       relief=lrel if role == "line" else 1.0))
        zfield = self.parameterAsString(parameters, self.POINT_Z_FIELD, context)
        close = self.parameterAsBool(parameters, self.CLOSE_BASE, context)
        cuts = self.parameterAsBool(parameters, self.CUTS, context)
        as_h = self.parameterAsBool(parameters, self.SURFACE_HORIZON, context)
        for lyr, role in [(ly, "body") for ly in bodies] + [(ly, "horizon" if as_h else "surface") for ly in surfs]:
            layers[lyr.id()] = lyr
            zf = zfield if zfield and lyr.fields().indexOf(zfield) >= 0 else (
                "" if qio.has_z(lyr) else qio.guess_z_field(lyr))
            cfg.items.append(InputItem(kind="points", name=cfg.unique_name(lyr.name()), layer_id=lyr.id(),
                                       role=role, close_base=close if role == "body" else False,
                                       cuts=cuts if role == "body" else False, z_field=zf,
                                       color=cfg.next_color()))
        mzs = self.parameterAsDouble(parameters, self.MESH_Z_SCALE, context)
        for m in meshes:
            cfg.items.append(InputItem(kind="mesh", name=cfg.unique_name(os.path.splitext(os.path.basename(m))[0]),
                                       path=m, role="cut", z_scale=mzs, fill_alpha=0.25,
                                       crs=(mesh_crs.authid() or mesh_crs.toWkt()) if mesh_crs.isValid() else "",
                                       color=cfg.next_color()))
        if not cfg.items:
            raise QgsProcessingException(tr("Give at least one raster, point layer or mesh"))

        try:
            res = runner.build(cfg, context.project() or QgsProject.instance(), feedback, layers=layers,
                               lines=lines, crs=crs)
        except runner.Cancelled:
            return {}
        except ValueError as e:
            raise QgsProcessingException(str(e))
        for m in res.messages:
            feedback.reportError(m, fatalError=False)
        for s in res.sections:
            feedback.pushInfo(runner.summary(s))

        styles_path = self.parameterAsFile(parameters, self.STYLES, context)
        if styles_path:
            from ..xsec_engine import load_styles
            res.styles.update(load_styles(styles_path))

        out = self.parameterAsFileOutput(parameters, self.OUT_GPKG, context)
        tables, specs = runner.export_tables(res, cfg)
        mem = qio.feature_layers_to_memory(tables, specs, res.crs)
        uris = qio.write_gpkg(mem, out)
        feedback.pushInfo(tr("Wrote {} ({} layers)").format(out, len(uris)))

        folder = self.parameterAsString(parameters, self.OUT_DIR, context)
        figs = [self.FIG_FORMATS[i] for i in self.parameterAsEnums(parameters, self.FIGS, context)]
        written = []
        if folder and figs:
            from matplotlib.figure import Figure
            os.makedirs(folder, exist_ok=True)
            for sec in res.sections:
                fig = Figure(figsize=(16, 8))
                ax = fig.add_subplot(111)
                runner.plot(res, sec, ax, cfg)
                for ext in figs:
                    p = os.path.join(folder, f"{qio.safe_name(sec.name)}.{ext}")
                    fig.savefig(p, dpi=200, bbox_inches="tight")
                    written.append(p)
            feedback.pushInfo(tr("Figures: ") + ", ".join(written))

        if self.parameterAsBool(parameters, self.LOAD, context):
            for name in ["units", "bodies", "contacts", "traces", "cloud_points", "lines", "labels"]:
                if name in uris and specs[name][1] == "map":
                    lyr = QgsVectorLayer(uris[name], name, "ogr")
                    if lyr.isValid():
                        context.temporaryLayerStore().addMapLayer(lyr)
                        from qgis.core import QgsProcessingContext
                        context.addLayerToLoadOnCompletion(
                            lyr.id(), QgsProcessingContext.LayerDetails(f"xsec {name}", context.project(), name))
        return {self.OUT_GPKG: out, self.OUT_DIR: folder}


# =========================================================================
class SlabPointsAlgorithm(_Base):
    INPUT, LINES, NAME_FIELD, SLAB, ZFIELD, OUTPUT = "INPUT", "LINES", "NAME_FIELD", "SLAB", "Z_FIELD", "OUTPUT"

    def name(self):
        return "slabpoints"

    def displayName(self):  # noqa: N802
        return tr("Point cloud slab along lines")

    def shortHelpString(self):  # noqa: N802
        return tr("Points within a slab of the given half-width around each section line, with their distance "
                  "along the line (d), signed offset (left +) and elevation. Works for overhanging bodies: "
                  "there is no interpolation, the points are only selected and projected.")

    def initAlgorithm(self, config=None):  # noqa: N802
        self.addParameter(QgsProcessingParameterFeatureSource(self.INPUT, tr("Point cloud"),
                                                              [QgsProcessing.TypeVectorPoint]))
        self.addParameter(QgsProcessingParameterField(self.ZFIELD, tr("Elevation field (empty = geometry Z)"),
                                                      parentLayerParameterName=self.INPUT, optional=True,
                                                      type=QgsProcessingParameterField.Numeric))
        self.addParameter(QgsProcessingParameterFeatureSource(self.LINES, tr("Section lines"),
                                                              [QgsProcessing.TypeVectorLine]))
        self.addParameter(QgsProcessingParameterField(self.NAME_FIELD, tr("Section name field"),
                                                      parentLayerParameterName=self.LINES, optional=True))
        self.addParameter(QgsProcessingParameterNumber(self.SLAB, tr("Slab half-width (line CRS units)"),
                                                       QgsProcessingParameterNumber.Double, 50.0, minValue=0.0))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, tr("Slab points"),
                                                            QgsProcessing.TypeVectorPoint))

    def processAlgorithm(self, parameters, context, feedback):  # noqa: N802
        from ..xsec_engine.clouds import select_slab
        from ..xsec_engine.geom import Polyline
        pts = self.parameterAsSource(parameters, self.INPUT, context)
        src = self.parameterAsSource(parameters, self.LINES, context)
        crs = src.sourceCrs()
        if not crs.isValid() or crs.isGeographic():
            raise QgsProcessingException(tr("The line layer needs a projected CRS"))
        lines = _lines_from_source(src, crs, self.parameterAsString(parameters, self.NAME_FIELD, context),
                                   context, feedback)
        hw = self.parameterAsDouble(parameters, self.SLAB, context)
        zf = self.parameterAsString(parameters, self.ZFIELD, context)
        fields = QgsFields()
        for n, t in (("section", QVariant.String), ("d", QVariant.Double), ("offset", QVariant.Double),
                     ("z", QVariant.Double), ("src_fid", QVariant.LongLong)):
            fields.append(QgsField(n, t))
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, fields, QgsWkbTypes.PointZ, crs)
        if sink is None:
            raise QgsProcessingException(self.invalidSinkError(parameters, self.OUTPUT))
        ct = QgsCoordinateTransform(pts.sourceCrs(), crs, context.transformContext())
        xs, ys, zs, ids = [], [], [], []
        zi = pts.fields().indexOf(zf) if zf else -1
        for f in pts.getFeatures():
            if feedback.isCanceled():
                return {}
            g = QgsGeometry(f.geometry())
            if g.isEmpty():
                continue
            g.transform(ct)
            for v in g.vertices():
                xs.append(v.x())
                ys.append(v.y())
                if zi >= 0:
                    try:
                        zs.append(float(f.attribute(zi)))
                    except (TypeError, ValueError):
                        zs.append(np.nan)
                else:
                    zs.append(v.z() if v.is3D() else np.nan)
                ids.append(f.id())
        x, y, z = np.array(xs), np.array(ys), np.array(zs)
        from qgis.core import QgsPoint
        for i, (name, c) in enumerate(lines):
            idx, d, off = select_slab(Polyline(c), x, y, hw)
            for j, dd, oo in zip(idx, d, off):
                ft = QgsFeature(fields)
                ft.setGeometry(QgsGeometry(QgsPoint(float(x[j]), float(y[j]), float(z[j]))))
                ft.setAttributes([name, float(dd), float(oo), float(z[j]), int(ids[j])])
                sink.addFeature(ft, QgsFeatureSink.FastInsert)
            feedback.pushInfo(f"{name}: {len(idx)} points")
            feedback.setProgress(100.0 * (i + 1) / len(lines))
        return {self.OUTPUT: dest}


# =========================================================================
class MeshCutAlgorithm(_Base):
    MESH, MESH_CRS, ZSCALE, LINES, NAME_FIELD, OUTPUT = "MESH", "MESH_CRS", "Z_SCALE", "LINES", "NAME_FIELD", "OUTPUT"

    def name(self):
        return "meshcut"

    def displayName(self):  # noqa: N802
        return tr("Cut mesh along lines")

    def shortHelpString(self):  # noqa: N802
        return tr("Cuts a triangle mesh (STL, GOCAD TSurf .ts, OBJ) by the vertical plane of each section line. "
                  "Output: LineString Z of the cut in map coordinates; closed = 1 where the cut is a closed "
                  "outline (a watertight cavern), with its section-plane area.")

    def initAlgorithm(self, config=None):  # noqa: N802
        self.addParameter(QgsProcessingParameterFile(self.MESH, tr("Mesh file"),
                                                     fileFilter="Meshes (*.stl *.ts *.obj)"))
        self.addParameter(QgsProcessingParameterCrs(self.MESH_CRS, tr("Mesh CRS (empty = line CRS)"),
                                                    optional=True))
        self.addParameter(QgsProcessingParameterNumber(self.ZSCALE, tr("Mesh z scale"),
                                                       QgsProcessingParameterNumber.Double, 1.0))
        self.addParameter(QgsProcessingParameterFeatureSource(self.LINES, tr("Section lines"),
                                                              [QgsProcessing.TypeVectorLine]))
        self.addParameter(QgsProcessingParameterField(self.NAME_FIELD, tr("Section name field"),
                                                      parentLayerParameterName=self.LINES, optional=True))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, tr("Mesh cuts"),
                                                            QgsProcessing.TypeVectorLine))

    def processAlgorithm(self, parameters, context, feedback):  # noqa: N802
        from ..xsec_engine import cut_mesh, read_mesh, transform_mesh
        from ..xsec_engine.geom import Polyline, ring_area
        path = self.parameterAsFile(parameters, self.MESH, context)
        src = self.parameterAsSource(parameters, self.LINES, context)
        crs = src.sourceCrs()
        if not crs.isValid() or crs.isGeographic():
            raise QgsProcessingException(tr("The line layer needs a projected CRS"))
        mcrs = self.parameterAsCrs(parameters, self.MESH_CRS, context)
        zs = self.parameterAsDouble(parameters, self.ZSCALE, context)
        feedback.pushInfo(tr("Reading ") + path)
        mesh = read_mesh(path)
        feedback.pushInfo(f"{len(mesh.V)} vertices, {len(mesh.F)} triangles")
        if mcrs.isValid() and mcrs != crs:
            mesh = transform_mesh(mesh, qio.crs_wkt(mcrs), qio.crs_wkt(crs), zs)
        else:
            mesh = transform_mesh(mesh, None, None, zs)
        lines = _lines_from_source(src, crs, self.parameterAsString(parameters, self.NAME_FIELD, context),
                                   context, feedback)
        fields = QgsFields()
        for n, t in (("section", QVariant.String), ("part", QVariant.Int), ("closed", QVariant.Int),
                     ("d0", QVariant.Double), ("d1", QVariant.Double), ("zmin", QVariant.Double),
                     ("zmax", QVariant.Double), ("area", QVariant.Double)):
            fields.append(QgsField(n, t))
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, fields, QgsWkbTypes.LineStringZ, crs)
        if sink is None:
            raise QgsProcessingException(self.invalidSinkError(parameters, self.OUTPUT))
        for i, (name, c) in enumerate(lines):
            pl = Polyline(c)
            cut = cut_mesh(pl, mesh, name=name)
            for part, (pc, closed) in enumerate(zip(cut.pieces, cut.closed), 1):
                xyz = pl.to_map(pc[:, 0], pc[:, 1])
                ft = QgsFeature(fields)
                ft.setGeometry(qio.make_geometry("LineStringZ", xyz))
                ft.setAttributes([name, part, int(closed), float(pc[:, 0].min()), float(pc[:, 0].max()),
                                  float(pc[:, 1].min()), float(pc[:, 1].max()),
                                  float(abs(ring_area(pc))) if closed else None])
                sink.addFeature(ft, QgsFeatureSink.FastInsert)
            feedback.pushInfo(f"{name}: {len(cut)} cut line(s), {sum(cut.closed)} closed")
            feedback.setProgress(100.0 * (i + 1) / len(lines))
        return {self.OUTPUT: dest}


# =========================================================================
class DemoDataAlgorithm(_Base):
    FOLDER, LOAD = "FOLDER", "LOAD"

    def name(self):
        return "demodata"

    def displayName(self):  # noqa: N802
        return tr("Create salt-dome demo data")

    def shortHelpString(self):  # noqa: N802
        return tr("Writes a small synthetic salt-dome project to try the plugin: a DEM and five horizon "
                  "GeoTIFFs (uplifted and pierced by the salt), a top-of-salt point shell with an "
                  "overhang (open at the base: use 'close base'), top-of-caprock points, the sonar shots "
                  "of one cavern, an STL of a second cavern, section lines A and B, and wells. "
                  "EPSG:26915 (metres), elevations in feet.")

    def initAlgorithm(self, config=None):  # noqa: N802
        self.addParameter(QgsProcessingParameterFolderDestination(self.FOLDER, tr("Output folder")))
        self.addParameter(QgsProcessingParameterBoolean(self.LOAD, tr("Add the layers to the project"), True))
        from qgis.core import QgsProcessingOutputFile
        self.addOutput(QgsProcessingOutputFile("STL", tr("Cavern mesh (STL)")))
        self.addOutput(QgsProcessingOutputFile("GPKG", tr("Demo GeoPackage")))

    def processAlgorithm(self, parameters, context, feedback):  # noqa: N802
        from qgis.core import QgsProcessingContext, QgsRasterLayer
        from ..xsec_engine.synthetic import salt_dome_scene
        folder = self.parameterAsString(parameters, self.FOLDER, context)
        sc = salt_dome_scene(folder)
        crs = QgsCoordinateReferenceSystem(sc["crs"])
        vec = {}
        for name, P in sc["points"].items():
            vec[name] = [(dict(z=float(p[2])), np.array([p])) for p in P]
        lines = {"section_lines": [(dict(name=n), np.asarray(c)) for n, c in sc["lines"].items()]}
        wells = {"wells": [(dict(name=w["name"], top=w["top"], base=w["base"]),
                            np.array([[w["x"], w["y"]]])) for w in sc["wells"]]}
        specs = {k: ("PointZ", "map") for k in vec}
        specs.update(section_lines=("LineString", "map"), wells=("Point", "map"))
        mem = qio.feature_layers_to_memory({**vec, **lines, **wells}, specs, crs)
        gpkg = os.path.join(folder, "salt_dome_demo.gpkg")
        uris = qio.write_gpkg(mem, gpkg)
        feedback.pushInfo(tr("Wrote ") + gpkg)
        if self.parameterAsBool(parameters, self.LOAD, context):
            for path in sc["rasters"]:
                lyr = QgsRasterLayer(path, os.path.splitext(os.path.basename(path))[0].replace("_202601", ""))
                context.temporaryLayerStore().addMapLayer(lyr)
                context.addLayerToLoadOnCompletion(
                    lyr.id(), QgsProcessingContext.LayerDetails(lyr.name(), context.project(), lyr.name()))
            for name, uri in uris.items():
                lyr = QgsVectorLayer(uri, name, "ogr")
                context.temporaryLayerStore().addMapLayer(lyr)
                context.addLayerToLoadOnCompletion(
                    lyr.id(), QgsProcessingContext.LayerDetails(name, context.project(), name))
        return {self.FOLDER: folder, "STL": sc["stl"], "GPKG": gpkg}
