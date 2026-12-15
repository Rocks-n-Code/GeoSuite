"""Map tools and map overlays: draw a section line; show the section line, its
A / A' ends and the hover position from the section view."""
from __future__ import annotations

from qgis.core import QgsGeometry, QgsPointXY, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsRubberBand, QgsVertexMarker
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor


def _flat_buffer(g, w):
    """Buffer with flat ends (the slab), across QGIS 3.28+ enum names."""
    try:
        from qgis.core import Qgis
        return g.buffer(w, 8, Qgis.EndCapStyle.Flat, Qgis.JoinStyle.Miter, 4)
    except (AttributeError, TypeError):
        return g.buffer(w, 8, QgsGeometry.CapFlat, QgsGeometry.JoinStyleMiter, 4)


class DrawLineTool(QgsMapTool):
    """Left click adds vertices, right click (or Enter) finishes, Backspace
    removes the last vertex, Esc cancels. Snaps to the project's snapping
    settings."""

    finished = pyqtSignal(list)      # [QgsPointXY] in the canvas CRS
    cancelled = pyqtSignal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas_ = canvas
        self.points = []
        self.band = QgsRubberBand(canvas, QgsWkbTypes.LineGeometry)
        self.band.setColor(QColor(220, 20, 60, 200))
        self.band.setWidth(2)
        self.setCursor(Qt.CrossCursor)

    def _snap(self, e):
        m = self.canvas_.snappingUtils().snapToMap(e.pos())
        return QgsPointXY(m.point()) if m.isValid() else self.toMapCoordinates(e.pos())

    def _redraw(self, moving=None):
        pts = list(self.points) + ([moving] if moving is not None else [])
        self.band.setToGeometry(QgsGeometry.fromPolylineXY(pts) if len(pts) >= 2 else QgsGeometry(), None)

    def canvasMoveEvent(self, e):  # noqa: N802
        if self.points:
            self._redraw(self._snap(e))

    def canvasReleaseEvent(self, e):  # noqa: N802
        if e.button() == Qt.LeftButton:
            self.points.append(self._snap(e))
            self._redraw()
        elif e.button() == Qt.RightButton:
            self._finish()

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._finish()
        elif e.key() == Qt.Key_Escape:
            self.reset()
            self.cancelled.emit()
        elif e.key() == Qt.Key_Backspace and self.points:
            self.points.pop()
            self._redraw()

    def _finish(self):
        pts = self.points
        self.reset()
        if len(pts) >= 2:
            self.finished.emit(pts)
        else:
            self.cancelled.emit()

    def reset(self):
        self.points = []
        self.band.reset(QgsWkbTypes.LineGeometry)

    def deactivate(self):
        self.reset()
        super().deactivate()


class SectionOverlay:
    """The current section path(s) on the map, the slab outline, and a marker
    that follows the cursor in the section view."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.lines = QgsRubberBand(canvas, QgsWkbTypes.LineGeometry)
        self.lines.setColor(QColor(220, 20, 60, 220))
        self.lines.setWidth(2)
        self.slab = QgsRubberBand(canvas, QgsWkbTypes.PolygonGeometry)
        self.slab.setColor(QColor(220, 20, 60, 40))
        self.slab.setStrokeColor(QColor(220, 20, 60, 120))
        self.slab.setWidth(1)
        self.ends = []
        self.hover = QgsVertexMarker(canvas)
        self.hover.setIconType(QgsVertexMarker.ICON_CIRCLE)
        self.hover.setColor(QColor(0, 0, 0))
        self.hover.setFillColor(QColor(255, 215, 0))
        self.hover.setIconSize(12)
        self.hover.setPenWidth(2)
        self.hover.hide()

    def show_paths(self, paths, slab_halfwidth=0.0, transform=None):
        """paths: [(name, (n, 2) array)] in the section CRS; transform:
        QgsCoordinateTransform section CRS -> canvas CRS (or None)."""
        self.clear()
        for name, c in paths:
            pts = [self._to_canvas(QgsPointXY(float(x), float(y)), transform) for x, y in c]
            self.lines.addGeometry(QgsGeometry.fromPolylineXY(pts), None)
            if slab_halfwidth > 0:
                g = QgsGeometry.fromPolylineXY([QgsPointXY(float(x), float(y)) for x, y in c])
                buf = _flat_buffer(g, slab_halfwidth)
                if transform is not None:
                    buf.transform(transform)
                self.slab.addGeometry(buf, None)
            for p, txt in ((pts[0], name), (pts[-1], name + "'")):
                m = QgsVertexMarker(self.canvas)
                m.setIconType(QgsVertexMarker.ICON_BOX)
                m.setColor(QColor(220, 20, 60))
                m.setIconSize(8)
                m.setCenter(p)
                m.setToolTip(txt)
                self.ends.append(m)

    @staticmethod
    def _to_canvas(p, transform):
        return transform.transform(p) if transform is not None else p

    def show_hover(self, p, transform=None):
        if p is None:
            self.hover.hide()
            return
        self.hover.setCenter(self._to_canvas(p, transform))
        self.hover.show()

    def clear(self):
        self.lines.reset(QgsWkbTypes.LineGeometry)
        self.slab.reset(QgsWkbTypes.PolygonGeometry)
        for m in self.ends:
            self.canvas.scene().removeItem(m)
        self.ends = []
        self.hover.hide()

    def remove(self):
        self.clear()
        for item in (self.lines, self.slab, self.hover):
            self.canvas.scene().removeItem(item)
