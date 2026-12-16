"""Plugin entry: toolbar/menu action, the control dock and section view, map
overlays, and the Processing provider."""
from __future__ import annotations

import os
import traceback

from qgis.core import (QgsApplication, QgsCoordinateTransform, QgsMessageLog,
                       QgsPointXY, QgsProject, QgsVectorLayer, Qgis)
from qgis.PyQt.QtCore import QCoreApplication, Qt, QTimer
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QApplication, QFileDialog, QMessageBox

from .config import SectionConfig

HERE = os.path.dirname(__file__)
PROJECT_SCOPE = "xsec_sections"


def tr(s):
    return QCoreApplication.translate("XsecPlugin", s)


def log(msg, level=Qgis.Info):
    QgsMessageLog.logMessage(msg, "Xsec", level)


class XsecPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.help_action = None
        self.dock = None
        self.view = None
        self.overlay = None
        self.tool = None
        self.provider = None
        self.result = None
        self._prev_tool = None
        self._timer = None

    # ------------------------------------------------------------ setup
    def initProcessing(self):  # noqa: N802
        from .processing_provider.provider import XsecProvider
        self.provider = XsecProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def initGui(self):  # noqa: N802
        self.initProcessing()
        self.action = QAction(QIcon(os.path.join(HERE, "icon.svg")), tr("Xsec cross sections"),
                              self.iface.mainWindow())
        self.action.setCheckable(True)
        self.action.setToolTip(tr("Geologic cross sections from rasters, point clouds and meshes"))
        self.action.toggled.connect(self.toggle)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToRasterMenu(tr("&Xsec"), self.action)
        self.help_action = QAction(tr("Xsec help"), self.iface.mainWindow())
        self.help_action.triggered.connect(self.show_help)
        self.iface.addPluginToRasterMenu(tr("&Xsec"), self.help_action)
        QgsProject.instance().readProject.connect(self._project_read)
        QgsProject.instance().cleared.connect(self._project_cleared)

    def unload(self):
        if self._timer is not None:
            self._timer.stop()
            try:
                self._timer.timeout.disconnect(self.update_section)
            except TypeError:
                pass
        for sig, slot in ((QgsProject.instance().readProject, self._project_read),
                          (QgsProject.instance().cleared, self._project_cleared),
                          (self.iface.mapCanvas().destinationCrsChanged, self._show_overlay)):
            try:
                sig.disconnect(slot)
            except TypeError:
                pass
        if self.dock is not None:
            try:
                QgsProject.instance().crsChanged.disconnect(self.dock.update_crs_label)
            except TypeError:
                pass
        if self.tool is not None:
            self.tool.reset()
            self.iface.mapCanvas().scene().removeItem(self.tool.band)
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
        if self.tool is not None and self.iface.mapCanvas().mapTool() is self.tool:
            self.iface.mapCanvas().unsetMapTool(self.tool)
        if self.overlay is not None:
            self.overlay.remove()
        for d in (self.dock, self.view):
            if d is not None:
                self.iface.removeDockWidget(d)
                d.deleteLater()
        if self.action is not None:
            self.iface.removePluginRasterMenu(tr("&Xsec"), self.action)
            self.iface.removePluginRasterMenu(tr("&Xsec"), self.help_action)
            self.iface.removeToolBarIcon(self.action)

    def show_help(self):
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.join(HERE, "README.md")))

    def _ensure_ui(self):
        if self.dock is not None:
            return
        from .dock import XsecDock
        from .maptools import DrawLineTool, SectionOverlay
        from .sectionview import SectionView
        canvas = self.iface.mapCanvas()
        self.dock = XsecDock(self.iface, self.iface.mainWindow())
        self.view = SectionView(self.iface.mainWindow())
        self.iface.addDockWidget(Qt.RightDockWidgetArea, self.dock)
        self.iface.addDockWidget(Qt.BottomDockWidgetArea, self.view)
        self.overlay = SectionOverlay(canvas)
        canvas.destinationCrsChanged.connect(self._show_overlay)
        self.tool = DrawLineTool(canvas)
        self.tool.finished.connect(self._drawn)
        self.tool.cancelled.connect(self._restore_tool)
        self.dock.drawRequested.connect(self._start_draw)
        self.dock.updateRequested.connect(self.update_section)
        self.dock.exportFigureRequested.connect(self.export_figure)
        self.dock.exportGpkgRequested.connect(self.export_gpkg)
        self.dock.configChanged.connect(self._config_changed)
        self.view.sectionChanged.connect(lambda n: self.draw_current())
        self.view.veChanged.connect(self._ve_changed)
        self.view.hovered.connect(self._hovered)
        self.dock.visibilityChanged.connect(self._dock_visibility)
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self.update_section)
        self._project_read()
        self.view.show_message(tr("Draw a section line or pick a line layer, add inputs, then "
                                  "press Update section."))

    def toggle(self, on):
        if on:
            from .switch import close_other
            close_other(self.iface, "xsec_sections", "welltops")
            self._ensure_ui()
            self.dock.show()
            self.view.show()
        elif self.dock is not None:
            self.dock.hide()
            self.view.hide()
            self.overlay.clear()

    def _dock_visibility(self, vis):
        if self.action is not None and not vis and self.action.isChecked() and not self.dock.isVisible():
            self.action.blockSignals(True)
            self.action.setChecked(False)
            self.action.blockSignals(False)

    # ---------------------------------------------------------- project
    def _project_read(self, *a):
        if self.dock is None:
            return
        txt, ok = QgsProject.instance().readEntry(PROJECT_SCOPE, "config", "")
        try:
            cfg = SectionConfig.from_json(txt) if ok and txt else SectionConfig()
        except Exception:  # noqa: BLE001
            cfg = SectionConfig()
        self.dock.set_config(cfg)
        self.result = None
        self.overlay.clear()

    def _project_cleared(self):
        if self.dock is not None:
            self.dock.set_config(SectionConfig())
            self.result = None
            self.overlay.clear()
            self.view.show_message("")

    def _save_to_project(self):
        QgsProject.instance().writeEntry(PROJECT_SCOPE, "config", self.dock.cfg.to_json())

    def _config_changed(self):
        self._save_to_project()
        if self.dock.k_auto.isChecked():
            self._timer.start()

    # ------------------------------------------------------------- draw
    def _start_draw(self):
        canvas = self.iface.mapCanvas()
        self._prev_tool = canvas.mapTool()
        canvas.setMapTool(self.tool)
        self.iface.messageBar().pushInfo("Xsec", tr("Click the section vertices; right click to finish."))

    def _restore_tool(self):
        canvas = self.iface.mapCanvas()
        if self._prev_tool is not None and self._prev_tool is not self.tool:
            canvas.setMapTool(self._prev_tool)
        else:
            canvas.unsetMapTool(self.tool)

    def _drawn(self, pts):
        crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        self.dock.set_drawn([(p.x(), p.y()) for p in pts], crs)
        self._restore_tool()
        self._save_to_project()
        self.update_section()

    # ----------------------------------------------------------- update
    def update_section(self):
        from . import runner
        cfg = self.dock.collect()
        self._save_to_project()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            res = runner.build(cfg)
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            self.result = None
            self.view.show_message(str(e))
            if not isinstance(e, ValueError):
                log(traceback.format_exc(), Qgis.Critical)
                self.iface.messageBar().pushCritical("Xsec", f"{type(e).__name__}: {e}")
            return
        QApplication.restoreOverrideCursor()
        self.result = res
        for m in res.messages:
            self.iface.messageBar().pushWarning("Xsec", m)
            log(m, Qgis.Warning)
        for s in res.sections:
            log(runner.summary(s))
        names = [s.name for s in res.sections]
        self.view.set_sections(names, self.view.current_name())
        self.view.set_ve(cfg.ve)
        self._show_overlay()
        self.draw_current()

    def _canvas_transform(self):
        if self.result is None:
            return None
        dst = self.iface.mapCanvas().mapSettings().destinationCrs()
        return None if dst == self.result.crs else QgsCoordinateTransform(self.result.crs, dst, QgsProject.instance())

    def _show_overlay(self):
        if self.result is None:
            return
        slabs = [cs.halfwidth for s in self.result.sections for cs in s.clouds]
        self.overlay.show_paths([(s.name, s.path.xy) for s in self.result.sections],
                                max(slabs) if slabs else 0.0, self._canvas_transform())

    def _current_section(self):
        if self.result is None or not self.result.sections:
            return None
        name = self.view.current_name()
        for s in self.result.sections:
            if s.name == name:
                return s
        return self.result.sections[0]

    def draw_current(self):
        from . import runner
        sec = self._current_section()
        if sec is None:
            return
        cfg = self.dock.cfg
        try:
            self.view.draw(lambda ax: runner.plot(self.result, sec, ax, cfg, adjustable="datalim"),
                           self.result, sec,
                           self.result.k, cfg.zunits)
        except Exception as e:  # noqa: BLE001
            log(traceback.format_exc(), Qgis.Critical)
            self.view.show_message(f"{type(e).__name__}: {e}")

    def _ve_changed(self, v):
        self.dock.s_ve.setValue(v)
        self.dock.cfg.ve = v
        self._save_to_project()
        self.draw_current()

    def _hovered(self, sec, d, z):
        if sec is None:
            self.overlay.show_hover(None)
            return
        x, y = sec.path.interpolate([d])
        self.overlay.show_hover(QgsPointXY(float(x[0]), float(y[0])), self._canvas_transform())

    # ----------------------------------------------------------- export
    def _need_result(self):
        if self.result is None:
            self.update_section()
        return self.result is not None

    def export_figure(self):
        if not self._need_result():
            return
        from . import runner
        f, flt = QFileDialog.getSaveFileName(self.dock, tr("Export section figures"),
                                             self.dock._last_dir(),
                                             "SVG (*.svg);;PNG (*.png);;PDF (*.pdf)")
        if not f:
            return
        self.dock._remember_dir(f)
        base, ext = os.path.splitext(f)
        if not ext:
            ext = "." + flt.split("*.")[-1].rstrip(")")
        from matplotlib.figure import Figure
        from . import qgis_io as qio
        cfg = self.dock.cfg
        written = []
        many = len(self.result.sections) > 1
        for sec in self.result.sections:
            fig = Figure(figsize=(16, 8))
            ax = fig.add_subplot(111)
            runner.plot(self.result, sec, ax, cfg)
            out = f"{base}_{qio.safe_name(sec.name)}{ext}" if many else f"{base}{ext}"
            fig.savefig(out, dpi=200, bbox_inches="tight")
            written.append(out)
        self.iface.messageBar().pushSuccess("Xsec", tr("Wrote ") + ", ".join(written))

    def export_gpkg(self):
        if not self._need_result():
            return
        from . import qgis_io as qio
        from . import runner
        f, _ = QFileDialog.getSaveFileName(self.dock, tr("Export GeoPackage"), self.dock._last_dir(),
                                           "GeoPackage (*.gpkg)")
        if not f:
            return
        if not f.lower().endswith(".gpkg"):
            f += ".gpkg"
        self.dock._remember_dir(f)
        tables, specs = runner.export_tables(self.result, self.dock.cfg)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            mem = qio.feature_layers_to_memory(tables, specs, self.result.crs)
            uris = qio.write_gpkg(mem, f)
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            log(traceback.format_exc(), Qgis.Critical)
            QMessageBox.critical(self.dock, "Xsec", str(e))
            return
        QApplication.restoreOverrideCursor()
        add = QMessageBox.question(self.dock, "Xsec",
                                   tr("Wrote {}.\nAdd the map layers to the project?").format(f))
        if add == QMessageBox.Yes:
            add_gpkg_layers(f, uris, specs)
        self.iface.messageBar().pushSuccess("Xsec", tr("Wrote ") + f)


def add_gpkg_layers(path, uris, specs, project=None):
    """Add the map-space layers of an export to the project in a group."""
    project = project or QgsProject.instance()
    root = project.layerTreeRoot()
    group = root.insertGroup(0, "Xsec " + os.path.splitext(os.path.basename(path))[0])
    order = ["labels", "lines", "cloud_points", "traces", "contacts", "bodies", "units"]
    for name in order:
        if name in uris and specs[name][1] == "map":
            lyr = QgsVectorLayer(uris[name], name, "ogr")
            if lyr.isValid():
                project.addMapLayer(lyr, False)
                group.addLayer(lyr)
    return group
