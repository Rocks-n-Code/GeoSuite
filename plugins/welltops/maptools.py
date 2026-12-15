"""Map tool to pick wells for a section, and the map overlay (section line,
numbered wells, hover marker)."""
from __future__ import annotations

from qgis.core import (QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsPointXY, QgsProject,
                       QgsRectangle, QgsWkbTypes)
from qgis.gui import QgsMapTool, QgsRubberBand, QgsVertexMarker
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor


class WellPickTool(QgsMapTool):
    """Left click: the nearest well of the layer within a few pixels (wells
    with logs first). Right click or Esc: stop."""

    picked = pyqtSignal(object)        # QgsFeature
    stopped = pyqtSignal()

    def __init__(self, canvas, layer_fn, has_logs_fn, api_field_fn):
        super().__init__(canvas)
        self.canvas_ = canvas
        self.layer_fn = layer_fn
        self.has_logs = has_logs_fn
        self.api_field = api_field_fn
        self.setCursor(Qt.CrossCursor)

    def _nearest(self, e, tol_px=8):
        lyr = self.layer_fn()
        if lyr is None:
            return None
        pt = self.toMapCoordinates(e.pos())
        tol = tol_px * self.canvas_.mapUnitsPerPixel()
        r = QgsRectangle(pt.x() - tol, pt.y() - tol, pt.x() + tol, pt.y() + tol)
        ct = QgsCoordinateTransform(self.canvas_.mapSettings().destinationCrs(), lyr.crs(), QgsProject.instance())
        try:
            r = ct.transformBoundingBox(r)
            lp = ct.transform(pt)
        except Exception:  # noqa: BLE001
            return None
        best = None
        fld = self.api_field()
        for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(r)):
            g = f.geometry()
            if g is None or g.isEmpty():
                continue
            d = g.distance(QgsGeometry.fromPointXY(lp))
            v = f[fld] if fld else None
            logs = bool(fld) and v is not None and not (hasattr(v, "isNull") and v.isNull()) and self.has_logs(v)
            key = (not logs, d)
            if best is None or key < best[0]:
                best = (key, f)
        return best[1] if best else None

    def canvasReleaseEvent(self, e):  # noqa: N802
        if e.button() == Qt.RightButton:
            self.stopped.emit()
            return
        if e.button() == Qt.LeftButton:
            f = self._nearest(e)
            if f is not None:
                self.picked.emit(f)

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() in (Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter):
            self.stopped.emit()


class BoxTool(QgsMapTool):
    """Drag a box on the map; shows the box and its centre line along the long
    axis. boxed(QgsRectangle in canvas CRS). Right click or Esc: stop."""

    boxed = pyqtSignal(object)
    stopped = pyqtSignal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas_ = canvas
        self.p0 = None
        self.band = QgsRubberBand(canvas, QgsWkbTypes.PolygonGeometry)
        self.band.setColor(QColor(30, 100, 200, 40))
        self.band.setStrokeColor(QColor(30, 100, 200, 220))
        self.band.setWidth(1)
        self.axis = QgsRubberBand(canvas, QgsWkbTypes.LineGeometry)
        self.axis.setColor(QColor(220, 40, 30, 220))
        self.axis.setWidth(2)
        self.axis.setLineStyle(Qt.DashLine)
        self.setCursor(Qt.CrossCursor)

    @staticmethod
    def axis_of(r: QgsRectangle):
        """Centre line of the long axis: (QgsPointXY, QgsPointXY)."""
        c = r.center()
        if r.width() >= r.height():
            return QgsPointXY(r.xMinimum(), c.y()), QgsPointXY(r.xMaximum(), c.y())
        return QgsPointXY(c.x(), r.yMaximum()), QgsPointXY(c.x(), r.yMinimum())

    def _rect(self, e):
        p1 = self.toMapCoordinates(e.pos())
        return QgsRectangle(self.p0, p1)

    def _show(self, r):
        self.band.setToGeometry(QgsGeometry.fromRect(r), None)
        a, b = self.axis_of(r)
        self.axis.setToGeometry(QgsGeometry.fromPolylineXY([a, b]), None)

    def canvasPressEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self.p0 = self.toMapCoordinates(e.pos())

    def canvasMoveEvent(self, e):  # noqa: N802
        if self.p0 is not None:
            self._show(self._rect(e))

    def canvasReleaseEvent(self, e):  # noqa: N802
        if e.button() == Qt.RightButton:
            self.reset()
            self.stopped.emit()
            return
        if e.button() == Qt.LeftButton and self.p0 is not None:
            r = self._rect(e)
            self.p0 = None
            if r.width() > 0 and r.height() > 0:
                self.boxed.emit(r)
            self.reset()

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key_Escape:
            self.reset()
            self.stopped.emit()

    def reset(self):
        self.band.reset(QgsWkbTypes.PolygonGeometry)
        self.axis.reset(QgsWkbTypes.LineGeometry)

    def deactivate(self):
        self.reset()
        super().deactivate()


