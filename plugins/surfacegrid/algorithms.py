"""Processing algorithms of Surface Grid."""
from __future__ import annotations

import os
import re

import numpy as np
from qgis.core import (QgsCoordinateTransform, QgsFeatureRequest,
                       QgsProcessing, QgsProcessingAlgorithm, QgsProcessingContext, QgsProcessingException,
                       QgsProcessingParameterBoolean, QgsProcessingParameterCrs, QgsProcessingParameterDistance,
                       QgsProcessingParameterEnum, QgsProcessingParameterExpression, QgsProcessingParameterExtent,
                       QgsProcessingParameterFeatureSource, QgsProcessingParameterField,
                       QgsProcessingParameterFileDestination, QgsProcessingParameterFolderDestination,
                       QgsProcessingParameterNumber, QgsProcessingParameterRasterDestination,
                       QgsProcessingParameterString, QgsProcessingParameterDefinition, QgsProject,
                       QgsExpression)
from qgis.PyQt.QtCore import QCoreApplication

from .core import geotiff
from .core import gridding as g

METHOD_KEYS = list(g.METHODS)
MASKS = ["none", "hull", "distance"]
MASK_NAMES = ["None", "Convex hull of the points (+ margin)", "Within a distance of a point"]


def tr(s):
    return QCoreApplication.translate("SurfaceGrid", s)


def safe_name(s: str) -> str:
    return re.sub(r"[^\w\-]+", "_", s).strip("_") or "surface"


