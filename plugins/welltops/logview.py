"""The log cross section: raster logs side by side, hung on a datum, with
tops picked by clicking.

Scene coordinates: x in screen pixels at zoom 1 (columns ``width`` wide),
y in feet: ``y = md + offset`` of the well (see core.tops). Zoom scales the
view transform (sx, sy) independently, so text and lines are cosmetic.

Mouse and keys (also in the toolbar tooltip):
  click on a log ............ pick the active top there (moves an existing pick)
  drag a pick ............... move it
  drag elsewhere / middle ... pan
  wheel ..................... scroll up/down
  Shift + wheel ............. scroll left/right
  Ctrl + wheel .............. zoom depth
  Ctrl + Shift + wheel ...... zoom width
  Alt + wheel ............... zoom both
  overview (bottom right) ... click or drag the box to move around
  right click ............... pick / well menu (status, logs, registration...)
  C ......................... mark the well under the cursor checked / not checked
  1-9 ....................... choose the active top
  Del (over a pick) ......... delete it
  F ......................... fit all
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from qgis.PyQt.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, pyqtSignal
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPen, QTransform
from qgis.PyQt.QtWidgets import (QGraphicsItem, QGraphicsPathItem, QGraphicsScene, QGraphicsSimpleTextItem,
                                 QGraphicsView, QStyleOptionGraphicsItem, QWidget)

from .core.tops import correlation

HEADER_H = 46
AXIS_W = 58
STATUS_CHIP = {"checked": ("✓ checked", "#2e8b3d"), "in progress": ("… in progress", "#d98c00"),
               "skip": ("✗ skip", "#777777")}


@dataclass
class Column:
    api10: str
    title: str                       # well name
    subtitle: str = ""               # API, KB
    note: str = ""                   # log scale / interval
    offset: Optional[float] = None   # section y = md + offset; None = can't hang (no KB)
    md_top: float = 0.0              # log section interval (md)
    md_bottom: float = 0.0
    strip: object = None             # core.imagery.Strip, None while loading
    key: tuple = ()                  # strip cache key
    error: str = ""
    dist: float = 0.0                # distance along the section (map units)
    x: float = 0.0                   # left edge in scene units (set by layout)
    refs: list = field(default_factory=list)   # [(name, md, source)]
    r_top: float = 0.0               # raster section interval (md); md_top/md_bottom cover raster + LAS
    r_bottom: float = 0.0
    has_raster: bool = False         # a raster is shown (strip may still be loading)
    las: object = None               # core.las.LasData, None while loading / none
    las_key: str = ""
    las_tracks: list = field(default_factory=list)   # [[(CurveStyle, mnemonic)]]
    las_note: str = ""
    status: str = ""                 # '' | in progress | checked | skip
    zone: str = ""                   # '' | in | partial | out | unknown
    zone_note: str = ""
    expected: list = field(default_factory=list)     # [(top, md, color)] estimated, not picked


class ColumnItem(QGraphicsItem):
    """One log image column. Draws only the exposed part, from the pyramid
    level that matches the zoom."""

    def __init__(self, col: Column, width: float):
        super().__init__()
        self.col = col
        self.width = width
        self.setFlag(QGraphicsItem.ItemUsesExtendedStyleOption, True)
        self.setZValue(0)

    def y_range(self):
        off = self.col.offset or 0.0
        return self.col.md_top + off, self.col.md_bottom + off

    def boundingRect(self):  # noqa: N802
        y0, y1 = self.y_range()
        return QRectF(self.col.x, y0, self.width, max(1e-6, y1 - y0))

    LAS_FRAC = 0.42                  # share of the column for LAS tracks when a raster is shown too

    def areas(self):
        """(raster x0, x1), (las x0, x1) in scene x; an empty range when not shown."""
        c, x, w = self.col, self.col.x, self.width
        has_l = bool(c.las_tracks)
        if c.has_raster and has_l:
            lw = w * self.LAS_FRAC
            return (x + lw, x + w), (x, x + lw)
        if has_l:
            return (x, x), (x, x + w)
        return (x, x + w), (x, x)

    def paint(self, p: QPainter, option: QStyleOptionGraphicsItem, widget=None):
        r = self.boundingRect()
        ex = option.exposedRect.intersected(r)
        if ex.isEmpty():
            return
        (rx0, rx1), (lx0, lx1) = self.areas()
        if lx1 > lx0:
            self._paint_las(p, ex, lx0, lx1)
        if rx1 > rx0:
            self._paint_raster(p, ex.intersected(QRectF(rx0, ex.top(), rx1 - rx0, ex.height())), rx0, rx1)
        self._paint_expected(p, ex)
        pen = QPen(QColor(90, 90, 90))
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)

    def _paint_expected(self, p, ex):
        off = self.col.offset or 0.0
        for name, md, color in self.col.expected:
            y = md + off
            if ex.top() <= y <= ex.bottom():
                c = QColor(color)
                c.setAlpha(150)
                pen = QPen(c, 1.5, Qt.DotLine)
                pen.setCosmetic(True)
                p.setPen(pen)
                p.drawLine(QPointF(self.col.x, y), QPointF(self.col.x + self.width, y))

    def _paint_las(self, p, ex, x0, x1):
        c = self.col
        off = c.offset or 0.0
        n = max(1, len(c.las_tracks))
        tw = (x1 - x0) / n
        p.fillRect(QRectF(x0, ex.top(), x1 - x0, ex.height()), QColor(255, 255, 253))
        grid = QPen(QColor(0, 0, 0, 30))
        grid.setCosmetic(True)
        p.setPen(grid)
        for t in range(n):
            tx = x0 + t * tw
            for k in range(1, 4):
                p.drawLine(QPointF(tx + tw * k / 4, ex.top()), QPointF(tx + tw * k / 4, ex.bottom()))
            if t:
                edge = QPen(QColor(0, 0, 0, 90))
                edge.setCosmetic(True)
                p.setPen(edge)
                p.drawLine(QPointF(tx, ex.top()), QPointF(tx, ex.bottom()))
                p.setPen(grid)
        data = c.las
        if data is None:
            return
        d = data.depth
        if d.size < 2:
            return
        md0, md1 = ex.top() - off, ex.bottom() - off
        i0 = max(0, int(np.searchsorted(d, md0)) - 1)
        i1 = min(d.size, int(np.searchsorted(d, md1)) + 1)
        if i1 - i0 < 2:
            return
        sy = abs(p.worldTransform().m22()) or 1.0
        px = max(1, int((md1 - md0) * sy))
        p.setRenderHint(QPainter.Antialiasing, True)
        for t, row in enumerate(c.las_tracks):
            tx = x0 + t * tw
            for style, mnem in row:
                v = data.curves.get(mnem)
                if v is None:
                    continue
                dd, vv = d[i0:i1], v[i0:i1]
                if dd.size > 3 * px:                       # min/max per screen row
                    k = dd.size // px
                    m = (dd.size // k) * k
                    dd2 = dd[:m].reshape(-1, k)
                    vv2 = vv[:m].reshape(-1, k)
                    with np.errstate(all="ignore"):
                        lo, hi = np.nanmin(vv2, axis=1), np.nanmax(vv2, axis=1)
                    dd = np.repeat(dd2[:, 0], 2)
                    vv = np.empty(lo.size * 2)
                    vv[0::2], vv[1::2] = lo, hi
                lo_, hi_ = style.lo, style.hi
                with np.errstate(all="ignore"):
                    if style.log:
                        a, b = math.log10(max(lo_, 1e-6)), math.log10(max(hi_, 1e-6))
                        f = (np.log10(np.where(vv > 0, vv, np.nan)) - a) / (b - a or 1)
                    else:
                        f = (vv - lo_) / ((hi_ - lo_) or 1)
                f = np.clip(f, 0.0, 1.0)
                xs = tx + f * tw
                ys = dd + off
                ok = ~np.isnan(xs)
                path = QPainterPath()
                fillp = QPainterPath() if style.fill else None
                start = None
                for j in range(xs.size):
                    if not ok[j]:
                        if fillp is not None and start is not None:
                            fillp.lineTo(tx, ys[j - 1])
                            fillp.lineTo(tx, start)
                            fillp.closeSubpath()
                        start = None
                        continue
                    if start is None:
                        path.moveTo(xs[j], ys[j])
                        if fillp is not None:
                            fillp.moveTo(tx, ys[j])
                            fillp.lineTo(xs[j], ys[j])
                        start = ys[j]
                    else:
                        path.lineTo(xs[j], ys[j])
                        if fillp is not None:
                            fillp.lineTo(xs[j], ys[j])
                if fillp is not None and start is not None:
                    fillp.lineTo(tx, ys[-1])
                    fillp.lineTo(tx, start)
                    fillp.closeSubpath()
                col = QColor(style.color)
                if fillp is not None:
                    fc = QColor(col)
                    fc.setAlpha(60)
                    p.fillPath(fillp, fc)
                pen = QPen(col, style.width)
                pen.setCosmetic(True)
                p.setPen(pen)
                p.drawPath(path)
        p.setRenderHint(QPainter.Antialiasing, False)

    def _paint_raster(self, p, ex, rx0, rx1):
        if ex.isEmpty():
            return
        r = QRectF(rx0, self.boundingRect().top(), rx1 - rx0, self.boundingRect().height())
        st = self.col.strip
        if st is None:
            p.fillRect(ex, QColor(235, 235, 235))
        else:
            off = self.col.offset or 0.0
            sy = abs(p.worldTransform().m22()) or 1.0
            k = st.level_for(sy)
            a = st.levels[k]
            ppf = st.ppf / 2 ** k
            # strip rows of the exposed y range (and only the section interval)
            y0 = max(ex.top(), st.md_top + off, self.col.r_top + off)
            y1 = min(ex.bottom(), st.md_top + off + a.shape[0] / ppf, self.col.r_bottom + off)
            if y1 > y0:
                i0 = max(0, int(math.floor((y0 - off - st.md_top) * ppf)))
                i1 = min(a.shape[0], int(math.ceil((y1 - off - st.md_top) * ppf)) + 1)
                if i1 > i0:
                    sub = np.ascontiguousarray(a[i0:i1])
                    img = QImage(sub.data, sub.shape[1], sub.shape[0], sub.strides[0], QImage.Format_Grayscale8)
                    top = st.md_top + off + i0 / ppf
                    target = QRectF(r.left(), top, r.width(), (i1 - i0) / ppf)
                    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
                    p.drawImage(target, img)
                    del sub


class LogSectionView(QGraphicsView):
    pickAt = pyqtSignal(str, float)                 # api10, md (active top)
    pickMoved = pyqtSignal(str, str, float)         # api10, top, md
    pickDelete = pyqtSignal(str, str)               # api10, top
    hovered = pyqtSignal(str, float)                # api10 ('' = none), md
    columnMenu = pyqtSignal(str, float, str, QPoint)   # api10, md, top under cursor ('' none), global pos
    activeTopKey = pyqtSignal(int)                  # 1-9, 0 pressed (index 0-9)
    cycleTop = pyqtSignal(int)                      # Tab: +1, Shift+Tab: -1
    statusKey = pyqtSignal(str)                     # C over a well: toggle checked

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.Antialiasing, True)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setMouseTracking(True)
        self.setBackgroundBrush(QBrush(QColor(250, 250, 248)))
        self.setDragMode(QGraphicsView.NoDrag)
        self.columns: list[Column] = []
        self.items: dict[str, ColumnItem] = {}
        self.defs = []                      # [TopDef]
        self.picks: dict[tuple[str, str], float] = {}
        self.active = ""
        self.datum = "subsea"
        self.col_width = 180.0
        self.gap = 120.0
        self.spacing = "equal"              # equal | distance
        self.show_refs = True
        self.ref_all = False                # show every reference top, not only defined ones
        self._top_items = []
        self._press = None
        self._drag_pick = None              # (api10, top)
        self._drag_md = None
        self._panning = False
        self._message = ""
        self.mini = MiniMap(self)
        self._mini_key = None

    # ------------------------------------------------------------ data
    def set_columns(self, cols: list[Column], keep_view: bool = False):
        center = self.mapToScene(self.viewport().rect().center()) if keep_view else None
        self.columns = cols
        self._layout()
        self._rebuild()
        if not keep_view:
            self.fit()
        elif center is not None:
            self.centerOn(center)

    def column(self, api10) -> Optional[Column]:
        for c in self.columns:
            if c.api10 == api10:
                return c
        return None

    def update_column(self, api10):
        it = self.items.get(api10)
        if it is not None:
            it.prepareGeometryChange()
            it.update()
        self._update_scene_rect()
        self.viewport().update()

    def set_tops(self, defs, picks: dict, active: str):
        self.defs, self.picks, self.active = list(defs), dict(picks), active
        self._draw_tops()

    def set_active(self, name: str):
        self.active = name
        self.viewport().update()

    def set_message(self, text: str):
        self._message = text
        self.viewport().update()

    # ---------------------------------------------------------- layout
    def _layout(self):
        n = len(self.columns)
        if n == 0:
            return
        gaps = [self.gap] * (n - 1)
        if self.spacing == "distance" and n > 1:
            d = [max(0.0, self.columns[i + 1].dist - self.columns[i].dist) for i in range(n - 1)]
            mean = sum(d) / len(d) if d and sum(d) > 0 else 0
            if mean > 0:
                gaps = [max(20.0, self.gap * di / mean) for di in d]
        x = 0.0
        for i, c in enumerate(self.columns):
            c.x = x
            x += self.col_width + (gaps[i] if i < n - 1 else 0)

    def relayout(self):
        center = self.mapToScene(self.viewport().rect().center())
        self._layout()
        self._rebuild()
        self.centerOn(center)

    def _rebuild(self):
        sc = self.scene()
        sc.clear()
        self.items = {}
        self._top_items = []
        for c in self.columns:
            if c.offset is None:
                continue
            it = ColumnItem(c, self.col_width)
            sc.addItem(it)
            self.items[c.api10] = it
        self._update_scene_rect()
        self._draw_tops()

    def _content_rect(self) -> QRectF:
        ys = [v for it in self.items.values() for v in it.y_range()]
        if not ys:
            return QRectF(0, 0, 100, 100)
        x1 = max((c.x + self.col_width for c in self.columns), default=100)
        return QRectF(0, min(ys), x1, max(ys) - min(ys))

    def _update_scene_rect(self):
        r = self._content_rect()
        # room to scroll past the header, the axis and the ends
        padx = max(self.col_width, 200)
        pady = max(50.0, r.height() * 0.05)
        self.scene().setSceneRect(r.adjusted(-padx, -pady * 3, padx, pady))

    def fit(self, rect: Optional[QRectF] = None):
        r = rect if rect is not None else self._content_rect()
        if r.height() <= 0:
            return
        vw = max(50, self.viewport().width() - AXIS_W - 10)
        vh = max(50, self.viewport().height() - HEADER_H - 10)
        sx = min(4.0, vw / max(1.0, r.width()))
        sy = vh / r.height()
        self.setTransform(QTransform.fromScale(sx, sy))
        c = r.center()
        # shift so the content clears the header and the axis
        self.centerOn(QPointF(c.x() - AXIS_W / 2 / sx, c.y() - HEADER_H / 2 / sy))

    def zoom_to_depths(self, y0: float, y1: float):
        r = self._content_rect()
        self.fit(QRectF(r.left(), y0, r.width(), max(1.0, y1 - y0)))

    # ------------------------------------------------------------ tops
    def _def(self, name):
        for d in self.defs:
            if d.name == name:
                return d
        return None

    def _draw_tops(self):
        sc = self.scene()
        for it in self._top_items:
            sc.removeItem(it)
        self._top_items = []
        font = QFont()
        font.setPointSizeF(7.5)
        hung = [c for c in self.columns if c.offset is not None]
        for d in self.defs:
            cols = []
            for c in hung:
                md = self.picks.get((c.api10, d.name))
                if self._drag_pick == (c.api10, d.name) and self._drag_md is not None:
                    md = self._drag_md
                cols.append((c.x, c.x + self.col_width, None if md is None else md + c.offset))
            segs = correlation(cols)
            if not segs:
                continue
            color = QColor(d.color)
            solid, dashed, ticks = QPainterPath(), QPainterPath(), QPainterPath()
            for s in segs:
                path = solid if s.solid else dashed
                path.moveTo(s.x0, s.y0)
                path.lineTo(s.x1, s.y1)
            for c, (_, _, y) in zip(hung, cols):
                if y is not None:
                    ticks.moveTo(c.x, y)
                    ticks.lineTo(c.x + self.col_width, y)
            for path, style, w in ((dashed, Qt.DashLine, max(1.0, d.width * 0.75)),
                                   (solid, Qt.SolidLine, d.width), (ticks, Qt.SolidLine, d.width + 1.5)):
                if path.isEmpty():
                    continue
                pen = QPen(color, w, style)
                pen.setCosmetic(True)
                it = QGraphicsPathItem(path)
                it.setPen(pen)
                it.setZValue(10 if style == Qt.SolidLine else 9)
                sc.addItem(it)
                self._top_items.append(it)
            for c, (_, _, y) in zip(hung, cols):
                if y is None:
                    continue
                t = QGraphicsSimpleTextItem(d.name)
                t.setFont(font)
                t.setBrush(QBrush(color))
                t.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
                t.setPos(c.x + 2, y)
                t.setZValue(11)
                sc.addItem(t)
                self._top_items.append(t)
        if self.show_refs:
            self._draw_refs(hung, font)
        self.viewport().update()

    def _draw_refs(self, hung, font):
        sc = self.scene()
        names = {d.name: d for d in self.defs}
        paths = {}                                       # tick colour -> path
        k = 1 / max(0.01, self.transform().m11())
        for c in hung:
            for name, md, src in c.refs:
                d = names.get(name)
                if not self.ref_all and d is None:
                    continue
                y = md + c.offset
                x1 = c.x + self.col_width
                col = QColor(d.color) if d else QColor(110, 110, 110)
                path = paths.setdefault(col.name(), QPainterPath())
                path.moveTo(x1 - 14 * k, y)
                path.lineTo(x1 + 4 * k, y)
                t = QGraphicsSimpleTextItem(f"{name} (ref)")
                t.setFont(font)
                t.setBrush(QBrush(col.darker(130)))
                t.setOpacity(0.9)
                t.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
                t.setPos(x1 + 5 * k, y - 6 / max(0.01, self.transform().m22()))
                t.setToolTip(f"Reference {name}: {md:,.0f} ft MD ({src or 'reference'})")
                t.setZValue(8)
                sc.addItem(t)
                self._top_items.append(t)
        for col, path in paths.items():
            pen = QPen(QColor(col), 2.0, Qt.SolidLine)
            pen.setCosmetic(True)
            it = QGraphicsPathItem(path)
            it.setPen(pen)
            it.setZValue(8)
            sc.addItem(it)
            self._top_items.append(it)

    # ------------------------------------------------------- hit tests
    def column_at(self, scene_pt: QPointF, margin_px: float = 0) -> Optional[Column]:
        m = margin_px / max(0.01, self.transform().m11())
        for c in self.columns:
            if c.offset is None:
                continue
            if c.x - m <= scene_pt.x() <= c.x + self.col_width + m:
                return c
        return None

    def pick_at(self, pos: QPoint, tol_px: float = 6) -> Optional[tuple[str, str]]:
        sp = self.mapToScene(pos)
        c = self.column_at(sp, 4)
        if c is None:
            return None
        sy = max(1e-9, abs(self.transform().m22()))
        best = None
        for (api10, top), md in self.picks.items():
            if api10 != c.api10:
                continue
            dpx = abs((md + c.offset - sp.y()) * sy)
            if dpx <= tol_px and (best is None or dpx < best[0]):
                best = (dpx, top)
        return (c.api10, best[1]) if best else None

    # ----------------------------------------------------------- mouse
    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.MiddleButton:
            self._press = (e.pos(), self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            self._panning = True
            self.viewport().setCursor(Qt.ClosedHandCursor)
            return
        if e.button() == Qt.LeftButton:
            self._press = (e.pos(), self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            self._panning = False
            self._drag_pick = self.pick_at(e.pos())
            self._drag_md = None
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):  # noqa: N802
        sp = self.mapToScene(e.pos())
        c = self.column_at(sp)
        if c is not None:
            self.hovered.emit(c.api10, sp.y() - c.offset)
        else:
            self.hovered.emit("", 0.0)
        if self._press is not None:
            p0, h0, v0 = self._press
            d = e.pos() - p0
            if self._drag_pick is not None:
                col = self.column(self._drag_pick[0])
                self._drag_md = sp.y() - col.offset
                self._draw_tops()
                return
            if self._panning or d.manhattanLength() > 4:
                self._panning = True
                self.viewport().setCursor(Qt.ClosedHandCursor)
                self.horizontalScrollBar().setValue(h0 - d.x())
                self.verticalScrollBar().setValue(v0 - d.y())
                return
        else:
            over = self.pick_at(e.pos())
            self.viewport().setCursor(Qt.SizeVerCursor if over else
                                      (Qt.CrossCursor if c is not None else Qt.ArrowCursor))
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self._press is None:
            return super().mouseReleaseEvent(e)
        p0 = self._press[0]
        self._press = None
        self.viewport().setCursor(Qt.ArrowCursor)
        if self._drag_pick is not None:
            api10, top = self._drag_pick
            md = self._drag_md
            self._drag_pick, self._drag_md = None, None
            if md is not None and (e.pos() - p0).manhattanLength() > 2:
                self.pickMoved.emit(api10, top, float(md))
            else:
                self._draw_tops()
            return
        if self._panning:
            self._panning = False
            return
        if e.button() == Qt.LeftButton:
            sp = self.mapToScene(e.pos())
            c = self.column_at(sp)
            if c is not None and c.md_top <= sp.y() - c.offset <= c.md_bottom + 1e-6:
                self.pickAt.emit(c.api10, float(sp.y() - c.offset))

    def contextMenuEvent(self, e):  # noqa: N802
        sp = self.mapToScene(e.pos())
        c = self.column_at(sp)
        if c is None:
            return
        hit = self.pick_at(e.pos())
        self.columnMenu.emit(c.api10, float(sp.y() - c.offset), hit[1] if hit else "", e.globalPos())

    def wheelEvent(self, e):  # noqa: N802
        mods = e.modifiers()
        # Qt turns the wheel sideways while Alt is held: take whichever axis moved
        dy = e.angleDelta().y() or e.angleDelta().x()
        if not dy:
            return super().wheelEvent(e)
        f = 1.25 ** (dy / 120.0)
        if mods & Qt.ControlModifier:
            if mods & Qt.ShiftModifier:
                self.scale(f, 1.0)
            else:
                self.scale(1.0, f)
            self._draw_tops() if self.show_refs else self.viewport().update()
            return
        if mods & Qt.AltModifier:
            self.scale(f, f)
            self._draw_tops() if self.show_refs else self.viewport().update()
            return
        if mods & Qt.ShiftModifier:
            sb = self.horizontalScrollBar()
            sb.setValue(sb.value() - int(dy / 120.0 * max(20, self.viewport().width() // 8)))
            return
        super().wheelEvent(e)

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self.mini.place()

    def visible_scene_rect(self) -> QRectF:
        return self.mapToScene(self.viewport().rect()).boundingRect()

    def _update_mini(self):
        """Repaint the overview when what it shows has changed."""
        if not self.mini.isVisible():
            return
        r = self.visible_scene_rect()
        key = (round(r.x(), 2), round(r.y(), 2), round(r.width(), 2), round(r.height(), 2), len(self.columns),
               sum(1 for c in self.columns if c.strip is not None), len(self.picks), len(self.defs),
               hash(tuple(sorted(self.picks.items()))), self.active)
        if key != self._mini_key:
            self._mini_key = key
            self.mini.update()

    def focusNextPrevChild(self, nxt):  # noqa: N802
        return False                                # keep Tab for cycling tops

    _OWN_KEYS = {Qt.Key_W, Qt.Key_A, Qt.Key_S, Qt.Key_D, Qt.Key_C, Qt.Key_F, Qt.Key_Tab, Qt.Key_Backtab,
                 Qt.Key_Delete, Qt.Key_Backspace, Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus,
                 *range(Qt.Key_0, Qt.Key_9 + 1)}

    def event(self, e):
        # keep single-key shortcuts of QGIS (or other plugins) from taking our keys
        if e.type() == QEvent.ShortcutOverride and e.key() in self._OWN_KEYS and \
                not (e.modifiers() & (Qt.ControlModifier | Qt.AltModifier)):
            e.accept()
            return True
        return super().event(e)

    def scroll_by(self, dx: float, dy: float):
        """Scroll by a fraction of the view (WASD)."""
        vp = self.viewport()
        h, v = self.horizontalScrollBar(), self.verticalScrollBar()
        h.setValue(int(h.value() + dx * vp.width()))
        v.setValue(int(v.value() + dy * vp.height()))

    def keyPressEvent(self, e):  # noqa: N802
        k = e.key()
        if k in (Qt.Key_W, Qt.Key_A, Qt.Key_S, Qt.Key_D) and not (e.modifiers() & (Qt.ControlModifier |
                                                                                   Qt.AltModifier)):
            f = 0.5 if e.modifiers() & Qt.ShiftModifier else 0.125      # Shift: half a screen
            dx = {Qt.Key_A: -f, Qt.Key_D: f}.get(k, 0.0)
            dy = {Qt.Key_W: -f, Qt.Key_S: f}.get(k, 0.0)
            self.scroll_by(dx, dy)
            return
        if k in (Qt.Key_Tab, Qt.Key_Backtab):
            back = k == Qt.Key_Backtab or bool(e.modifiers() & Qt.ShiftModifier)
            self.cycleTop.emit(-1 if back else 1)
            return
        if Qt.Key_0 <= k <= Qt.Key_9 and not (e.modifiers() & (Qt.ControlModifier | Qt.AltModifier)):
            self.activeTopKey.emit(9 if k == Qt.Key_0 else k - Qt.Key_1)    # 1-9, 0 = 10th
            return
        if k in (Qt.Key_Delete, Qt.Key_Backspace):
            hit = self.pick_at(self.viewport().mapFromGlobal(self.cursor().pos()))
            if hit:
                self.pickDelete.emit(*hit)
            return
        if k == Qt.Key_F:
            self.fit()
            return
        if k == Qt.Key_C:
            c = self.column_at(self.mapToScene(self.viewport().mapFromGlobal(self.cursor().pos())))
            if c is not None:
                self.statusKey.emit(c.api10)
            return
        if k in (Qt.Key_Plus, Qt.Key_Equal):
            self.scale(1.0, 1.25)
            return
        if k == Qt.Key_Minus:
            self.scale(1.0, 0.8)
            return
        super().keyPressEvent(e)

    def leaveEvent(self, e):  # noqa: N802
        self.hovered.emit("", 0.0)
        super().leaveEvent(e)

    # ------------------------------------------------ header and axis
    def axis_value(self, y: float) -> float:
        return y if self.datum == "md" else -y

    def axis_label(self) -> str:
        return {"md": "MD (ft)", "subsea": "Elev. (ft)", "flatten": "Rel. (ft)"}[self.datum]

    def drawForeground(self, p: QPainter, rect: QRectF):  # noqa: N802
        p.save()
        p.resetTransform()
        vp = self.viewport().rect()
        font = QFont()
        font.setPointSizeF(8)
        p.setFont(font)
        fm = QFontMetrics(font)
        if not self.columns:
            p.setPen(QColor(90, 90, 90))
            p.drawText(vp, Qt.AlignCenter | Qt.TextWordWrap,
                       self._message or "Pick wells on the map to start a section.")
            p.restore()
            return
        # depth axis
        p.fillRect(0, 0, AXIS_W, vp.height(), QColor(255, 255, 255, 235))
        sy = abs(self.transform().m22()) or 1.0
        top_y = self.mapToScene(QPoint(0, HEADER_H)).y()
        bot_y = self.mapToScene(QPoint(0, vp.height())).y()
        step = _nice_step(60.0 / sy)
        p.setPen(QColor(60, 60, 60))
        v0, v1 = sorted((self.axis_value(top_y), self.axis_value(bot_y)))
        v = math.floor(v0 / step) * step
        grid = QPen(QColor(0, 0, 0, 28))
        while v <= v1 + step:
            y = (v if self.datum == "md" else -v)
            py = self.mapFromScene(QPointF(0, y)).y()
            if HEADER_H <= py <= vp.height():
                p.setPen(QColor(60, 60, 60))
                p.drawLine(AXIS_W - 6, py, AXIS_W, py)
                p.drawText(QRectF(0, py - 8, AXIS_W - 8, 16), Qt.AlignRight | Qt.AlignVCenter, f"{v:,.0f}")
                p.setPen(grid)
                p.drawLine(AXIS_W, py, vp.width(), py)
            v += step
        p.setPen(QColor(40, 40, 40))
        p.drawLine(AXIS_W, HEADER_H, AXIS_W, vp.height())
        # header
        p.fillRect(0, 0, vp.width(), HEADER_H, QColor(255, 255, 255, 240))
        p.setPen(QColor(40, 40, 40))
        p.drawText(QRectF(2, 2, AXIS_W - 4, HEADER_H - 4), Qt.AlignLeft | Qt.AlignBottom | Qt.TextWordWrap,
                   self.axis_label())
        for c in self.columns:
            x0 = self.mapFromScene(QPointF(c.x, 0)).x()
            x1 = self.mapFromScene(QPointF(c.x + self.col_width, 0)).x()
            if x1 < AXIS_W or x0 > vp.width():
                continue
            w = max(40, x1 - x0)
            box = QRectF(x0, 2, w, HEADER_H - 4)
            bold = QFont(font)
            bold.setBold(True)
            p.setFont(bold)
            p.setPen(QColor(0, 0, 0) if c.offset is not None else QColor(180, 0, 0))
            chip = STATUS_CHIP.get(c.status)
            pad = 0
            if chip is not None:                  # status chip at the left; the title stays centred
                bfm = QFontMetrics(bold)
                txt, col = chip
                cw = fm.horizontalAdvance(txt) + 8
                if (w - bfm.horizontalAdvance(c.title)) / 2 < cw + 6:
                    txt = txt.split(" ")[0]       # just the symbol
                    cw = fm.horizontalAdvance(txt) + 8
                pad = cw + 4
            p.drawText(box.adjusted(2 + pad, 0, -2 - pad, 0), Qt.AlignHCenter | Qt.AlignTop,
                       fm.elidedText(c.title, Qt.ElideRight, int(w - 4 - 2 * pad)))
            p.setFont(font)
            if chip is not None:
                cr = QRectF(x0 + 2, 3, cw, 13)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(col))
                p.drawRoundedRect(cr, 3, 3)
                p.setPen(QColor(255, 255, 255))
                p.drawText(cr, Qt.AlignCenter, txt)
                p.setBrush(Qt.NoBrush)
            p.setPen(QColor(70, 70, 70))
            sub = c.subtitle if c.offset is not None else (c.error or "no KB: can't hang")
            p.drawText(box.adjusted(2, 14, -2, 0), Qt.AlignHCenter | Qt.AlignTop,
                       fm.elidedText(sub, Qt.ElideRight, int(w - 4)))
            note = c.error or c.note if (c.has_raster and c.strip is None) else c.note
            if c.las_note:
                note = f"{note}  |  {c.las_note}" if note else c.las_note
            if c.zone in ("out", "partial"):
                p.setPen(QColor(200, 0, 0) if c.zone == "out" else QColor(200, 110, 0))
                note = (c.zone_note or ("out of zone?" if c.zone == "out" else "partly out of zone")) + "  " + note
            p.drawText(box.adjusted(2, 28, -2, 0), Qt.AlignHCenter | Qt.AlignTop,
                       fm.elidedText(note, Qt.ElideRight, int(w - 4)))
        p.setPen(QColor(150, 150, 150))
        p.drawLine(0, HEADER_H, vp.width(), HEADER_H)
        # active top chip
        d = self._def(self.active)
        if d is not None:
            txt = f"Picking: {d.name}"
            tw = fm.horizontalAdvance(txt) + 22
            chip = QRectF(vp.width() - tw - 8, HEADER_H + 6, tw, 18)
            p.setBrush(QColor(255, 255, 255, 230))
            p.setPen(QColor(d.color))
            p.drawRoundedRect(chip, 4, 4)
            p.fillRect(QRectF(chip.left() + 5, chip.top() + 5, 8, 8), QColor(d.color))
            p.setPen(QColor(20, 20, 20))
            p.drawText(chip.adjusted(17, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, txt)
        p.restore()
        self._update_mini()


def _nice_step(raw: float) -> float:
    if raw <= 0:
        return 100.0
    e = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 5, 10):
        if m * e >= raw:
            return m * e
    return 10 * e


class MiniMap(QWidget):
    """Overview of the whole section in a corner of the view: log thumbnails,
    the tops and a box for the part in view. Click or drag to move the view."""

    def __init__(self, view: "LogSectionView"):
        super().__init__(view)
        self.view = view
        self._grab = None               # offset of the press from the box centre (widget px)
        self._thumbs = {}               # column key -> QImage
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Overview: click or drag to move the section view")
        self.place()

    def place(self):
        v = self.view
        vp = v.viewport().geometry()           # in view coordinates (excludes scroll bars)
        w = int(max(120, min(240, vp.width() * 0.22)))
        h = int(max(100, min(320, vp.height() * 0.42)))
        self.setGeometry(vp.right() - w - 8, vp.bottom() - h - 8, w, h)
        self.raise_()

    # mapping: content rect (scene) <-> inner widget rect, x and y scaled separately
    def _frame(self):
        r = self.view._content_rect()
        pad_y = max(1.0, r.height() * 0.03)
        r = r.adjusted(-self.view.col_width * 0.15, -pad_y, self.view.col_width * 0.15, pad_y)
        inner = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        return r, inner

    def to_widget(self, x, y):
        r, inner = self._frame()
        return QPointF(inner.left() + (x - r.left()) / max(1e-9, r.width()) * inner.width(),
                       inner.top() + (y - r.top()) / max(1e-9, r.height()) * inner.height())

    def to_scene(self, pt: QPointF) -> QPointF:
        r, inner = self._frame()
        return QPointF(r.left() + (pt.x() - inner.left()) / max(1e-9, inner.width()) * r.width(),
                       r.top() + (pt.y() - inner.top()) / max(1e-9, inner.height()) * r.height())

    def _thumb(self, c):
        st = c.strip
        if st is None:
            return None
        img = self._thumbs.get(c.key)
        if img is None:
            a = np.ascontiguousarray(st.levels[-1])
            img = QImage(a.data, a.shape[1], a.shape[0], a.strides[0], QImage.Format_Grayscale8).copy()
            if len(self._thumbs) > 200:
                self._thumbs.clear()
            self._thumbs[c.key] = img
        return img

    def box(self) -> QRectF:
        r = self.view.visible_scene_rect()
        a, b = self.to_widget(r.left(), r.top()), self.to_widget(r.right(), r.bottom())
        return QRectF(a, b).normalized()

    def paintEvent(self, e):  # noqa: N802
        v = self.view
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(255, 255, 255))
        p.setPen(QColor(120, 120, 120))
        p.drawRect(QRectF(self.rect()).adjusted(0, 0, -1, -1))
        if not v.columns:
            p.end()
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        inner = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setClipRect(inner)
        hung = [c for c in v.columns if c.offset is not None]
        for c in hung:
            st = c.strip
            a = self.to_widget(c.x, c.md_top + c.offset)
            b = self.to_widget(c.x + v.col_width, c.md_bottom + c.offset)
            rect = QRectF(a, b).normalized()
            img = self._thumb(c)
            if img is not None:
                y0 = self.to_widget(0, st.md_top + c.offset).y()
                y1 = self.to_widget(0, st.md_bottom + c.offset).y()
                p.drawImage(QRectF(rect.left(), y0, rect.width(), y1 - y0), img)
            else:
                p.fillRect(rect, QColor(225, 225, 225))
            p.setPen(QColor(150, 150, 150))
            p.setBrush(Qt.NoBrush)
            p.drawRect(rect)
        for d in v.defs:
            pts = [self.to_widget(c.x + v.col_width / 2, v.picks[(c.api10, d.name)] + c.offset)
                   for c in hung if (c.api10, d.name) in v.picks]
            if not pts:
                continue
            col = QColor(d.color)
            p.setPen(QPen(col, 2.0 if d.name == v.active else 1.2))
            for a, b in zip(pts, pts[1:]):
                p.drawLine(a, b)
            for a in pts:
                p.drawLine(QPointF(a.x() - 3, a.y()), QPointF(a.x() + 3, a.y()))
        bx = self.box()
        p.setPen(QPen(QColor(220, 40, 30), 1.6))
        p.setBrush(QColor(220, 40, 30, 35))
        p.drawRect(bx.intersected(inner).adjusted(0, 0, -0.5, -0.5) if not bx.contains(inner) else inner)
        p.end()

    def _go(self, pos):
        c = QPointF(pos) + (self._grab or QPointF(0, 0))
        self.view.centerOn(self.to_scene(c))
        self.update()

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() != Qt.LeftButton:
            return
        bx = self.box()
        self._grab = bx.center() - QPointF(e.pos()) if bx.contains(QPointF(e.pos())) else QPointF(0, 0)
        self._go(e.pos())

    def mouseMoveEvent(self, e):  # noqa: N802
        if e.buttons() & Qt.LeftButton and self._grab is not None:
            self._go(e.pos())

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._grab = None

    def wheelEvent(self, e):  # noqa: N802
        self.view.wheelEvent(e)