class SectionOverlay:
    def __init__(self, canvas):
        self.canvas = canvas
        self.line = QgsRubberBand(canvas, QgsWkbTypes.LineGeometry)
        self.line.setColor(QColor(30, 100, 200, 200))
        self.line.setWidth(2)
        self.markers = []
        self.hover = QgsVertexMarker(canvas)
        self.hover.setIconType(QgsVertexMarker.ICON_CIRCLE)
        self.hover.setColor(QColor(0, 0, 0))
        self.hover.setFillColor(QColor(255, 215, 0))
        self.hover.setIconSize(14)
        self.hover.setPenWidth(2)
        self.hover.hide()
        self.ticks = QgsRubberBand(canvas, QgsWkbTypes.LineGeometry)
        self.ticks.setColor(QColor(30, 100, 200, 150))
        self.ticks.setWidth(1)
        self.ticks.setLineStyle(Qt.DotLine)

    def show(self, pts, tips, transform=None, line=None, feet=None):
        """pts: [QgsPointXY] in the tops CRS; transform to the canvas CRS. line:
        (p0, p1) of a projected section, feet: the wells' projections on it."""
        self.clear()
        tf = (lambda p: transform.transform(p)) if transform is not None else (lambda p: p)
        cpts = [tf(p) for p in pts]
        if line is not None:
            self.line.setToGeometry(QgsGeometry.fromPolylineXY([tf(line[0]), tf(line[1])]), None)
            if feet:
                for p, q in zip(cpts, feet):
                    self.ticks.addGeometry(QgsGeometry.fromPolylineXY([p, tf(q)]), None)
        elif len(cpts) >= 2:
            self.line.setToGeometry(QgsGeometry.fromPolylineXY(cpts), None)
        for p, tip in zip(cpts, tips):
            m = QgsVertexMarker(self.canvas)
            m.setIconType(QgsVertexMarker.ICON_BOX)
            m.setColor(QColor(30, 100, 200))
            m.setFillColor(QColor(255, 255, 255))
            m.setIconSize(9)
            m.setPenWidth(2)
            m.setCenter(p)
            m.setToolTip(tip)
            self.markers.append(m)
        self._pts = cpts

    def show_hover(self, i):
        if i is None or i < 0 or i >= len(getattr(self, "_pts", [])):
            self.hover.hide()
            return
        self.hover.setCenter(self._pts[i])
        self.hover.show()

    def clear(self):
        self.line.reset(QgsWkbTypes.LineGeometry)
        self.ticks.reset(QgsWkbTypes.LineGeometry)
        for m in self.markers:
            self.canvas.scene().removeItem(m)
        self.markers = []
        self._pts = []
        self.hover.hide()

    def remove(self):
        self.clear()
        for it in (self.line, self.hover, self.ticks):
            self.canvas.scene().removeItem(it)