class _Base(QgsProcessingAlgorithm):
    def tr(self, s):
        return tr(s)

    def createInstance(self):  # noqa: N802
        return type(self)()

    def group(self):
        return ""

    def groupId(self):  # noqa: N802
        return ""

    # ------------------------------------------------- shared parameters
    def _method_params(self, default_method="tin"):
        self.addParameter(QgsProcessingParameterEnum(
            "METHOD", tr("Method"), options=[g.METHODS[k] for k in METHOD_KEYS],
            defaultValue=METHOD_KEYS.index(default_method)))
        self.addParameter(QgsProcessingParameterDistance(
            "CELL", tr("Cell size (0 = about 250 cells across)"), defaultValue=0.0, parentParameterName="INPUT",
            minValue=0.0))
        self.addParameter(QgsProcessingParameterExtent("EXTENT", tr("Extent (default: the points)"),
                                                       optional=True))
        self.addParameter(QgsProcessingParameterDistance(
            "MARGIN", tr("Margin around the points"), defaultValue=0.0, parentParameterName="INPUT", minValue=0.0))
        self.addParameter(QgsProcessingParameterEnum("MASK", tr("Mask"), options=MASK_NAMES, defaultValue=1))
        self.addParameter(QgsProcessingParameterDistance(
            "MASK_DIST", tr("Mask distance (0 = margin for the hull, 2 x mean spacing for distance)"),
            defaultValue=0.0, parentParameterName="INPUT", minValue=0.0))
        adv = [
            QgsProcessingParameterEnum("MODEL", tr("Variogram model (kriging, GeoStatsPy)"),
                                       options=list(g.VARIOGRAM_MODELS), defaultValue=0),
            QgsProcessingParameterNumber("NUGGET", tr("Nugget (blank = fit)"), QgsProcessingParameterNumber.Double,
                                         optional=True, minValue=0.0),
            QgsProcessingParameterNumber("SILL", tr("Sill (blank = fit)"), QgsProcessingParameterNumber.Double,
                                         optional=True, minValue=0.0),
            QgsProcessingParameterNumber("RANGE", tr("Range (blank = fit)"), QgsProcessingParameterNumber.Double,
                                         optional=True, minValue=0.0),
            QgsProcessingParameterNumber("NEIGHBORS", tr("Neighbours (kriging, IDW)"),
                                         QgsProcessingParameterNumber.Integer, defaultValue=16, minValue=2),
            QgsProcessingParameterNumber("POWER", tr("IDW power"), QgsProcessingParameterNumber.Double,
                                         defaultValue=2.0, minValue=0.1),
            QgsProcessingParameterNumber("SMOOTHING", tr("Thin-plate spline smoothing"),
                                         QgsProcessingParameterNumber.Double, defaultValue=0.0, minValue=0.0),
            QgsProcessingParameterNumber("NSIM", tr("Realisations (sgsim)"), QgsProcessingParameterNumber.Integer,
                                         defaultValue=10, minValue=1),
            QgsProcessingParameterBoolean("CROSSVAL", tr("Report leave-one-out cross-validation"), defaultValue=True),
        ]
        for p in adv:
            p.setFlags(p.flags() | QgsProcessingParameterDefinition.FlagAdvanced)
            self.addParameter(p)

    def _opts(self, params, context):
        o = dict(method=METHOD_KEYS[self.parameterAsEnum(params, "METHOD", context)],
                 model=g.VARIOGRAM_MODELS[self.parameterAsEnum(params, "MODEL", context)],
                 neighbors=self.parameterAsInt(params, "NEIGHBORS", context),
                 power=self.parameterAsDouble(params, "POWER", context),
                 smoothing=self.parameterAsDouble(params, "SMOOTHING", context),
                 nsim=self.parameterAsInt(params, "NSIM", context))
        for k in ("NUGGET", "SILL", "RANGE"):
            v = params.get(k)
            o[k.lower() if k != "RANGE" else "rng"] = None if v in (None, "") else \
                self.parameterAsDouble(params, k, context)
        return o

    # -------------------------------------------------------- points
    def _points(self, source, value_field, use_z, expression, context, feedback, target_crs=None):
        crs = target_crs if target_crs is not None and target_crs.isValid() else source.sourceCrs()
        if crs.isGeographic():
            raise QgsProcessingException(tr(
                "The points are in a geographic CRS ({}). Choose a projected output CRS (UTM, State Plane...): "
                "cells must be in metres or feet.").format(crs.authid()))
        ct = QgsCoordinateTransform(source.sourceCrs(), crs, context.transformContext())
        req = QgsFeatureRequest()
        if expression:
            req.setFilterExpression(expression)
            req.setExpressionContext(context.expressionContext())
        xs, ys, zs = [], [], []
        for f in source.getFeatures(req):
            geom = f.geometry()
            if geom is None or geom.isEmpty():
                continue
            if use_z:
                p = geom.constGet()
                try:
                    z = p.z()
                except AttributeError:
                    continue
            else:
                z = f[value_field]
                try:
                    z = float(z)
                except (TypeError, ValueError):
                    continue
            if z != z:
                continue
            pt = ct.transform(geom.centroid().asPoint()) if not geom.isMultipart() else ct.transform(
                geom.centroid().asPoint())
            xs.append(pt.x())
            ys.append(pt.y())
            zs.append(z)
        return np.array(xs), np.array(ys), np.array(zs), crs

    def _grid_for(self, x, y, params, context, crs):
        cell = self.parameterAsDouble(params, "CELL", context)
        margin = self.parameterAsDouble(params, "MARGIN", context)
        extent = None
        if params.get("EXTENT"):
            r = self.parameterAsExtent(params, "EXTENT", context, crs)
            if not r.isEmpty():
                extent = (r.xMinimum(), r.yMinimum(), r.xMaximum(), r.yMaximum())
        if cell <= 0:
            if extent:
                span = max(extent[2] - extent[0], extent[3] - extent[1])
            else:
                span = max(np.ptp(x), np.ptp(y)) + 2 * margin
            cell = _nice(span / 250.0)
        return g.Grid.around(x, y, cell, margin, extent)

    def _mask(self, res, x, y, params, context):
        kind = MASKS[self.parameterAsEnum(params, "MASK", context)]
        d = self.parameterAsDouble(params, "MASK_DIST", context)
        if kind == "hull":
            m = g.hull_mask(x, y, res.grid, d or self.parameterAsDouble(params, "MARGIN", context))
        elif kind == "distance":
            if d <= 0:
                area = max(np.ptp(x) * np.ptp(y), 1.0)
                d = 2.0 * np.sqrt(area / max(len(x), 1))
            m = g.distance_mask(x, y, res.grid, d)
        else:
            return
        res.z[~m] = np.nan
        if res.variance is not None:
            res.variance[~m] = np.nan

    def _run_one(self, x, y, z, params, context, feedback, crs, out, out_var=None, label="", grid=None):
        o = self._opts(params, context)
        grid = grid or self._grid_for(x, y, params, context, crs)
        feedback.pushInfo(tr("{}: {} points, {} x {} cells of {:g}, {}").format(
            label or os.path.basename(out), len(z), grid.nx, grid.ny, grid.cell, g.METHODS[o["method"]]))
        if grid.nx * grid.ny > 25_000_000:
            raise QgsProcessingException(tr("Grid too large ({} x {}); use a bigger cell").format(grid.nx, grid.ny))
        try:
            res = g.grid_points(x, y, z, grid, o["method"], o["model"], o["nugget"], o["sill"], o["rng"],
                                o["neighbors"], o["power"], o["smoothing"], o["nsim"])
        except (ValueError, RuntimeError) as e:
            raise QgsProcessingException(str(e))
        if res.notes:
            feedback.pushInfo("  " + res.notes)
        self._mask(res, x, y, params, context)
        if self.parameterAsBool(params, "CROSSVAL", context) and not o["method"].startswith("gsp"):
            try:
                cv, _ = g.cross_validate(x, y, z, o["method"], model=o["model"], neighbors=o["neighbors"],
                                         power=o["power"], smoothing=o["smoothing"])
                feedback.pushInfo("  " + g.cv_summary(cv))
            except Exception as e:  # noqa: BLE001
                feedback.reportError(f"cross-validation: {e}", False)
        geotiff.write(out, res.z, grid.geotransform, crs.toWkt(), description=label)
        if out_var and res.variance is not None:
            geotiff.write(out_var, res.variance, grid.geotransform, crs.toWkt(),
                          description=f"{label} variance", units="")
        return res


