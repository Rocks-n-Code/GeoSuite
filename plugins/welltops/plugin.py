"""Well Tops plugin: the controller between the map, the docks, the tops
GeoPackage and the log section view."""
from __future__ import annotations

import math
import os
import traceback
from collections import OrderedDict

from qgis.core import (Qgis, QgsApplication, QgsCategorizedSymbolRenderer, QgsCoordinateReferenceSystem,
                       QgsCoordinateTransform, QgsFeature, QgsFeatureRequest, QgsField, QgsGeometry,
                       QgsMarkerSymbol, QgsMessageLog, QgsPointXY, QgsProject, QgsRendererCategory,
                       QgsSettings, QgsTask, QgsVectorLayer)
from qgis.PyQt.QtCore import QCoreApplication, Qt, QVariant
from qgis.PyQt.QtGui import QColor, QIcon, QKeySequence
from qgis.PyQt.QtWidgets import (QAction, QApplication, QColorDialog, QDialog, QDialogButtonBox, QFileDialog,
                                 QInputDialog, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox,
                                 QShortcut, QVBoxLayout)

from .core import api as apimod
from .core import calibedit
from .core.calib import read_dra, read_lic, refine_from_result
from .core.imagery import load_strip
from .core import lasdisplay
from .core.las import Aliases, read_data
from .core.logindex import LogIndex
from .core.zone import ZoneModel, judge
from .core.reftops import RefTops, make_source, parse_source
from .core.tops import PALETTE, Pick, TopDef, Well

HERE = os.path.dirname(__file__)
SCOPE = "welltops"
FT_PER_M = 3.280839895
STRIP_CACHE_BYTES = 1_500_000_000
LAS_CACHE_BYTES = 400_000_000
ZONE_MARGIN_FT = 100.0
STATUSES = ["", "in progress", "checked", "skip"]
STATUS_LABEL = {"": "not checked", "in progress": "in progress", "checked": "checked",
                "skip": "skip (bad log / out of zone)"}
STATUS_COLOR = {"": "74,144,217", "in progress": "240,160,32", "checked": "46,139,61", "skip": "150,150,150"}
WWL_TABLE = "wells_with_logs"
WWL_PROP = "welltops/wells_with_logs"


def WWL_FIELDS():  # noqa: N802
    return [QgsField("api", QVariant.String), QgsField("api10", QVariant.String),
            QgsField("name", QVariant.String), QgsField("n_logs", QVariant.Int),
            QgsField("best_scale", QVariant.String), QgsField("interval", QVariant.String),
            QgsField("top_md", QVariant.Double), QgsField("bottom_md", QVariant.Double),
            QgsField("logs", QVariant.String), QgsField("best_log", QVariant.String),
            QgsField("updated", QVariant.String), QgsField("data", QVariant.String),
            QgsField("n_las", QVariant.Int), QgsField("las_curves", QVariant.String),
            QgsField("status", QVariant.String), QgsField("status_by", QVariant.String),
            QgsField("zone", QVariant.String), QgsField("zone_tops", QVariant.String),
            QgsField("zone_note", QVariant.String)]


def tr(s):
    return QCoreApplication.translate("WellTops", s)


def log(msg, level=Qgis.Info):
    QgsMessageLog.logMessage(str(msg), "Well Tops", level)


def _nv(v):
    """None for NULL attribute values (QVariant NULL or None)."""
    if v is None:
        return None
    try:
        if v.isNull():
            return None
    except AttributeError:
        pass
    return v


def cache_dir() -> str:
    d = os.path.join(QgsApplication.qgisSettingsDirPath(), "welltops")
    os.makedirs(d, exist_ok=True)
    return d


def index_cache_path(folders) -> str:
    import hashlib
    key = "|".join(sorted(os.path.normcase(os.path.abspath(f)) for f in folders))
    return os.path.join(cache_dir(), f"logindex_{hashlib.sha1(key.encode(), usedforsecurity=False).hexdigest()[:12]}.json.gz")


class WellTopsPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.sync = False             # run background jobs inline (tests)
        self.action = None
        self.dock = None
        self.sdock = None
        self.tool = None
        self.overlay = None
        self.index = LogIndex()
        self.ref = RefTops()
        self.store = None
        self.defs: list[TopDef] = []
        self.picks: dict[tuple[str, str], Pick] = {}
        self.wells: dict[str, Well] = {}          # every well known to the store or the section
        self.section: list[str] = []              # api10 in order
        self.columns = {}
        self.strips = OrderedDict()               # (path, top, bottom, left, right) -> Strip
        self.tasks = []
        self.undo, self.redo = [], []
        self._kb_lookup = None
        self._kb_key = None
        self._loading = set()
        self._restoring = False
        self._reg_dialogs = []
        self.las_cache = OrderedDict()            # LAS path -> LasData
        self._las_loading = set()
        self._aliases = None
        self.section_line = None                  # ((x0, y0), (x1, y1)) in the tops CRS: projected section
        self._wellxy = None                       # (key, {api10: (lon, lat)})
        self._zone_cache = None
        self._picks_ver = 0

    # ================================================================ setup
    def initGui(self):  # noqa: N802
        self.action = QAction(QIcon(os.path.join(HERE, "icon.svg")), tr("Well Tops"), self.iface.mainWindow())
        self.action.setCheckable(True)
        self.action.setToolTip(tr("Pick formation tops on depth-registered raster logs"))
        self.action.toggled.connect(self.toggle)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToVectorMenu(tr("&Well Tops"), self.action)
        self.help_action = QAction(tr("Well Tops help"), self.iface.mainWindow())
        self.help_action.triggered.connect(self.show_help)
        self.iface.addPluginToVectorMenu(tr("&Well Tops"), self.help_action)
        QgsProject.instance().readProject.connect(self._project_read)

    def unload(self):
        try:
            QgsProject.instance().readProject.disconnect(self._project_read)
        except TypeError:
            pass
        if self.tool is not None and self.iface.mapCanvas().mapTool() is self.tool:
            self.iface.mapCanvas().unsetMapTool(self.tool)
        if self.overlay is not None:
            self.overlay.remove()
        for d in (self.dock, self.sdock):
            if d is not None:
                self.iface.removeDockWidget(d)
                d.deleteLater()
        if self.store is not None:
            self.store.close()
        if self.action is not None:
            self.iface.removePluginVectorMenu(tr("&Well Tops"), self.action)
            self.iface.removePluginVectorMenu(tr("&Well Tops"), self.help_action)
            self.iface.removeToolBarIcon(self.action)

    def show_help(self):
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.join(HERE, "README.md")))

    def toggle(self, on):
        if on:
            from .switch import close_other
            close_other(self.iface, "welltops", "xsec_sections")
            self._ensure_ui()
            self.dock.show()
            self.sdock.show()
        elif self.dock is not None:
            self.dock.hide()
            self.sdock.hide()
            self.overlay.clear()

    def _ensure_ui(self):
        if self.dock is not None:
            return
        from .dock import WellTopsDock
        from .maptools import SectionOverlay, WellPickTool
        from .viewdock import SectionDock
        mw = self.iface.mainWindow()
        self.dock = WellTopsDock(mw)
        self.sdock = SectionDock(mw)
        self.iface.addDockWidget(Qt.RightDockWidgetArea, self.dock)
        self.iface.addDockWidget(Qt.BottomDockWidgetArea, self.sdock)
        self.view = self.sdock.view
        canvas = self.iface.mapCanvas()
        self.overlay = SectionOverlay(canvas)
        self.tool = WellPickTool(canvas, self.dock.well_layer.currentLayer, self.index_has,
                                 self.dock.api_field.currentField)
        self.tool.picked.connect(self.add_well_feature)
        self.tool.stopped.connect(self._stop_picking)
        from .maptools import BoxTool
        self.box_tool = BoxTool(canvas)
        self.box_tool.boxed.connect(self.section_from_box)
        self.box_tool.stopped.connect(lambda: self.dock.b_box.setChecked(False))
        d = self.dock
        d.b_new.clicked.connect(self.new_store)
        d.b_open.clicked.connect(self.open_store_dialog)
        d.b_add_folder.clicked.connect(self._add_folder)
        d.b_del_folder.clicked.connect(self._del_folder)
        d.b_index.clicked.connect(self.rebuild_index)
        d.b_with_logs.clicked.connect(self.wells_with_logs_layer)
        d.b_add_ref.clicked.connect(self._add_ref)
        d.b_del_ref.clicked.connect(self._del_ref)
        d.reftops.itemDoubleClicked.connect(self._edit_ref)
        d.interpreter.editingFinished.connect(lambda: QgsSettings().setValue("welltops/interpreter",
                                                                             d.interpreter.text()))
        d.b_kb.clicked.connect(lambda: self.refresh_kb(force=True))
        d.b_top_add.clicked.connect(self.add_top_dialog)
        d.b_top_ref.clicked.connect(self.add_tops_from_reference)
        d.b_top_del.clicked.connect(self.delete_top)
        d.b_top_up.clicked.connect(lambda: self.move_top(-1))
        d.b_top_down.clicked.connect(lambda: self.move_top(1))
        d.b_ref_picks.clicked.connect(self.copy_reference_picks)
        d.tops.itemSelectionChanged.connect(self._top_selected)
        d.tops.cellDoubleClicked.connect(self._top_double_clicked)
        d.b_pick_wells.toggled.connect(self._pick_wells_toggled)
        d.b_box.toggled.connect(self._box_toggled)
        d.tops.itemChanged.connect(self._zone_item_changed)
        d.b_clear.clicked.connect(self.clear_section)
        d.b_reverse.clicked.connect(self.reverse_section)
        d.b_well_del.clicked.connect(self.remove_selected_wells)
        d.wells.model().rowsMoved.connect(lambda *a: self._reordered())
        d.b_save_sec.clicked.connect(self.save_section)
        d.b_load_sec.clicked.connect(self.load_section)
        d.b_del_sec.clicked.connect(self.delete_section)
        for w in (d.well_layer, d.kb_layer):
            w.layerChanged.connect(lambda *a: self._save_settings())
        for w in (d.api_field, d.name_field, d.kb_api, d.kb_field, d.kb_ref):
            w.fieldChanged.connect(lambda *a: self._kb_changed())
        d.kb_fallback.currentIndexChanged.connect(lambda *a: self._kb_changed())
        d.kb_offset.valueChanged.connect(lambda *a: self._save_settings())
        s = self.sdock
        s.datum.currentIndexChanged.connect(lambda *a: self.refresh_columns())
        s.surface.layerChanged.connect(lambda *a: self.refresh_columns())
        s.surface_units.currentIndexChanged.connect(lambda *a: self.refresh_columns())
        s.spacing.currentIndexChanged.connect(self._layout_changed)
        s.width.valueChanged.connect(self._layout_changed)
        s.refs.toggled.connect(self._refs_changed)
        s.refs_all.toggled.connect(self._refs_changed)
        s.active.currentTextChanged.connect(self.set_active)
        s.b_fit.clicked.connect(lambda: self.view.fit())
        s.b_focus.clicked.connect(self.zoom_to_active)
        s.b_reg.clicked.connect(lambda: self.edit_registration())
        s.logs_mode.currentIndexChanged.connect(self._logs_mode_changed)
        s.b_las.clicked.connect(lambda *_: self.las_display_dialog())
        v = self.view
        v.pickAt.connect(self.pick_at)
        v.pickMoved.connect(self.move_pick)
        v.pickDelete.connect(self.delete_pick)
        v.hovered.connect(self._hovered)
        v.columnMenu.connect(self._column_menu)
        v.activeTopKey.connect(self._top_key)
        v.cycleTop.connect(self.cycle_top)
        v.statusKey.connect(self.toggle_checked)
        for i, key in enumerate("1234567890"):      # anywhere in the section window, not only the logs
            sc = QShortcut(QKeySequence(key), self.sdock, lambda i=i: self._top_key(i))
            sc.setContext(Qt.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence.Undo, self.sdock, self.do_undo)
        QShortcut(QKeySequence.Redo, self.sdock, self.do_redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self.sdock, self.do_redo)
        self._load_settings()

    # ============================================================= settings
    def _project_read(self, *a):
        if self.dock is not None:
            self._load_settings()

    def _load_settings(self):
        self._restoring = True
        d, prj, qs = self.dock, QgsProject.instance(), QgsSettings()
        rd = lambda k, default="": prj.readEntry(SCOPE, k, default)[0]  # noqa: E731
        d.interpreter.setText(qs.value("welltops/interpreter", "", str))
        folders = [f for f in (rd("folders") or qs.value("welltops/folders", "", str)).split("|") if f]
        d.folders.clear()
        d.folders.addItems(folders)
        for setter, key in ((d.set_well_layer, "well_layer"), (d.set_kb_layer, "kb_layer")):
            lid = rd(key)
            lyr = prj.mapLayer(lid) if lid else None
            if lyr is not None:
                setter(lyr)
        for combo, key in ((d.api_field, "api_field"), (d.name_field, "name_field"), (d.kb_api, "kb_api"),
                           (d.kb_field, "kb_field"), (d.kb_ref, "kb_ref")):
            v = rd(key)
            if v:
                combo.setField(v)
        i = d.kb_fallback.findData(rd("kb_fallback", "none"))
        d.kb_fallback.setCurrentIndex(max(0, i))
        try:
            d.kb_offset.setValue(float(rd("kb_offset", "0") or 0))
        except ValueError:
            pass
        lid = rd("dem_layer")
        if lid and prj.mapLayer(lid):
            d.dem_layer.setLayer(prj.mapLayer(lid))
        d.dem_units.setCurrentText(rd("dem_units", "ft") or "ft")
        i = self.sdock.datum.findData(rd("datum", "subsea"))
        self.sdock.datum.setCurrentIndex(max(0, i))
        i = self.sdock.logs_mode.findData(rd("logs_mode", "both") or "both")
        self.sdock.logs_mode.setCurrentIndex(max(0, i))
        d.set_zone_tops([t for t in rd("zone_tops").split("|") if t])
        self._load_index_cache()
        ref = rd("reftops") or qs.value("welltops/reftops", "", str)
        self._restoring = False
        d.set_ref_list([p for p in ref.split("|") if p])
        self.load_reftops()
        path = rd("gpkg") or self._project_gpkg()      # also when the project wasn't saved after opening it
        if path and os.path.exists(path):
            self.open_store(path)
            secs = [a for a in rd("section").split(",") if a]
            try:
                v = [float(x) for x in rd("section_line").split(",") if x]
                self.section_line = ((v[0], v[1]), (v[2], v[3])) if len(v) == 4 else None
            except ValueError:
                self.section_line = None
            self._restore_section(secs)

    @staticmethod
    def _project_key():
        """QGIS-settings key for the current project file ('' for an unsaved project)."""
        f = QgsProject.instance().fileName()
        if not f:
            return ""
        import hashlib
        h = hashlib.sha1(os.path.normcase(os.path.abspath(f)).encode(), usedforsecurity=False).hexdigest()[:16]
        return f"welltops/gpkg_by_project/{h}"

    def _project_gpkg(self):
        """The tops GeoPackage last open in this project, kept in the QGIS settings too, so it comes
        back even if the project wasn't saved after the file was opened."""
        k = self._project_key()
        return QgsSettings().value(k, "", str) if k else ""

    def _save_settings(self):
        if self.dock is None or self._restoring:
            return
        d, prj = self.dock, QgsProject.instance()
        w = lambda k, v: prj.writeEntry(SCOPE, k, v)  # noqa: E731
        w("folders", "|".join(d.folder_list()))
        QgsSettings().setValue("welltops/folders", "|".join(d.folder_list()))
        for combo, key in ((d.well_layer, "well_layer"), (d.kb_layer, "kb_layer"), (d.dem_layer, "dem_layer")):
            lyr = combo.currentLayer()
            w(key, lyr.id() if lyr else "")
        for combo, key in ((d.api_field, "api_field"), (d.name_field, "name_field"), (d.kb_api, "kb_api"),
                           (d.kb_field, "kb_field"), (d.kb_ref, "kb_ref")):
            w(key, combo.currentField())
        w("kb_fallback", d.kb_fallback.currentData())
        w("kb_offset", str(d.kb_offset.value()))
        w("dem_units", d.dem_units.currentText())
        w("datum", self.sdock.datum.currentData())
        w("reftops", "|".join(d.ref_list()))
        w("gpkg", self.store.path if self.store else "")
        if self.store is not None and self._project_key():
            QgsSettings().setValue(self._project_key(), self.store.path)
        w("section", ",".join(self.section))
        w("logs_mode", self.sdock.logs_mode.currentData())
        w("zone_tops", "|".join(d.zone_tops()))
        w("section_line", ",".join(f"{v:.3f}" for pt in self.section_line for v in pt) if self.section_line else "")

    # ================================================================ jobs
    def _run(self, desc, fn, done):
        """Run fn() in a QgsTask (or inline when self.sync); done(result, error) in the main thread."""
        if self.sync:
            try:
                r = fn()
            except Exception as e:  # noqa: BLE001
                log(traceback.format_exc(), Qgis.Warning)
                done(None, e)
                return
            done(r, None)
            return

        def run(task):
            return fn()

        def finished(exc, result=None):
            if task in self.tasks:
                self.tasks.remove(task)
            if exc is not None:
                log(f"{desc}: {exc}", Qgis.Warning)
            done(result, exc)
        task = QgsTask.fromFunction(desc, run, on_finished=finished)
        self.tasks.append(task)
        QgsApplication.taskManager().addTask(task)

    # =============================================================== index
    def _add_folder(self):
        f = QFileDialog.getExistingDirectory(self.dock, tr("Folder with registered logs"))
        if f and os.path.normpath(f) not in [os.path.normpath(x) for x in self.dock.folder_list()]:
            self.dock.folders.addItem(os.path.normpath(f))
            self._save_settings()
            self.rebuild_index()

    def _del_folder(self):
        for it in self.dock.folders.selectedItems():
            self.dock.folders.takeItem(self.dock.folders.row(it))
        self._save_settings()
        self.rebuild_index()

    def _load_index_cache(self):
        folders = self.dock.folder_list()
        p = index_cache_path(folders) if folders else ""
        if p and os.path.exists(p):
            try:
                self.index = LogIndex.load(p)
            except Exception as e:  # noqa: BLE001
                log(f"index cache: {e}", Qgis.Warning)
                self.index = LogIndex()
                self._index_label()
                self.rebuild_index()            # an older cache (e.g. before LAS): build it again
                return
        else:
            self.index = LogIndex()
        self._index_label()

    def _index_label(self):
        if len(self.index):
            self.dock.index_label.setText(tr("{:,} logs on {:,} wells").format(len(self.index), self.index.n_wells))
        else:
            self.dock.index_label.setText(tr("no index: add folders, then Rebuild index"))

    def rebuild_index(self):
        folders = self.dock.folder_list()
        if not folders:
            self.index = LogIndex()
            self._index_label()
            return
        self.dock.index_label.setText(tr("scanning…"))
        self.dock.b_index.setEnabled(False)

        def done(idx, err):
            self.dock.b_index.setEnabled(True)
            if err is not None or idx is None:
                self.dock.index_label.setText(tr("scan failed: {}").format(err))
                return
            self.index = idx
            try:
                idx.save(index_cache_path(folders))
            except Exception as e:  # noqa: BLE001
                log(f"index cache: {e}", Qgis.Warning)
            self._index_label()
            report = idx.scan_report()
            log(report)
            if self._wwl_layer() is not None:
                self.wells_with_logs_layer(quiet=True)
            if idx.stats.get("uncalibrated") or idx.stats.get("missing"):
                self.iface.messageBar().pushInfo("Well Tops", report)
            else:
                self.iface.messageBar().pushSuccess("Well Tops", report)
        extra = self._edited_registrations()
        prev = self.index
        self._run(tr("Well Tops: indexing logs"), lambda: LogIndex.scan(folders, extra=extra, previous=prev), done)

    def index_has(self, api) -> bool:
        return self.index.has(api)

    def _wwl_layer(self):
        """The saved wells-with-logs layer of the project, if any."""
        for lyr in QgsProject.instance().mapLayers().values():
            if lyr.customProperty(WWL_PROP):
                return lyr
        return None

    def _wwl_open(self, crs):
        """Open (creating it when needed) the wells_with_logs table: in the tops
        GeoPackage when one is open, otherwise in the QGIS profile folder."""
        from qgis.core import QgsVectorFileWriter
        path = self.store.path if self.store is not None else os.path.join(cache_dir(), "wells_with_logs.gpkg")
        uri = f"{path}|layername={WWL_TABLE}"
        lyr = None
        if os.path.exists(path):
            from osgeo import ogr
            ds = ogr.Open(path)
            if ds is not None and ds.GetLayerByName(WWL_TABLE) is not None:
                lyr = QgsVectorLayer(uri, tr("Wells with logs"), "ogr")
            ds = None
        if lyr is None or not lyr.isValid():
            mem = QgsVectorLayer("Point", WWL_TABLE, "memory")
            mem.setCrs(crs)
            mem.dataProvider().addAttributes(WWL_FIELDS())
            mem.updateFields()
            o = QgsVectorFileWriter.SaveVectorOptions()
            o.driverName = "GPKG"
            o.layerName = WWL_TABLE
            o.actionOnExistingFile = (QgsVectorFileWriter.CreateOrOverwriteLayer if os.path.exists(path)
                                      else QgsVectorFileWriter.CreateOrOverwriteFile)
            err = QgsVectorFileWriter.writeAsVectorFormatV3(mem, path, QgsProject.instance().transformContext(), o)
            if err[0] != QgsVectorFileWriter.NoError:
                raise IOError(f"can't write {path}: {err[1]}")
            lyr = QgsVectorLayer(uri, tr("Wells with logs"), "ogr")
        if not lyr.isValid():
            raise IOError(f"can't open {uri}")
        return lyr

    @staticmethod
    def _wwl_style(out):
        """Colour by status, shape by data (raster / LAS / both), outline by zone."""
        from qgis.core import QgsProperty, QgsSymbolLayer
        cats = []
        for st in STATUSES:
            sym = QgsMarkerSymbol.createSimple({"name": "circle", "color": STATUS_COLOR[st], "size": "2.6",
                                                "outline_color": "20,20,20", "outline_width": "0.2"})
            sl = sym.symbolLayer(0)
            sl.setDataDefinedProperty(QgsSymbolLayer.PropertyName, QgsProperty.fromExpression(
                "CASE WHEN \"data\" = 'las' THEN 'square' WHEN \"data\" = 'both' THEN 'diamond' "
                "ELSE 'circle' END"))
            sl.setDataDefinedProperty(QgsSymbolLayer.PropertyStrokeColor, QgsProperty.fromExpression(
                "CASE WHEN \"zone\" = 'out' THEN '230,0,0' WHEN \"zone\" = 'partial' THEN '255,140,0' "
                "ELSE '20,20,20' END"))
            sl.setDataDefinedProperty(QgsSymbolLayer.PropertyStrokeWidth, QgsProperty.fromExpression(
                "CASE WHEN \"zone\" IN ('out', 'partial') THEN 0.7 ELSE 0.2 END"))
            cats.append(QgsRendererCategory(st, sym, STATUS_LABEL[st].split(" (")[0].capitalize()))
        out.setRenderer(QgsCategorizedSymbolRenderer("coalesce(\"status\", '')", cats))
        out.setCustomProperty(WWL_PROP, 2)

    def wells_with_logs_layer(self, quiet=False):
        """Add the saved layer of well spots that have registered logs, or refresh it
        (it is rewritten in place, so styling and the project keep it)."""
        lyr = self.dock.well_layer.currentLayer()
        fld = self.dock.api_field.currentField()
        if lyr is None or not fld:
            if not quiet:
                QMessageBox.information(self.dock, "Well Tops", tr("Choose the well layer and its API field first."))
            return None
        if not len(self.index):
            if not quiet:
                QMessageBox.information(self.dock, "Well Tops", tr("Build the log index first."))
            return None
        out = self._wwl_layer()
        new = out is None
        try:
            if new:
                crs = QgsProject.instance().crs() if self.store is not None and QgsProject.instance().crs().isValid() \
                    else lyr.crs()
                if self.store is not None:
                    crs = QgsCoordinateReferenceSystem(self.store.crs_wkt()) if self.store.crs_wkt() else crs
                out = self._wwl_open(crs)
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc(), Qgis.Warning)
            QMessageBox.warning(self.dock, "Well Tops", str(e))
            return None
        pr = out.dataProvider()
        have = {f.name() for f in out.fields()}
        missing = [f for f in WWL_FIELDS() if f.name() not in have]
        if missing:
            pr.addAttributes(missing)
            out.updateFields()
        xf = QgsCoordinateTransform(lyr.crs(), out.crs(), QgsProject.instance())
        to_ll = QgsCoordinateTransform(lyr.crs(), QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
        name_f = self.dock.name_field.currentField()
        stored = dict(self.store.wells()) if self.store is not None else {}
        stored.update({a: w for a, w in self.wells.items() if w.status})
        ztops = self.zone_tops()
        try:
            zmodel = self._zone_model(ztops) if ztops else None
        except Exception as e:  # noqa: BLE001
            log(f"zone: {e}", Qgis.Warning)
            zmodel = None
        kbt = (self._kb_table()[0] or {}) if zmodel is not None else {}
        stamp = __import__("datetime").datetime.now().isoformat(timespec="seconds")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        feats, seen = [], set()
        try:
            for f in lyr.getFeatures(QgsFeatureRequest()):
                a10 = apimod.api10(_nv(f[fld]))
                if not a10 or a10 in seen or not self.index.has(a10):
                    continue
                seen.add(a10)
                logs = self.index.logs_for(a10)
                lasl = self.index.las_for(a10)
                im, sec = self.index.best(a10)
                g = QgsGeometry(f.geometry())
                if g.isNull():
                    continue
                ll = to_ll.transform(g.asPoint())
                g.transform(xf)
                nf = QgsFeature(out.fields())
                nf.setGeometry(g)
                tops = [x.top_md for x in logs for x in x.sections] + [x.top_md for x in lasl]
                bots = [x.bottom_md for x in logs for x in x.sections] + [x.bottom_md for x in lasl]
                sw = stored.get(a10)
                zone = znote = ""
                if zmodel is not None:
                    kb = (sw.kb if sw is not None and sw.kb is not None else (kbt.get(a10) or (None,))[0])
                    zone, znote, _ = self.zone_of(a10, ztops, zmodel, ll.x(), ll.y(), kb)
                fams = sorted({k for lg in lasl for k in lg.families(self.aliases)})
                vals = dict(api=str(_nv(f[fld])), api10=a10,
                            name=str(_nv(f[name_f]) or "") if name_f else "", n_logs=len(logs),
                            best_scale=sec.scale_text if sec else "", interval=sec.describe() if sec else "",
                            top_md=round(min(tops), 1) if tops else None,
                            bottom_md=round(max(bots), 1) if bots else None,
                            logs="; ".join(sorted(x.name for x in logs))[:1000],
                            best_log=im.path if im else "", updated=stamp,
                            data="both" if logs and lasl else ("raster" if logs else "las"),
                            n_las=len(lasl), las_curves=" ".join(fams)[:250],
                            status=sw.status if sw is not None else "",
                            status_by=sw.status_by if sw is not None else "",
                            zone=zone, zone_tops=", ".join(ztops)[:250], zone_note=znote[:250])
                for k, v in vals.items():
                    nf.setAttribute(k, v)
                feats.append(nf)
            ids = [f.id() for f in out.getFeatures(QgsFeatureRequest().setNoAttributes()
                                                   .setFlags(QgsFeatureRequest.NoGeometry))]
            if ids:
                pr.deleteFeatures(ids)
            pr.addFeatures(feats)
        finally:
            QApplication.restoreOverrideCursor()
        out.updateExtents()
        if new or out.customProperty(WWL_PROP) != 2:
            self._wwl_style(out)
        if new:
            QgsProject.instance().addMapLayer(out)
        else:
            out.reload()
            out.triggerRepaint()
        src = out.source().split("|")[0]
        self.iface.messageBar().pushSuccess(
            "Well Tops", tr("{:,} wells with registered logs ({} in {})").format(
                len(feats), tr("added") if new else tr("refreshed"), os.path.basename(src)))
        return out

    # ========================================================== reference
    @staticmethod
    def _src_key(src):
        path, opts = parse_source(src)
        return make_source(os.path.normcase(os.path.abspath(path)), opts)

    def _ask_ref(self, src):
        """The column dialog for a tops source; [] when cancelled or unreadable."""
        from .refdialog import ask_sources
        try:
            return ask_sources(src, self.dock)
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc(), Qgis.Warning)
            QMessageBox.warning(self.dock, tr("Reference tops"),
                                tr("Can't read {}:\n{}").format(parse_source(src)[0], e))
            return []

    def _add_ref(self):
        fs, _ = QFileDialog.getOpenFileNames(
            self.dock, tr("Reference tops files"), self._last_dir(),
            tr("Tops tables") + " (*.txt *.csv *.tsv *.gpkg *.sqlite *.shp *.dbf *.xlsx *.xls *.ods);;"
            + tr("All files") + " (*)")
        have = {self._src_key(p) for p in self.dock.ref_list()}
        added = False
        for f in fs:
            for src in self._ask_ref(os.path.normpath(f)):
                if self._src_key(src) not in have:
                    have.add(self._src_key(src))
                    self.dock.add_ref(src)
                    added = True
        if added:
            self.load_reftops()

    def _edit_ref(self, item):
        """Double-click: choose the columns of a listed source again."""
        row = self.dock.reftops.row(item)
        old = item.data(Qt.UserRole)
        if not os.path.exists(parse_source(old)[0]):
            return
        new = self._ask_ref(old)
        if not new:
            return
        self.dock.reftops.takeItem(row)
        have = {self._src_key(p) for p in self.dock.ref_list()}
        for k, src in enumerate(new):
            if self._src_key(src) not in have:
                self.dock.add_ref(src, row + k)
        self.load_reftops()

    def _del_ref(self):
        for it in self.dock.reftops.selectedItems():
            self.dock.reftops.takeItem(self.dock.reftops.row(it))
        self.load_reftops()

    def add_reftops(self, src, **columns):
        """Add a reference tops source without the dialog (scripts and tests): a path,
        optionally with columns, e.g. layer=..., api=..., md=..., fixed=..."""
        if columns:
            path, opts = parse_source(src)
            src = make_source(path, {**opts, **columns})
        if self._src_key(src) not in {self._src_key(p) for p in self.dock.ref_list()}:
            self.dock.add_ref(src)
        self.load_reftops()

    def load_reftops(self, *_):
        """Read every file in the Reference tops list (cached) and use them together."""
        if self._restoring:
            return
        self._save_settings()
        paths = self.dock.ref_list()
        QgsSettings().setValue("welltops/reftops", "|".join(paths))
        ok = [p for p in paths if os.path.exists(parse_source(p)[0])]
        missing = [p for p in paths if not os.path.exists(parse_source(p)[0])]
        for i in range(self.dock.reftops.count()):
            it = self.dock.reftops.item(i)
            src = it.data(Qt.UserRole)
            it.setForeground(QColor(180, 0, 0) if src in missing else QColor(0, 0, 0))
            it.setToolTip(tr("file not found: ") + src if src in missing else src)
        if not ok:
            self.ref = RefTops()
            self.dock.ref_label.setText(tr("{} file(s) not found").format(len(missing)) if missing else "")
            self.refresh_columns(keep_view=True)
            return
        self.dock.ref_label.setText(tr("reading… (first time can take ~30 s a file)"))

        def load():
            parts, bad = [], []
            for s in ok:
                try:
                    parts.append(RefTops.load(s, cache_dir()))
                except Exception as e:  # noqa: BLE001  (one bad source doesn't stop the others)
                    log(f"reference tops {s}: {e}", Qgis.Warning)
                    bad.append((s, str(e)))
            return (RefTops.merge(parts) if parts else RefTops()), bad

        def done(res, err):
            if err is not None or res is None:
                self.dock.ref_label.setText(tr("can't read: {}").format(err))
                return
            rt, bad = res
            self.ref = rt
            txt = tr("{:,} tops on {:,} wells from {} source(s)").format(len(rt), len(rt.by_api),
                                                                       len(ok) - len(bad))
            if missing:
                txt += tr("; {} not found").format(len(missing))
            if bad:
                txt += tr("; can't read: ") + "; ".join(e for _, e in bad)
                badset = {s for s, _ in bad}
                for i in range(self.dock.reftops.count()):
                    it = self.dock.reftops.item(i)
                    if it.data(Qt.UserRole) in badset:
                        it.setForeground(QColor(180, 0, 0))
                        it.setToolTip(dict(bad)[it.data(Qt.UserRole)])
            self.dock.ref_label.setText(txt)
            self.dock.ref_label.setWordWrap(True)
            self.refresh_columns(keep_view=True)
        self._run(tr("Well Tops: reading reference tops"), load, done)

    # ============================================================== store
    def new_store(self):
        f, _ = QFileDialog.getSaveFileName(self.dock, tr("New tops GeoPackage"), self._last_dir(),
                                           "GeoPackage (*.gpkg)")
        if not f:
            return
        if not f.lower().endswith(".gpkg"):
            f += ".gpkg"
        if os.path.exists(f):
            QMessageBox.warning(self.dock, "Well Tops", tr("{} exists; open it instead.").format(f))
            return
        crs = QgsProject.instance().crs()
        if not crs.isValid() or crs.isGeographic():
            QMessageBox.information(self.dock, "Well Tops", tr(
                "The project CRS is geographic (or unset). Tops are stored in the project CRS, and surfaces "
                "need a projected CRS: set one (e.g. UTM or State Plane) and try again."))
            return
        from .store import TopsStore
        TopsStore.create(f, crs.toWkt(), self.defs)
        self.open_store(f)

    def open_store_dialog(self):
        f, _ = QFileDialog.getOpenFileName(self.dock, tr("Open tops GeoPackage"), self._last_dir(),
                                           "GeoPackage (*.gpkg)")
        if f:
            self.open_store(f)

    def _last_dir(self):
        return QgsSettings().value("welltops/last_dir", os.path.expanduser("~"), str)

    def open_store(self, path):
        from .store import TopsStore
        QgsSettings().setValue("welltops/last_dir", os.path.dirname(path))
        try:
            st = TopsStore(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self.dock, "Well Tops", str(e))
            return
        if self.store is not None:
            self.store.close()
        self.store = st
        self.store_crs = QgsCoordinateReferenceSystem.fromWkt(st.crs_wkt())
        self.dock.gpkg.setText(path)
        self.defs = st.defs()
        self.picks = {(p.api10, p.top): p for p in st.picks()}
        self.wells.update(st.wells())
        self._refresh_saved_sections()
        self._tops_changed()
        self._tops_layer()
        self._save_settings()

    def _tops_layer(self):
        """Add (or restyle) the tops layer of the GeoPackage in the project."""
        if self.store is None:
            return
        uri = f"{self.store.path}|layername=tops"
        prj = QgsProject.instance()
        lyr = None
        for ly in prj.mapLayers().values():
            if isinstance(ly, QgsVectorLayer) and ly.source().replace("\\", "/").lower() == uri.replace("\\", "/").lower():
                lyr = ly
        if lyr is None:
            lyr = QgsVectorLayer(uri, tr("Tops ({})").format(os.path.splitext(os.path.basename(self.store.path))[0]),
                                 "ogr")
            if not lyr.isValid():
                return
            prj.addMapLayer(lyr)
        cats = []
        for d in self.defs:
            sym = QgsMarkerSymbol.createSimple({"name": "circle", "color": d.color, "size": "2.6",
                                                "outline_color": "0,0,0", "outline_width": "0.2"})
            cats.append(QgsRendererCategory(d.name, sym, d.name))
        lyr.setRenderer(QgsCategorizedSymbolRenderer("top", cats))
        self.tops_layer = lyr
        lyr.triggerRepaint()

    def _reload_tops_layer(self):
        lyr = getattr(self, "tops_layer", None)
        if lyr is not None:
            try:
                lyr.dataProvider().reloadData()
                lyr.triggerRepaint()
            except RuntimeError:          # layer deleted by the user
                self.tops_layer = None

    def _need_store(self) -> bool:
        if self.store is None:
            QMessageBox.information(self.dock, "Well Tops", tr("Create or open a tops GeoPackage first (Data > "
                                                              "Tops file)."))
            return False
        return True

    # ================================================================ tops
    def _tops_changed(self):
        counts = {}
        for (_, top) in self.picks:
            counts[top] = counts.get(top, 0) + 1
        active = self.active_top()
        self.dock.set_tops(self.defs, counts, active)
        names = [d.name for d in self.defs]
        self.sdock.set_active_items(names, self.dock.active_top())
        self.view.set_tops(self.defs, self._pick_mds(), self.dock.active_top())

    def _pick_mds(self):
        return {k: p.md for k, p in self.picks.items()}

    def active_top(self) -> str:
        return self.dock.active_top() if self.dock is not None else ""

    def set_active(self, name):
        if not name:
            return
        self.dock.select_top(name)

    def _top_selected(self):
        name = self.dock.active_top()
        self.sdock.active.blockSignals(True)
        self.sdock.active.setCurrentText(name)
        self.sdock.active.blockSignals(False)
        self.view.set_active(name)

    def cycle_top(self, step=1):
        """Tab / Shift+Tab in the section: the next / previous top becomes active."""
        if not self.defs:
            return
        names = [d.name for d in self.defs]
        cur = self.active_top()
        i = names.index(cur) if cur in names else -1
        self.set_active(names[(i + step) % len(names)])

    def _top_key(self, i):
        if 0 <= i < len(self.defs):
            self.set_active(self.defs[i].name)

    def _save_defs(self):
        if self.store is not None:
            self.store.save_defs(self.defs)
        self._tops_changed()
        self._tops_layer()

    def add_top(self, name, color=None, select=True):
        name = name.strip()
        if not name or any(d.name == name for d in self.defs):
            return None
        d = TopDef(name=name, color=color or PALETTE[len(self.defs) % len(PALETTE)], order=len(self.defs))
        self.defs.append(d)
        self._save_defs()
        if select:
            self.set_active(name)
        return d

    def add_top_dialog(self):
        name, ok = QInputDialog.getText(self.dock, tr("New top"), tr("Name"))
        if ok and name.strip():
            self.add_top(name)

    def add_tops_from_reference(self):
        if not self.ref.names:
            QMessageBox.information(self.dock, "Well Tops", tr("Load a reference tops file first."))
            return
        dlg = QDialog(self.dock)
        dlg.setWindowTitle(tr("Tops from the reference file"))
        lay = QVBoxLayout(dlg)
        filt = QLineEdit()
        filt.setPlaceholderText(tr("filter, e.g. hutch"))
        lst = QListWidget()
        lst.setSelectionMode(QListWidget.ExtendedSelection)
        for name, n in self.ref.names.most_common():
            it = QListWidgetItem(f"{name}   ({n:,})")
            it.setData(Qt.UserRole, name)
            lst.addItem(it)
        filt.textChanged.connect(lambda t: [lst.item(i).setHidden(t.lower() not in lst.item(i).text().lower())
                                            for i in range(lst.count())])
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(filt)
        lay.addWidget(lst)
        lay.addWidget(bb)
        dlg.resize(420, 520)
        if dlg.exec_() != QDialog.Accepted:
            return
        last = None
        for it in lst.selectedItems():
            last = self.add_top(it.data(Qt.UserRole), select=False) or last
        if last:
            self.set_active(last.name)
        self.refresh_columns(keep_view=True)

    def delete_top(self):
        name = self.active_top()
        if not name:
            return
        n = sum(1 for (_, t) in self.picks if t == name)
        if n and QMessageBox.question(self.dock, "Well Tops", tr("Delete '{}' and its {} picks?").format(name, n)) \
                != QMessageBox.Yes:
            return
        self.defs = [d for d in self.defs if d.name != name]
        for k in [k for k in self.picks if k[1] == name]:
            del self.picks[k]
        if self.store is not None:
            self.store.delete_top_picks(name)
            self._reload_tops_layer()
        self._save_defs()

    def move_top(self, step):
        name = self.active_top()
        i = next((k for k, d in enumerate(self.defs) if d.name == name), None)
        if i is None or not 0 <= i + step < len(self.defs):
            return
        self.defs[i], self.defs[i + step] = self.defs[i + step], self.defs[i]
        self._save_defs()
        self.set_active(name)

    def _top_double_clicked(self, row, col):
        if row < 0 or row >= len(self.defs):
            return
        d = self.defs[row]
        if col == 0:
            c = QColorDialog.getColor(QColor(d.color), self.dock, tr("Colour of {}").format(d.name))
            if c.isValid():
                d.color = c.name()
                self._save_defs()
        elif col == 1:
            new, ok = QInputDialog.getText(self.dock, tr("Rename top"), tr("Name"), text=d.name)
            new = new.strip()
            if ok and new and new != d.name and not any(x.name == new for x in self.defs):
                old = d.name
                d.name = new
                for k in [k for k in self.picks if k[1] == old]:
                    p = self.picks.pop(k)
                    p.top = new
                    self.picks[(k[0], new)] = p
                if self.store is not None:
                    self.store.rename_top(old, new)
                    self._reload_tops_layer()
                self._save_defs()
        self.set_active(d.name)

    # =============================================================== picks
    def _apply(self, api10, top, pick):
        """Set (pick) or remove (None) the pick of (api10, top) in memory and the store."""
        self._picks_ver += 1
        if pick is None:
            self.picks.pop((api10, top), None)
            if self.store is not None:
                self.store.delete_pick(api10, top)
        else:
            self.picks[(api10, top)] = pick
            if self.store is not None:
                self.store.save_pick(pick, self.wells[api10])
        self._reload_tops_layer()

    def _change(self, api10, top, new):
        old = self.picks.get((api10, top))
        self.undo.append((api10, top, old, new))
        self.redo.clear()
        self._apply(api10, top, new)
        self._tops_changed()

    def _new_pick(self, api10, top, md, source="pick"):
        w = self.wells[api10]
        p = Pick(api10=api10, top=top, md=round(float(md), 1), source=source,
                 log_image=w.log_image, log_section=w.log_section)
        return p.stamp(self.dock.interpreter.text().strip())

    def pick_at(self, api10, md):
        if not self._need_store():
            return
        top = self.active_top()
        if not top:
            QMessageBox.information(self.dock, "Well Tops", tr("Add a top to the Tops list first."))
            return
        self._change(api10, top, self._new_pick(api10, top, md))
        w = self.wells.get(api10)
        if w is not None and not w.status:
            self.set_status(api10, "in progress")

    def move_pick(self, api10, top, md):
        if not self._need_store():
            return
        old = self.picks.get((api10, top))
        p = self._new_pick(api10, top, md)
        if old is not None:
            p.quality, p.comment = old.quality, old.comment
        self._change(api10, top, p)

    def delete_pick(self, api10, top):
        if (api10, top) in self.picks:
            self._change(api10, top, None)

    def do_undo(self):
        if not self.undo:
            return
        api10, top, old, new = self.undo.pop()
        self.redo.append((api10, top, old, new))
        self._apply(api10, top, old)
        self._tops_changed()

    def do_redo(self):
        if not self.redo:
            return
        api10, top, old, new = self.redo.pop()
        self.undo.append((api10, top, old, new))
        self._apply(api10, top, new)
        self._tops_changed()

    def copy_reference_picks(self):
        top = self.active_top()
        if not top or not self._need_store():
            return
        n = 0
        for a in self.section:
            if (a, top) in self.picks:
                continue
            refs = [r for r in self.ref.for_well(a, [top])]
            if not refs:
                continue
            name, md, src = refs[0]
            p = self._new_pick(a, top, md, source="reference")
            p.comment = src
            self._change(a, top, p)
            n += 1
        self.iface.messageBar().pushInfo("Well Tops", tr("{} reference picks copied for {}").format(n, top))

    # =============================================================== wells
    def _transform(self, src_crs, dst_crs):
        return QgsCoordinateTransform(src_crs, dst_crs, QgsProject.instance())

    def add_well_feature(self, f):
        if not self._need_store():
            return
        d = self.dock
        lyr = d.well_layer.currentLayer()
        api_raw = _nv(f[d.api_field.currentField()])
        a10 = apimod.api10(api_raw)
        if not a10:
            self.iface.messageBar().pushWarning("Well Tops", tr("No API on that well"))
            return
        if a10 in self.section:
            self.iface.messageBar().pushInfo("Well Tops", tr("{} is already in the section").format(api_raw))
            return
        if not self.index.has(a10):
            self.iface.messageBar().pushWarning("Well Tops", tr("{}: no registered logs or LAS").format(api_raw))
            return
        w = self._well_from_feature(f, lyr)
        if self.section_line is not None:        # keep a projected section in order along its line
            t = self._along(w)
            k = 0
            while k < len(self.section) and self._along(self.wells[self.section[k]]) <= t:
                k += 1
            self.section.insert(k, a10)
        else:
            self.section.append(a10)
        if w.kb is None:
            self.resolve_kb([w])
        self.store.save_well(w)
        self._section_changed()

    def _well_from_feature(self, f, lyr):
        d = self.dock
        api_raw = _nv(f[d.api_field.currentField()])
        a10 = apimod.api10(api_raw)
        w = self.wells.get(a10)
        pt = f.geometry().asPoint()
        xy = self._transform(lyr.crs(), self.store_crs).transform(QgsPointXY(pt))
        ll = self._transform(lyr.crs(), QgsCoordinateReferenceSystem("EPSG:4326")).transform(QgsPointXY(pt))
        nf = d.name_field.currentField()
        if w is None:
            w = Well(api10=a10)
            self.wells[a10] = w
        w.api = str(api_raw)
        w.name = str(_nv(f[nf])) if nf and _nv(f[nf]) not in (None, "") else (w.name or apimod.pretty(a10))
        w.x, w.y, w.lon, w.lat = xy.x(), xy.y(), ll.x(), ll.y()
        return w

    # ------------------------------------------------------- box -> section
    def _along(self, w):
        (x0, y0), (x1, y1) = self.section_line
        L = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 or 1.0
        return ((w.x - x0) * (x1 - x0) + (w.y - y0) * (y1 - y0)) / L

    def _foot(self, w):
        (x0, y0), (x1, y1) = self.section_line
        L2 = ((x1 - x0) ** 2 + (y1 - y0) ** 2) or 1.0
        t = ((w.x - x0) * (x1 - x0) + (w.y - y0) * (y1 - y0)) / L2
        return QgsPointXY(x0 + t * (x1 - x0), y0 + t * (y1 - y0))

    def _box_toggled(self, on):
        canvas = self.iface.mapCanvas()
        if on:
            if self.dock.well_layer.currentLayer() is None or not self._need_store():
                self.dock.b_box.setChecked(False)
                if self.dock.well_layer.currentLayer() is None:
                    QMessageBox.information(self.dock, "Well Tops", tr("Choose the well spots layer first."))
                return
            if self.dock.b_pick_wells.isChecked():
                self.dock.b_pick_wells.setChecked(False)
            self._prev_box_tool = canvas.mapTool()
            canvas.setMapTool(self.box_tool)
            self.iface.messageBar().pushInfo("Well Tops", tr("Drag a box around the wells; the section runs along "
                                                            "its long axis. Right click or Esc to stop."))
        elif canvas.mapTool() is self.box_tool:
            prev = getattr(self, "_prev_box_tool", None)
            if prev is not None and prev is not self.box_tool:
                canvas.setMapTool(prev)
            else:
                canvas.unsetMapTool(self.box_tool)

    def section_from_box(self, rect, ask=True):
        """A section of the wells with logs in a box (canvas CRS), projected at right
        angles onto the centre line of the box's long axis."""
        from .maptools import BoxTool
        lyr = self.dock.well_layer.currentLayer()
        fld = self.dock.api_field.currentField()
        if lyr is None or not fld or not self._need_store():
            return 0
        ccrs = self.iface.mapCanvas().mapSettings().destinationCrs()
        to_lyr = self._transform(ccrs, lyr.crs())
        to_can = self._transform(lyr.crs(), ccrs)
        feats, seen = [], set()
        for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(to_lyr.transformBoundingBox(rect))):
            g = f.geometry()
            if g is None or g.isEmpty():
                continue
            if not rect.contains(to_can.transform(g.asPoint())):
                continue
            a10 = apimod.api10(_nv(f[fld]))
            if a10 and a10 not in seen and self.index.has(a10):
                seen.add(a10)
                feats.append(f)
        if not feats:
            self.iface.messageBar().pushWarning("Well Tops", tr("No wells with logs in the box"))
            return 0
        if ask and len(feats) > 40 and QMessageBox.question(
                self.dock, "Well Tops", tr("{} wells with logs in the box. Make a section of all of them?").format(
                    len(feats))) != QMessageBox.Yes:
            return 0
        a, b = BoxTool.axis_of(rect)
        to_store = self._transform(ccrs, self.store_crs)
        p0, p1 = to_store.transform(a), to_store.transform(b)
        self.section_line = ((p0.x(), p0.y()), (p1.x(), p1.y()))
        wells = [self._well_from_feature(f, lyr) for f in feats]
        self.resolve_kb([w for w in wells if w.kb is None])
        for w in wells:
            self.store.save_well(w)
        wells.sort(key=self._along)
        self.section = [w.api10 for w in wells]
        i = self.sdock.spacing.findData("distance")
        if i >= 0:
            self.sdock.spacing.setCurrentIndex(i)
        self._section_changed(fit=True)
        self.iface.messageBar().pushSuccess("Well Tops", tr("{} wells projected onto the section line").format(
            len(wells)))
        return len(wells)

    def _restore_section(self, apis):
        self.section = [a for a in apis if a in self.wells]
        self._section_changed(fit=True)

    def _section_changed(self, fit=False):
        self._section_changed_labels()
        self._show_overlay()
        self.refresh_columns(keep_view=not fit and len(self.section) > 1)
        self._save_settings()

    def _show_overlay(self):
        if self.store is None:
            return
        pts = [QgsPointXY(self.wells[a].x, self.wells[a].y) for a in self.section]
        tips = [f"{i + 1}. {self.wells[a].name}" for i, a in enumerate(self.section)]
        ct = self._transform(self.store_crs, self.iface.mapCanvas().mapSettings().destinationCrs())
        line = feet = None
        if self.section_line is not None:
            line = [QgsPointXY(*self.section_line[0]), QgsPointXY(*self.section_line[1])]
            feet = [self._foot(self.wells[a]) for a in self.section]
        self.overlay.show(pts, tips, ct, line=line, feet=feet)

    def _reordered(self):
        self.section = self.dock.well_order()
        self._section_changed()

    def clear_section(self):
        self.section = []
        self.section_line = None
        self._section_changed()

    def reverse_section(self):
        self.section.reverse()
        if self.section_line is not None:
            self.section_line = (self.section_line[1], self.section_line[0])
        self._section_changed()

    def remove_selected_wells(self):
        rm = {it.data(Qt.UserRole) for it in self.dock.wells.selectedItems()}
        self.section = [a for a in self.section if a not in rm]
        self._section_changed()

    def remove_well(self, api10):
        self.section = [a for a in self.section if a != api10]
        self._section_changed()

    def _pick_wells_toggled(self, on):
        canvas = self.iface.mapCanvas()
        if on:
            if self.dock.well_layer.currentLayer() is None or not self._need_store():
                self.dock.b_pick_wells.setChecked(False)
                if self.dock.well_layer.currentLayer() is None:
                    QMessageBox.information(self.dock, "Well Tops", tr("Choose the well spots layer first."))
                return
            self._prev_tool = canvas.mapTool()
            canvas.setMapTool(self.tool)
            self.iface.messageBar().pushInfo("Well Tops", tr("Click wells in section order; right click or Esc "
                                                            "to stop."))
        elif canvas.mapTool() is self.tool:
            prev = getattr(self, "_prev_tool", None)
            if prev is not None and prev is not self.tool:
                canvas.setMapTool(prev)
            else:
                canvas.unsetMapTool(self.tool)

    def _stop_picking(self):
        self.dock.b_pick_wells.setChecked(False)

    # ------------------------------------------------------ saved sections
    def _refresh_saved_sections(self):
        cur = self.dock.saved.currentText()
        self.dock.saved.clear()
        if self.store is not None:
            self.dock.saved.addItems(sorted(self.store.sections()))
        self.dock.saved.setCurrentText(cur)

    def save_section(self):
        if not self._need_store():
            return
        name = self.dock.saved.currentText().strip()
        if not name:
            name, ok = QInputDialog.getText(self.dock, tr("Save section"), tr("Name"))
            if not ok or not name.strip():
                return
            name = name.strip()
        import datetime as dt
        self.store.save_section(name, [self.wells[a] for a in self.section], self.sdock.datum.currentData(),
                                dt.datetime.now().isoformat(timespec="seconds"), line=self.section_line)
        self._refresh_saved_sections()
        self.dock.saved.setCurrentText(name)

    def load_section(self):
        if self.store is None:
            return
        secs = self.store.sections()
        name = self.dock.saved.currentText().strip()
        if name not in secs:
            return
        apis, datum = secs[name]
        i = self.sdock.datum.findData(datum)
        if i >= 0:
            self.sdock.datum.setCurrentIndex(i)
        self.section_line = self.store.section_line(name)
        self._restore_section(apis)

    def delete_section(self):
        name = self.dock.saved.currentText().strip()
        if self.store is not None and name in self.store.sections():
            self.store.delete_section(name)
            self._refresh_saved_sections()

    # ================================================================== KB
    def _kb_changed(self):
        self._kb_lookup = None
        self._save_settings()

    def _kb_table(self):
        d = self.dock
        lyr, fa, fe, fr = d.kb_layer.currentLayer(), d.kb_api.currentField(), d.kb_field.currentField(), \
            d.kb_ref.currentField()
        if lyr is None or not fa or not fe:
            return None, ""
        key = (lyr.id(), fa, fe, fr)
        if self._kb_key != key or self._kb_lookup is None:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                tab = {}
                attrs = [lyr.fields().indexOf(x) for x in (fa, fe, fr) if x]
                req = QgsFeatureRequest().setFlags(QgsFeatureRequest.NoGeometry).setSubsetOfAttributes(attrs)
                for f in lyr.getFeatures(req):
                    a = apimod.api10(_nv(f[fa]))
                    v = _nv(f[fe])
                    if not a or v in (None, "") or a in tab:
                        continue
                    try:
                        v = float(v)
                    except (TypeError, ValueError):
                        continue
                    if v == 0:
                        continue
                    tab[a] = (v, str(_nv(f[fr]) or "").strip() if fr else "")
            finally:
                QApplication.restoreOverrideCursor()
            self._kb_lookup, self._kb_key = tab, key
        return self._kb_lookup, f"layer:{lyr.name()}.{fe}"

    def resolve_kb(self, wells, force=False):
        """Fill w.kb for wells without one (or all when force)."""
        todo = [w for w in wells if force or w.kb is None]
        if not todo:
            return
        tab, src = self._kb_table()
        rest = []
        for w in todo:
            hit = tab.get(w.api10) if tab else None
            if hit:
                w.kb, w.kb_ref, w.kb_source = hit[0], hit[1], src
            else:
                rest.append(w)
        fb = self.dock.kb_fallback.currentData()
        off = self.dock.kb_offset.value()
        ref = "GL" if off == 0 else f"GL+{off:g}"
        if rest and fb == "dem":
            dem = self.dock.dem_layer.currentLayer()
            if dem is not None:
                k = FT_PER_M if self.dock.dem_units.currentText() == "m" else 1.0
                ct = self._transform(self.store_crs, dem.crs())
                for w in rest:
                    v, ok = dem.dataProvider().sample(ct.transform(QgsPointXY(w.x, w.y)), 1)
                    if ok and v == v:
                        w.kb, w.kb_ref, w.kb_source = v * k + off, ref, f"DEM:{dem.name()}"
        elif rest and fb == "3dep":
            from .core.elevation import ground_ft
            pts = [(w.lon, w.lat) for w in rest]
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                vals = ground_ft(pts)
            finally:
                QApplication.restoreOverrideCursor()
            for w, v in zip(rest, vals):
                if v is not None:
                    w.kb, w.kb_ref, w.kb_source = v + off, ref, "USGS 3DEP"
        missing = [w for w in todo if w.kb is None]
        if missing:
            self.iface.messageBar().pushWarning("Well Tops", tr("No KB for {}: set an elevation source "
                                                                "(Elevation group).").format(
                ", ".join(w.name or w.api10 for w in missing[:5])))

    def refresh_kb(self, force=True):
        if not self.section or self.store is None:
            return
        self._kb_lookup = None
        ws = [self.wells[a] for a in self.section]
        self.resolve_kb(ws, force=force)
        for w in ws:
            self.store.save_well(w)
            self.store.update_well_picks(w)
        self._reload_tops_layer()
        self.refresh_columns(keep_view=True)

    # ============================================================ columns
    def _datum_z(self, wells):
        lyr = self.sdock.surface.currentLayer()
        if lyr is None:
            for w in wells:
                w.datum_z = None
            return
        k = FT_PER_M if self.sdock.surface_units.currentText() == "m" else 1.0
        ct = self._transform(self.store_crs, lyr.crs())
        for w in wells:
            v, ok = lyr.dataProvider().sample(ct.transform(QgsPointXY(w.x, w.y)), 1)
            w.datum_z = v * k if ok and v == v else None

    def _window_for(self, a10):
        names = [d.name for d in self.defs]
        mds = [r[1] for r in self.ref.for_well(a10, names)] + [p.md for (a, _), p in self.picks.items() if a == a10]
        if not mds:
            return None
        return (min(mds) - 200, max(mds) + 200)

    def _choose_log(self, w):
        im = None
        if w.log_image:
            for x in self.index.logs_for(w.api10):
                if os.path.normcase(x.path) == os.path.normcase(w.log_image):
                    im = x
        if im is not None:
            sec = next((s for s in im.sections if s.index == w.log_section), None) or im.best_section(
                self._window_for(w.api10))
        else:
            im, sec = self.index.best(w.api10, self._window_for(w.api10))
        if im is not None:
            refine_from_result(im)
            w.log_image, w.log_section = im.path, sec.index
        return im, sec

    def refresh_columns(self, keep_view=False):
        if self.dock is None or self.store is None:
            return
        from .logview import Column
        datum = self.sdock.datum.currentData()
        self.view.datum = datum
        wells = [self.wells[a] for a in self.section]
        if datum == "flatten":
            self._datum_z(wells)
        cols, dist, prev = [], 0.0, None
        mode = self.sdock.logs_mode.currentData() or "both"
        styles = self.las_styles()
        for w in wells:
            if self.section_line is not None:
                dist = self._along(w)
            elif prev is not None:
                dist += ((w.x - prev.x) ** 2 + (w.y - prev.y) ** 2) ** 0.5
            prev = w
            im, sec = self._choose_log(w) if mode != "las" else (None, None)
            lg = self._choose_las(w) if mode != "raster" else None
            kb = f"KB {w.kb:,.0f} {w.kb_ref}".rstrip() if w.kb is not None else "no KB"
            c = Column(api10=w.api10, title=w.name or apimod.pretty(w.api10),
                       subtitle=f"{apimod.pretty(w.api10)}  {kb}", offset=w.offset(datum), dist=dist,
                       refs=self.ref.for_well(w.api10))
            if datum == "flatten" and w.datum_z is None and w.kb is not None:
                c.error = tr("no surface value")
            ranges = []
            if sec is not None:
                c.has_raster = True
                c.r_top, c.r_bottom = sec.top_md, sec.bottom_md
                ranges.append((sec.top_md, sec.bottom_md))
                c.note = sec.describe()
                c.key = (im.path, sec.top, sec.bottom, sec.left, sec.right)
                c.strip = self.strips.get(c.key)
                c._todo = (im, sec) if c.strip is None else None
            if lg is not None:
                fams = lg.families(self.aliases)
                c.las_tracks = lasdisplay.resolve(styles, fams, lg.mnemonics())
                if not any(c.las_tracks):         # none of the display curves: show the first curve
                    m0 = next((m for m in lg.mnemonics()), None)
                    if m0:
                        c.las_tracks = [[(lasdisplay.CurveStyle(curve=m0, lo=float("nan"), hi=float("nan"),
                                                                color="#444444"), m0)]]
                shown = [m for row in c.las_tracks for _, m in row]
                c.las_note = "LAS " + " ".join(shown[:4]) if shown else "LAS (no curves)"
                c.las_key = lg.path
                c.las = self.las_cache.get(lg.path)
                if c.las is not None:
                    self._auto_scale(c)
                ranges.append((lg.top_md, lg.bottom_md))
            if ranges:
                c.md_top = min(a for a, _ in ranges)
                c.md_bottom = max(b for _, b in ranges)
            else:
                c.error = tr("no log")
            c.status = w.status
            cols.append(c)
        self._zone_columns(cols, wells)
        self.view.set_columns(cols, keep_view=keep_view)
        for c in cols:
            if getattr(c, "_todo", None):
                self._load_strip(c.api10, *c._todo, c.key)
            if c.las_key and c.las is None:
                lg = next((x for x in self.index.las_for(c.api10) if x.path == c.las_key), None)
                if lg is not None:
                    self._load_las(c.api10, lg)
        self.view.set_tops(self.defs, self._pick_mds(), self.active_top())
        if not keep_view:
            self.zoom_to_active(quiet=True)

    def _load_strip(self, api10, im, sec, key):
        if key in self._loading:
            return
        self._loading.add(key)

        def done(strip, err):
            self._loading.discard(key)
            c = self.view.column(api10)
            if err is not None or strip is None:
                if c is not None:
                    c.error = f"{type(err).__name__}: {err}" if err else tr("can't read")
                    self.view.update_column(api10)
                return
            self.strips[key] = strip
            total = sum(s.nbytes for s in self.strips.values())
            while total > STRIP_CACHE_BYTES and len(self.strips) > 1:
                _, old = self.strips.popitem(last=False)
                total -= old.nbytes
            if c is not None and c.key == key:
                c.strip = strip
                self.view.update_column(api10)
        self._run(tr("Well Tops: reading {}").format(os.path.basename(im.path)), lambda: load_strip(im, sec), done)

    # ---------------------------------------------------------------- LAS
    @property
    def aliases(self):
        if self._aliases is None:
            self._aliases = Aliases(os.path.join(cache_dir(), "las_aliases.csv"))
        return self._aliases

    def las_styles(self):
        txt = QgsSettings().value("welltops/las_display", "", str)
        return lasdisplay.from_json(txt) if txt else list(lasdisplay.DEFAULT)

    def _logs_mode_changed(self, *a):
        self._save_settings()
        self.refresh_columns(keep_view=True)

    def _choose_las(self, w):
        logs = self.index.las_for(w.api10)
        if not logs:
            return None
        if w.las_path:
            for lg in logs:
                if os.path.normcase(lg.path) == os.path.normcase(w.las_path):
                    return lg
        want = {s.curve.upper() for s in self.las_styles()}
        win = self._window_for(w.api10)

        def score(lg):
            fams = lg.families(self.aliases)
            have = len(want & ({k.upper() for k in fams} | {m.upper() for m in lg.mnemonics()}))
            ov = 0.0
            if win:
                ov = max(0.0, min(lg.bottom_md, win[1]) - max(lg.top_md, win[0]))
            return (have, ov > 0, ov, lg.bottom_md - lg.top_md)
        return max(logs, key=score)

    def _auto_scale(self, c):
        """Curves without a display range, or whose values hardly use the set range
        (e.g. old GR in ug Ra-eq/ton, 0-15), get their own 1-99 % range."""
        import dataclasses
        import numpy as np
        notes = []
        for row in c.las_tracks:
            for k, (st, m) in enumerate(row):
                v = c.las.curves.get(m)
                ok = v is not None and np.isfinite(v).sum() > 10
                unset = st.lo != st.lo or st.hi != st.hi             # NaN: not set
                if not ok:
                    if unset:
                        row[k] = (dataclasses.replace(st, lo=0.0, hi=1.0), m)
                    continue
                lo, hi = (float(x) for x in np.nanpercentile(v, (1, 99)))
                if not unset:
                    f = (lambda x: math.log10(max(x, 1e-6))) if st.log else (lambda x: x)
                    a, b = sorted((f(st.lo), f(st.hi)))
                    span = (b - a) or 1.0
                    used = min(f(hi), b) - max(f(lo), a)
                    if used >= 0.12 * span:
                        continue
                    notes.append(f"{m} {lo:g}-{hi:g}")
                if hi <= lo:
                    hi = lo + 1.0
                row[k] = (dataclasses.replace(st, lo=lo, hi=hi), m)
        if notes:
            c.las_note = (c.las_note or "LAS") + "  (auto-scaled " + ", ".join(notes) + ")"

    def _load_las(self, api10, lg):
        key = lg.path
        if key in self._las_loading:
            return
        self._las_loading.add(key)

        def done(data, err):
            self._las_loading.discard(key)
            c = self.view.column(api10)
            if err is not None or data is None:
                if c is not None:
                    c.las_note = f"LAS: {type(err).__name__}: {err}" if err else "LAS: can't read"
                    self.view.update_column(api10)
                return
            self.las_cache[key] = data
            total = sum(x.nbytes for x in self.las_cache.values())
            while total > LAS_CACHE_BYTES and len(self.las_cache) > 1:
                _, old = self.las_cache.popitem(last=False)
                total -= old.nbytes
            if c is not None and c.las_key == key:
                c.las = data
                self._auto_scale(c)
                self.view.update_column(api10)
        self._run(tr("Well Tops: reading {}").format(os.path.basename(lg.path)), lambda: read_data(lg), done)

    def _use_las(self, api10, path):
        w = self.wells[api10]
        w.las_path = path
        if self.store is not None:
            self.store.save_well(w)
        self.refresh_columns(keep_view=True)

    def las_display_dialog(self, run=True):
        from .lasdialog import LasDisplayDialog
        curves = []
        for a in self.section:
            for lg in self.index.las_for(a):
                curves += [tuple(c) for c in lg.curves]
        dlg = LasDisplayDialog(self.las_styles(), self.aliases, curves, self.sdock)
        dlg.accepted.connect(lambda: self._las_display_accepted(dlg))
        if run:
            dlg.exec_()
        return dlg

    def _las_display_accepted(self, dlg):
        QgsSettings().setValue("welltops/las_display", lasdisplay.to_json(dlg.styles()))
        self.aliases.save_user(dlg.user_aliases())
        self.refresh_columns(keep_view=True)

    # -------------------------------------------------------------- status
    def set_status(self, api10, status):
        w = self.wells.get(api10)
        if w is None:
            return
        import datetime as dt
        w.status = status
        w.status_by = self.dock.interpreter.text().strip() if status else ""
        w.status_at = dt.datetime.now().isoformat(timespec="seconds") if status else ""
        if self.store is not None:
            self.store.save_well(w)
        c = self.view.column(api10)
        if c is not None:
            c.status = status
            self.view.viewport().update()
        self._section_changed_labels()
        out = self._wwl_layer()
        if out is not None:
            i = out.fields().indexOf("status")
            j = out.fields().indexOf("status_by")
            if i >= 0:
                req = QgsFeatureRequest().setFilterExpression(f"\"api10\" = '{api10}'").setNoAttributes()
                req.setFlags(QgsFeatureRequest.NoGeometry)
                ch = {}
                for f in out.getFeatures(req):
                    ch[f.id()] = {i: status}
                    if j >= 0:
                        ch[f.id()][j] = w.status_by
                if ch:
                    out.dataProvider().changeAttributeValues(ch)
                    out.triggerRepaint()

    def toggle_checked(self, api10):
        w = self.wells.get(api10)
        if w is not None:
            self.set_status(api10, "" if w.status == "checked" else "checked")

    def _section_changed_labels(self):
        mark = {"checked": "✓ ", "in progress": "… ", "skip": "✗ "}
        rows = [(a, f"{mark.get(self.wells[a].status, '')}{i + 1}. {self.wells[a].name}  ({apimod.pretty(a)})")
                for i, a in enumerate(self.section)]
        self.dock.set_wells(rows)

    # ---------------------------------------------------------------- zone
    def zone_tops(self):
        t = self.dock.zone_tops() if self.dock is not None else []
        return t or ([self.active_top()] if self.active_top() else [])

    def _zone_item_changed(self, it):
        if it.column() != 3:
            return
        self.dock._zone = set(self.dock.zone_tops())
        self._save_settings()
        self.refresh_columns(keep_view=True)

    def _well_lonlat(self):
        """{api10: (lon, lat)} of the well layer (cached)."""
        lyr = self.dock.well_layer.currentLayer()
        fld = self.dock.api_field.currentField()
        if lyr is None or not fld:
            return {}
        key = (lyr.id(), lyr.subsetString(), fld, lyr.featureCount())
        if self._wellxy is not None and self._wellxy[0] == key:
            return self._wellxy[1]
        ct = self._transform(lyr.crs(), QgsCoordinateReferenceSystem("EPSG:4326"))
        out = {}
        idx = lyr.fields().indexOf(fld)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for f in lyr.getFeatures(QgsFeatureRequest().setSubsetOfAttributes([idx])):
                a = apimod.api10(_nv(f[fld]))
                g = f.geometry()
                if not a or a in out or g is None or g.isEmpty():
                    continue
                try:
                    p = ct.transform(g.asPoint())
                except Exception:  # noqa: BLE001
                    p = None                                  # can't transform: leave the well out
                if p is not None:
                    out[a] = (p.x(), p.y())
        finally:
            QApplication.restoreOverrideCursor()
        self._wellxy = (key, out)
        return out

    def _zone_model(self, tops):
        xy = self._well_lonlat()
        kbt, _ = self._kb_table()
        kbt = kbt or {}
        key = (tuple(tops), self._picks_ver, id(self.ref), self._kb_key,
               self._wellxy[0] if self._wellxy else None)
        if self._zone_cache is not None and self._zone_cache[0] == key:
            return self._zone_cache[1]
        want = set(tops)
        controls = {t: [] for t in tops}
        used = set()
        for (a, t), p in self.picks.items():
            if t in want:
                w = self.wells.get(a)
                if w is not None and w.kb is not None and w.lon is not None:
                    controls[t].append((w.lon, w.lat, w.kb - p.md))
                    used.add((a, t))
        for a, rows in self.ref.by_api.items():
            ll = xy.get(a)
            kb = kbt.get(a)
            if ll is None or kb is None:
                continue
            for name, md, _src in rows:
                if name in want and (a, name) not in used:
                    controls[name].append((ll[0], ll[1], kb[0] - md))
                    used.add((a, name))
        lats = [p[1] for v in controls.values() for p in v] or [38.0]
        model = ZoneModel.build(controls, sum(lats) / len(lats))
        self._zone_cache = (key, model)
        return model

    def _intervals(self, a10):
        out = []
        for im in self.index.logs_for(a10):
            out += [(s.top_md, s.bottom_md) for s in im.sections]
        out += [(lg.top_md, lg.bottom_md) for lg in self.index.las_for(a10)]
        return out

    def zone_of(self, a10, tops, model, lon=None, lat=None, kb=None):
        """(zone, note, {top: (md, how, spread)})."""
        refs = {n: md for n, md, _ in self.ref.for_well(a10, tops)}
        exp = {}
        for t in tops:
            p = self.picks.get((a10, t))
            exp[t] = model.expected(t, lon, lat, kb, own_md=p.md if p else None, ref_md=refs.get(t))
        z, note = judge(exp, self._intervals(a10), ZONE_MARGIN_FT)
        return z, note, exp

    def _zone_columns(self, cols, wells):
        tops = self.zone_tops()
        if not tops or not cols:
            return
        try:
            model = self._zone_model(tops)
        except Exception as e:  # noqa: BLE001
            log(f"zone: {e}", Qgis.Warning)
            return
        colors = {d.name: d.color for d in self.defs}
        for c, w in zip(cols, wells):
            z, note, exp = self.zone_of(w.api10, tops, model, w.lon, w.lat, w.kb)
            c.zone, c.zone_note = z, ("out of zone? " + note if z == "out" else note if z == "partial" else "")
            c.expected = [(t, e[0], colors.get(t, "#888888")) for t, e in exp.items()
                          if e[0] is not None and e[1] != "pick"]

    def _layout_changed(self, *a):
        self.view.col_width = float(self.sdock.width.value())
        self.view.spacing = self.sdock.spacing.currentData()
        self.view.relayout()

    def _refs_changed(self, *a):
        self.view.show_refs = self.sdock.refs.isChecked()
        self.view.ref_all = self.sdock.refs_all.isChecked()
        self.view.set_tops(self.defs, self._pick_mds(), self.active_top())

    def zoom_to_active(self, quiet=False):
        top = self.active_top()
        ys = []
        for c in self.view.columns:
            if c.offset is None:
                continue
            p = self.picks.get((c.api10, top))
            if p is not None:
                ys.append(p.md + c.offset)
            else:
                ys += [md + c.offset for name, md, _ in c.refs if name == top]
        if ys:
            self.view.zoom_to_depths(min(ys) - 250, max(ys) + 250)
        elif not quiet:
            self.view.fit()

    # =========================================================== hover/menu
    def _hovered(self, api10, md):
        if not api10:
            self.sdock.readout.setText("")
            self.overlay.show_hover(None)
            return
        w = self.wells.get(api10)
        if w is None:
            return
        txt = f"{w.name}  {apimod.pretty(api10)}   MD {md:,.1f} ft"
        if w.kb is not None:
            txt += f"   elev {w.kb - md:,.1f} ft"
        near = [(abs(m - md), n, m) for n, m, _ in self.ref.for_well(api10)]
        if near:
            _, n, m = min(near)
            txt += f"   nearest ref: {n} {m:,.0f}"
        self.sdock.readout.setText(txt)
        self.overlay.show_hover(self.section.index(api10) if api10 in self.section else None)

    def _column_menu(self, api10, md, top, gpos):
        w = self.wells.get(api10)
        if w is None:
            return
        m = QMenu(self.sdock)
        act = self.active_top()
        if act:
            m.addAction(tr("Pick {} here ({:,.1f} ft)").format(act, md), lambda: self.pick_at(api10, md))
        if top:
            p = self.picks.get((api10, top))
            m.addAction(tr("Delete pick: {}").format(top), lambda: self.delete_pick(api10, top))
            qm = m.addMenu(tr("Quality of {}").format(top))
            for q, label in ((3, tr("good")), (2, tr("fair")), (1, tr("poor")), (0, tr("unset"))):
                a = qm.addAction(label, lambda q=q: self._set_quality(api10, top, q))
                a.setCheckable(True)
                a.setChecked(p is not None and p.quality == q)
            m.addAction(tr("Comment on {}…").format(top), lambda: self._comment(api10, top))
        m.addSeparator()
        lm = m.addMenu(tr("Log"))
        for im in self.index.logs_for(api10):
            for s in im.sections:
                a = lm.addAction(f"{im.name}: {s.describe()}",
                                 lambda im=im, s=s: self._use_log(api10, im.path, s.index))
                a.setCheckable(True)
                a.setChecked(os.path.normcase(im.path) == os.path.normcase(w.log_image) and s.index == w.log_section)
        m.addAction(tr("Edit depth registration…"), lambda: self.edit_registration(api10, md))
        files = []
        for im in self.index.logs_for(api10):
            if os.path.normcase(im.path) == os.path.normcase(w.log_image or ""):
                files = calibedit.calibration_files(im)
        if files:
            fm = m.addMenu(tr("Open registration file"))
            for f in files:
                fm.addAction(os.path.basename(f), lambda f=f: self._open_file(f))
        m.addAction(tr("Open image file"), lambda: self._open_file(w.log_image))
        las = self.index.las_for(api10)
        if las:
            cur = self._choose_las(w)
            lsm = m.addMenu(tr("LAS file"))
            for lg in las:
                a = lsm.addAction(f"{lg.name}: {lg.describe()}", lambda lg=lg: self._use_las(api10, lg.path))
                a.setCheckable(True)
                a.setChecked(cur is not None and lg.path == cur.path)
            lsm.addSeparator()
            if cur is not None:
                lsm.addAction(tr("Open LAS file"), lambda: self._open_file(cur.path))
            lsm.addAction(tr("LAS display…"), lambda *_: self.las_display_dialog())
        sm = m.addMenu(tr("Status: {}").format(STATUS_LABEL.get(w.status, w.status)))
        for st in STATUSES:
            a = sm.addAction(STATUS_LABEL[st], lambda st=st: self.set_status(api10, st))
            a.setCheckable(True)
            a.setChecked(w.status == st)
        if w.status_at:
            sm.addSeparator()
            sm.addAction(tr("set {} by {}").format(w.status_at.replace("T", " "), w.status_by or "?")).setEnabled(False)
        kbm = m.addMenu(tr("KB: {}").format(f"{w.kb:,.1f} ft {w.kb_ref} ({w.kb_source})" if w.kb is not None
                                            else tr("none")))
        kbm.addAction(tr("Set KB…"), lambda: self._set_kb(api10))
        m.addSeparator()
        m.addAction(tr("Remove well from section"), lambda: self.remove_well(api10))
        m.exec_(gpos)

    def _set_quality(self, api10, top, q):
        p = self.picks.get((api10, top))
        if p is None:
            return
        from dataclasses import replace
        self._change(api10, top, replace(p, quality=q))

    def _comment(self, api10, top):
        p = self.picks.get((api10, top))
        if p is None:
            return
        txt, ok = QInputDialog.getText(self.sdock, tr("Comment"), top, text=p.comment)
        if ok:
            from dataclasses import replace
            self._change(api10, top, replace(p, comment=txt))

    def _use_log(self, api10, path, index):
        w = self.wells[api10]
        w.log_image, w.log_section = path, index
        if self.store is not None:
            self.store.save_well(w)
        self.refresh_columns(keep_view=True)

    def _set_kb(self, api10):
        w = self.wells[api10]
        v, ok = QInputDialog.getDouble(self.sdock, tr("KB elevation"), tr("{} KB (ft above sea level)").format(w.name),
                                       w.kb if w.kb is not None else 0.0, -1000, 20000, 1)
        if ok:
            w.kb, w.kb_ref, w.kb_source = v, "KB", "manual"
            self.store.save_well(w)
            self.store.update_well_picks(w)
            self._reload_tops_layer()
            self.refresh_columns(keep_view=True)

    # =========================================================== registration
    def _registry_path(self):
        return os.path.join(cache_dir(), "edited_registrations.txt")

    def _edited_registrations(self) -> list:
        """[(LIC/DRA file, image)] saved from the registration editor: read by every
        rebuild, even when they lie outside the log folders."""
        out = []
        try:
            with open(self._registry_path(), encoding="utf-8") as f:
                for ln in f:
                    parts = ln.rstrip("\n").split("\t")
                    if parts and parts[0].strip():
                        out.append((parts[0].strip(), parts[1].strip() if len(parts) > 1 else ""))
        except OSError:
            pass
        return out

    def _remember_registration(self, path, image=""):
        have = self._edited_registrations()
        if os.path.normcase(path) not in {os.path.normcase(p) for p, _ in have}:
            with open(self._registry_path(), "a", encoding="utf-8") as f:
                f.write(f"{path}\t{image}\n")

    def _image_loader(self, path, width, height, done):
        from .regedit import load_image
        self._run(tr("Well Tops: reading {}").format(os.path.basename(path)),
                  lambda: load_image(path, width, height), done)

    def edit_registration(self, api10=None, md=None):
        """Open the depth registration editor for the log shown for a well."""
        if api10 is None:
            api10 = self._registration_target()
            if api10 is None:
                return None
        w = self.wells.get(api10)
        if w is None:
            return None
        im, sec = self._choose_log(w)
        if im is None:
            QMessageBox.information(self.sdock, tr("Depth registration"),
                                    tr("{} has no registered log in the index.").format(w.name or api10))
            return None
        try:
            cal = calibedit.from_logimage(im)
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc(), Qgis.Warning)
            QMessageBox.warning(self.sdock, tr("Depth registration"), tr("Can't read the registration: {}").format(e))
            return None
        if not cal.well:
            cal.well = apimod.pretty(api10)
        n = sum(1 for (a, _), p in self.picks.items()
                if a == api10 and os.path.normcase(p.log_image or w.log_image or "") == os.path.normcase(im.path))
        from .regedit import RegEditDialog
        dlg = RegEditDialog(cal, title=f"{w.name}  {apimod.pretty(api10)}", n_picks=n,
                            loader=self._image_loader, parent=self.iface.mainWindow(), focus_md=md)
        if sec is not None:
            i = next((k for k, s in enumerate(cal.sections) if abs(s.top - sec.top) < 5), None)
            if i is not None:
                dlg.view.sel = i
                dlg._refresh()
        state = {"im": im}
        dlg.saved.connect(lambda c, written, move: self._registration_saved(api10, state, c, written, move))
        dlg.finished.connect(lambda *a: self._reg_dialogs.remove(dlg) if dlg in self._reg_dialogs else None)
        self._reg_dialogs.append(dlg)
        dlg.show()
        return dlg

    def _registration_target(self):
        if not self.section:
            QMessageBox.information(self.sdock, tr("Depth registration"), tr("Add wells to the section first."))
            return None
        if len(self.section) == 1:
            return self.section[0]
        names = [f"{self.wells[a].name}  {apimod.pretty(a)}" for a in self.section]
        item, ok = QInputDialog.getItem(self.sdock, tr("Depth registration"), tr("Edit the log of"), names, 0, False)
        return self.section[names.index(item)] if ok else None

    def _registration_saved(self, api10, state, cal, written, move):
        old = state["im"]
        path = written.get("lic") or written.get("dra")
        new = (read_lic if path.lower().endswith(".lic") else read_dra)(path, old.path)
        if new is None:
            self.iface.messageBar().pushWarning("Well Tops", tr("Saved, but can't read back {}").format(path))
            return
        new.api, new.api10 = old.api, old.api10
        self.index.add(new, replace=True)
        state["im"] = new
        for p in written.values():
            self._remember_registration(p, old.path)
        folders = self.dock.folder_list() if self.dock is not None else []
        if folders:
            try:
                self.index.save(index_cache_path(folders))
            except Exception as e:  # noqa: BLE001
                log(f"index cache: {e}", Qgis.Warning)
        for k in [k for k in self.strips if os.path.normcase(k[0]) == os.path.normcase(old.path)]:
            del self.strips[k]
        moved = 0
        if move:
            from dataclasses import replace
            w = self.wells.get(api10)
            for (a, top), p in list(self.picks.items()):
                if a != api10 or os.path.normcase(p.log_image or (w.log_image if w else "") or "") != \
                        os.path.normcase(old.path):
                    continue
                md2 = calibedit.moved_md(p.md, old, new, p.log_section)
                if md2 is not None and abs(md2 - p.md) >= 0.05:
                    self._change(api10, top, replace(p, md=round(md2, 1)))
                    moved += 1
        self.refresh_columns(keep_view=True)
        msg = tr("Registration saved: {}").format(", ".join(os.path.basename(p) for p in written.values()))
        if moved:
            msg += tr("; {} pick(s) moved with the image").format(moved)
        self.iface.messageBar().pushSuccess("Well Tops", msg)

    @staticmethod
    def _open_file(path):
        if path and os.path.exists(path):
            from qgis.PyQt.QtCore import QUrl
            from qgis.PyQt.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