def _nice(v):
    if v <= 0:
        return 1.0
    e = 10 ** np.floor(np.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if m * e >= v:
            return float(m * e)
    return float(10 * e)


class GridPoints(_Base):
    def name(self):
        return "gridpoints"

    def displayName(self):  # noqa: N802
        return tr("Grid points to surface")

    def shortHelpString(self):  # noqa: N802
        return tr("Interpolates a numeric field (or the Z value) of a point layer to a GeoTIFF surface. TIN "
                  "(linear on Delaunay triangles) honours every point and is the default; also cubic, linear "
                  "trend, IDW, thin-plate spline, ordinary and universal kriging (variogram fitted from the "
                  "data unless given), and GeoStatsPy kb2d / sgsim when GeoStatsPy is installed. Points at "
                  "the same location are averaged. Use the filter to grid one top of a tops GeoPackage, e.g. "
                  "\"top\" = 'Hutchinson Salt Member'.")

    def initAlgorithm(self, config=None):  # noqa: N802
        self.addParameter(QgsProcessingParameterFeatureSource("INPUT", tr("Points"),
                                                              [QgsProcessing.TypeVectorPoint]))
        self.addParameter(QgsProcessingParameterField("FIELD", tr("Value field"), parentLayerParameterName="INPUT",
                                                      type=QgsProcessingParameterField.Numeric, optional=True,
                                                      defaultValue="elev_ft"))
        self.addParameter(QgsProcessingParameterBoolean("USE_Z", tr("Use the point Z instead of a field"),
                                                        defaultValue=False))
        self.addParameter(QgsProcessingParameterExpression("FILTER", tr("Filter (expression)"),
                                                           parentLayerParameterName="INPUT", optional=True))
        self.addParameter(QgsProcessingParameterCrs("CRS", tr("Output CRS (default: the points')"), optional=True))
        self._method_params()
        self.addParameter(QgsProcessingParameterRasterDestination("OUTPUT", tr("Surface")))
        p = QgsProcessingParameterRasterDestination("OUTPUT_VAR", tr("Kriging variance"), optional=True,
                                                    createByDefault=False)
        self.addParameter(p)

    def processAlgorithm(self, params, context, feedback):  # noqa: N802
        src = self.parameterAsSource(params, "INPUT", context)
        if src is None:
            raise QgsProcessingException(tr("No input"))
        field = self.parameterAsString(params, "FIELD", context)
        use_z = self.parameterAsBool(params, "USE_Z", context)
        if not use_z and (not field or src.fields().indexOf(field) < 0):
            raise QgsProcessingException(tr("Choose a value field or Use Z"))
        expr = self.parameterAsExpression(params, "FILTER", context)
        crs = self.parameterAsCrs(params, "CRS", context)
        x, y, z, crs = self._points(src, field, use_z, expr, context, feedback, crs)
        out = self.parameterAsOutputLayer(params, "OUTPUT", context)
        out_var = self.parameterAsOutputLayer(params, "OUTPUT_VAR", context) if params.get("OUTPUT_VAR") else None
        label = field if not use_z else "z"
        res = self._run_one(x, y, z, params, context, feedback, crs, out, out_var, label)
        r = {"OUTPUT": out, "N_POINTS": res.n}
        if out_var and res.variance is not None:
            r["OUTPUT_VAR"] = out_var
        return r


class GridTops(_Base):
    def name(self):
        return "gridtops"

    def displayName(self):  # noqa: N802
        return tr("Grid tops to surfaces")

    def shortHelpString(self):  # noqa: N802
        return tr("Grids every top (or the listed ones) of a Well Tops GeoPackage (or any point layer with a "
                  "name field and a value field) to one GeoTIFF per top in a folder, named after the top. "
                  "Optionally keeps the surfaces in stratigraphic order: each deeper surface is clipped to "
                  "lie at or below the ones above it (order = the list, or the top_defs table of the "
                  "GeoPackage). Surfaces load into the project, ready for Xsec cross sections.")

    def initAlgorithm(self, config=None):  # noqa: N802
        self.addParameter(QgsProcessingParameterFeatureSource("INPUT", tr("Tops"), [QgsProcessing.TypeVectorPoint]))
        self.addParameter(QgsProcessingParameterField("TOP_FIELD", tr("Top name field"),
                                                      parentLayerParameterName="INPUT", defaultValue="top"))
        self.addParameter(QgsProcessingParameterField("FIELD", tr("Value field"), parentLayerParameterName="INPUT",
                                                      type=QgsProcessingParameterField.Numeric,
                                                      defaultValue="elev_ft"))
        self.addParameter(QgsProcessingParameterString("TOPS", tr("Tops, shallow to deep, separated by ; "
                                                                  "(blank = all)"), optional=True))
        self.addParameter(QgsProcessingParameterBoolean("ORDER", tr("Keep stratigraphic order (no crossing)"),
                                                        defaultValue=False))
        self.addParameter(QgsProcessingParameterNumber("MIN_POINTS", tr("Skip tops with fewer points than"),
                                                       QgsProcessingParameterNumber.Integer, defaultValue=3,
                                                       minValue=1))
        self.addParameter(QgsProcessingParameterCrs("CRS", tr("Output CRS (default: the tops')"), optional=True))
        self._method_params()
        self.addParameter(QgsProcessingParameterFolderDestination("OUTPUT_FOLDER", tr("Output folder")))

    def _defs_order(self, src_layer_source: str):
        """Top names in top_defs order when the input is a Well Tops GeoPackage."""
        path = src_layer_source.split("|")[0]
        if not path.lower().endswith(".gpkg") or not os.path.exists(path):
            return []
        try:
            from osgeo import ogr
            ds = ogr.Open(path)
            lyr = ds.GetLayerByName("top_defs")
            if lyr is None:
                return []
            rows = sorted(((f.GetField("ord") or 0, f.GetField("name")) for f in lyr), key=lambda t: t[0])
            return [n for _, n in rows]
        except Exception:  # noqa: BLE001
            return []

    def processAlgorithm(self, params, context, feedback):  # noqa: N802
        src = self.parameterAsSource(params, "INPUT", context)
        if src is None:
            raise QgsProcessingException(tr("No input"))
        name_f = self.parameterAsString(params, "TOP_FIELD", context)
        field = self.parameterAsString(params, "FIELD", context)
        crs = self.parameterAsCrs(params, "CRS", context)
        folder = self.parameterAsString(params, "OUTPUT_FOLDER", context)
        os.makedirs(folder, exist_ok=True)
        want = [t.strip() for t in (self.parameterAsString(params, "TOPS", context) or "").split(";") if t.strip()]
        present = sorted({str(f[name_f]) for f in src.getFeatures() if f[name_f] not in (None, "")})
        if not want:
            lyr = QgsProject.instance().mapLayer(params["INPUT"]) if isinstance(params["INPUT"], str) else None
            source_uri = lyr.source() if lyr is not None else str(params["INPUT"])
            order = self._defs_order(source_uri)
            want = [n for n in order if n in present] + [n for n in present if n not in order]
        min_pts = self.parameterAsInt(params, "MIN_POINTS", context)
        pts = {}
        for top in want:
            expr = f"{QgsExpression.quotedColumnRef(name_f)} = {QgsExpression.quotedValue(top)}"
            x, y, z, ocrs = self._points(src, field, False, expr, context, feedback, crs)
            if len(z) < min_pts:
                feedback.pushWarning(tr("{}: {} points, skipped").format(top, len(z)))
                continue
            pts[top] = (x, y, z)
        if not pts:
            raise QgsProcessingException(tr("No top has enough points"))
        # one grid for every surface (so they stack, and can be kept in order)
        ax = np.concatenate([p[0] for p in pts.values()])
        ay = np.concatenate([p[1] for p in pts.values()])
        grid = self._grid_for(ax, ay, params, context, ocrs)
        outputs, prev = {}, None
        for i, (top, (x, y, z)) in enumerate(pts.items()):
            if feedback.isCanceled():
                break
            feedback.setProgress(100.0 * i / max(1, len(pts)))
            out = os.path.join(folder, safe_name(top) + ".tif")
            res = self._run_one(x, y, z, params, context, feedback, ocrs, out, label=top, grid=grid)
            if self.parameterAsBool(params, "ORDER", context) and prev is not None:
                pres = prev
                if True:
                    clip = np.isfinite(pres.z) & np.isfinite(res.z) & (res.z > pres.z)
                    if clip.any():
                        res.z[clip] = pres.z[clip]
                        feedback.pushInfo(tr("  clipped {} cells to stay below the surface above").format(
                            int(clip.sum())))
                        geotiff.write(out, res.z, res.grid.geotransform, ocrs.toWkt(), description=top)
            prev = res
            outputs[top] = out
            context.addLayerToLoadOnCompletion(out, QgsProcessingContext.LayerDetails(
                top, context.project(), "OUTPUT_FOLDER"))
        return {"OUTPUT_FOLDER": folder, "SURFACES": ";".join(outputs.values())}


class Variogram(_Base):
    def name(self):
        return "variogram"

    def displayName(self):  # noqa: N802
        return tr("Variogram of points")

    def shortHelpString(self):  # noqa: N802
        return tr("Experimental (isotropic) semivariogram of a point field and the fitted model, as a PNG plot "
                  "and in the log. Use it to choose kriging parameters. With 'Remove linear trend' the "
                  "variogram is of the residuals from a plane (what universal kriging uses).")

    def initAlgorithm(self, config=None):  # noqa: N802
        self.addParameter(QgsProcessingParameterFeatureSource("INPUT", tr("Points"),
                                                              [QgsProcessing.TypeVectorPoint]))
        self.addParameter(QgsProcessingParameterField("FIELD", tr("Value field"), parentLayerParameterName="INPUT",
                                                      type=QgsProcessingParameterField.Numeric,
                                                      defaultValue="elev_ft"))
        self.addParameter(QgsProcessingParameterExpression("FILTER", tr("Filter (expression)"),
                                                           parentLayerParameterName="INPUT", optional=True))
        self.addParameter(QgsProcessingParameterCrs("CRS", tr("CRS for distances (default: the points')"),
                                                    optional=True))
        self.addParameter(QgsProcessingParameterEnum("MODEL", tr("Model"), options=list(g.VARIOGRAM_MODELS),
                                                     defaultValue=0))
        self.addParameter(QgsProcessingParameterBoolean("DETREND", tr("Remove linear trend"), defaultValue=False))
        self.addParameter(QgsProcessingParameterNumber("NLAGS", tr("Lags"), QgsProcessingParameterNumber.Integer,
                                                       defaultValue=15, minValue=3))
        self.addParameter(QgsProcessingParameterNumber("MAXLAG", tr("Max lag (blank = half the extent)"),
                                                       QgsProcessingParameterNumber.Double, optional=True))
        self.addParameter(QgsProcessingParameterFileDestination("OUTPUT", tr("Plot"), "PNG (*.png)"))

    def processAlgorithm(self, params, context, feedback):  # noqa: N802
        src = self.parameterAsSource(params, "INPUT", context)
        field = self.parameterAsString(params, "FIELD", context)
        expr = self.parameterAsExpression(params, "FILTER", context)
        crs = self.parameterAsCrs(params, "CRS", context)
        x, y, z, crs = self._points(src, field, False, expr, context, feedback, crs)
        if len(z) < 4:
            raise QgsProcessingException(tr("Need at least 4 points"))
        if self.parameterAsBool(params, "DETREND", context):
            z = z - g._trend(x, y, z, x, y)
        model = g.VARIOGRAM_MODELS[self.parameterAsEnum(params, "MODEL", context)]
        maxlag = self.parameterAsDouble(params, "MAXLAG", context) if params.get("MAXLAG") not in (None, "") else None
        v = g.fit_variogram(x, y, z, model, self.parameterAsInt(params, "NLAGS", context), maxlag)
        feedback.pushInfo(v.describe())
        out = self.parameterAsFileOutput(params, "OUTPUT", context)
        from matplotlib.figure import Figure
        fig = Figure(figsize=(7, 4.5))
        ax = fig.add_subplot(111)
        ax.scatter(v.lags, v.gammas, s=10 + 60 * v.counts / max(1, v.counts.max()), color="#1f77b4",
                   label="experimental (size = pairs)")
        h = np.linspace(0, max(v.lags.max(), v.range) * 1.05, 200)
        ax.plot(h, v(h), color="#d62728", label=v.describe().replace(" variogram", ""))
        ax.axhline(np.var(z), color="0.6", lw=0.8, ls="--", label="variance")
        ax.set_xlabel(f"lag ({QgsUnitTypes_name(crs)})")
        ax.set_ylabel(f"semivariance of {field}")
        ax.set_ylim(bottom=0)
        ax.legend(fontsize=8)
        ax.set_title(f"{field}: {len(z)} points")
        fig.savefig(out, dpi=150, bbox_inches="tight")
        return {"OUTPUT": out, "NUGGET": v.nugget, "SILL": v.sill, "RANGE": v.range}


def QgsUnitTypes_name(crs):  # noqa: N802
    from qgis.core import QgsUnitTypes
    return QgsUnitTypes.toString(crs.mapUnits())
