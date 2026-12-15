"""The depth registration editor: the whole raster log image with its
registered sections, tie points and a depth grid; edit and save as LIC / DRA.

Mouse and keys (also in the window's help):
  drag a tie line ............. move it to another image row (its depth stays)
  double-click on a tie ....... edit its depth
  double-click in a section ... add a tie point there
  double-click outside ........ start a new section there
  drag a section edge ......... move the top / bottom / left / right edge
  Shift + drag in a section ... slide the whole depth grid (all ties)
  drag elsewhere .............. pan
  wheel ....................... scroll;  Ctrl + wheel: zoom;  Shift + wheel: zoom depth only
  Del ......................... delete the selected tie point
  Ctrl+Z / Ctrl+Y ............. undo / redo;  Ctrl+S: save;  F: fit the section
"""
from __future__ import annotations

import math
import os
from typing import Callable, Optional

import numpy as np
from qgis.PyQt.QtCore import QPointF, QRectF, Qt, QUrl, pyqtSignal
from qgis.PyQt.QtGui import (QBrush, QColor, QDesktopServices, QFont, QFontMetrics, QImage, QKeySequence,
                             QPainter, QPen, QTransform)
from qgis.PyQt.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDoubleSpinBox, QFormLayout,
                                 QGraphicsItem, QGraphicsScene, QGraphicsView, QGroupBox, QHBoxLayout,
                                 QHeaderView, QInputDialog, QLabel, QMenu, QMessageBox, QPushButton, QShortcut,
                                 QSplitter, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from .core import calibedit as ce
from .core.imagery import _halve, _normalise, read_window

HELP = __doc__.split("\n\n", 1)[1]
SEL = QColor(30, 110, 230)
OTHER = QColor(120, 120, 120)
TIE = QColor(230, 60, 20)
GRID = QColor(20, 150, 60)
BUDGET = 64_000_000          # source pixels kept at full resolution


def tr(s):
    return s


def load_image(path: str, width: int, height: int, budget: int = BUDGET):
    """(levels, reduce): gray uint8 pyramid of the whole image."""
    r = 1
    while (width // r) * (height // r) > budget:
        r *= 2
    a = _normalise(read_window(path, 0, 0, width, height, r))
    levels = [np.ascontiguousarray(a)]
    while levels[-1].shape[0] > 512 and levels[-1].shape[1] > 64:
        levels.append(_halve(levels[-1]))
    return levels, r


class ImageItem(QGraphicsItem):
    """The image in source pixel coordinates, drawn from the pyramid level that
    matches the zoom."""

    def __init__(self, width, height):
        super().__init__()
        self.w, self.h = width, height
        self.levels, self.r = [], 1
        self.setFlag(QGraphicsItem.ItemUsesExtendedStyleOption, True)

    def boundingRect(self):  # noqa: N802
        return QRectF(0, 0, self.w, self.h)

    def paint(self, p: QPainter, option, widget=None):
        ex = option.exposedRect.intersected(self.boundingRect())
        if ex.isEmpty():
            return
        if not self.levels:
            p.fillRect(ex, QColor(235, 235, 235))
            return
        t = p.worldTransform()
        s = min(abs(t.m11()), abs(t.m22())) or 1.0
        k = 0
        while k + 1 < len(self.levels) and self.r * 2 ** (k + 1) * s <= 1.0:
            k += 1
        a = self.levels[k]
        f = self.r * 2 ** k                        # source pixels per level pixel
        i0, i1 = max(0, int(ex.top() // f)), min(a.shape[0], int(math.ceil(ex.bottom() / f)) + 1)
        j0, j1 = max(0, int(ex.left() // f)), min(a.shape[1], int(math.ceil(ex.right() / f)) + 1)
        if i1 <= i0 or j1 <= j0:
            return
        sub = np.ascontiguousarray(a[i0:i1, j0:j1])
        img = QImage(sub.data, sub.shape[1], sub.shape[0], sub.strides[0], QImage.Format_Grayscale8)
        p.setRenderHint(QPainter.SmoothPixmapTransform, f * s < 1.5)
        p.drawImage(QRectF(j0 * f, i0 * f, (j1 - j0) * f, (i1 - i0) * f), img)
        del sub


class RegView(QGraphicsView):
    """Image view with the registration drawn on top (in screen pixels)."""
    aboutToChange = pyqtSignal()
    changed = pyqtSignal()
    committed = pyqtSignal()
    selectionChanged = pyqtSignal()
    hovered = pyqtSignal(float, object)            # row, md or None
    menuAt = pyqtSignal(float, float, object)      # x, row, global pos
    doubleAt = pyqtSignal(float, float)            # x, row

    def __init__(self, cal: ce.EditCal, parent=None):
        super().__init__(parent)
        self.cal = cal
        self.sel = 0 if cal.sections else -1
        self.sel_pt = -1
        self.show_grid = True
        self._drag = None
        self.setScene(QGraphicsScene(self))
        self.item = ImageItem(cal.width, cal.height)
        self.scene().addItem(self.item)
        self.scene().setSceneRect(QRectF(-200, -200, cal.width + 400, cal.height + 400))
        self.setBackgroundBrush(QColor(200, 200, 200))
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

    # ------------------------------------------------------------ helpers
    def set_image(self, levels, r):
        self.item.levels, self.item.r = levels, r
        self.viewport().update()

    def section(self) -> Optional[ce.EditSection]:
        return self.cal.sections[self.sel] if 0 <= self.sel < len(self.cal.sections) else None

    def vx(self, x):
        return self.viewportTransform().map(QPointF(x, 0)).x()

    def vy(self, y):
        return self.viewportTransform().map(QPointF(0, y)).y()

    def scene_pt(self, pos) -> QPointF:
        return self.mapToScene(pos)

    def sy(self):
        return abs(self.transform().m22()) or 1.0

    def fit_section(self, i: Optional[int] = None):
        i = self.sel if i is None else i
        if 0 <= i < len(self.cal.sections):
            s = self.cal.sections[i]
            w = (s.right or self.cal.width) - s.left
            rows = min(s.bottom - s.top, max(800, w * 3))
            self.fit_rect(QRectF(s.left - 40, s.top - 40, w + 80, rows + 80), keep_width=True)
        else:
            self.fit_rect(QRectF(0, 0, self.cal.width, min(self.cal.height, self.cal.width * 3)), keep_width=True)

    def fit_rect(self, r: QRectF, keep_width=False):
        vw, vh = max(1, self.viewport().width()), max(1, self.viewport().height())
        sx = vw / max(1.0, r.width())
        sy = sx if keep_width else min(sx, vh / max(1.0, r.height()))
        self.setTransform(QTransform.fromScale(sx, sy))
        self.centerOn(r.center().x(), r.top() + vh / sy / 2)

    def show_row(self, row: float):
        c = self.mapToScene(self.viewport().rect().center())
        self.centerOn(c.x(), row)

    # ------------------------------------------------------------ hit tests
    def _hit(self, pos):
        """('tie', i, j) | ('edge', i, side) | ('in', i) | None near a screen point."""
        x, y = pos.x(), pos.y()
        tol = 6
        order = ([self.sel] if self.sel >= 0 else []) + [i for i in range(len(self.cal.sections)) if i != self.sel]
        for i in order:
            s = self.cal.sections[i]
            L, R = self.vx(s.left), self.vx(s.right or self.cal.width)
            T, B = self.vy(s.top), self.vy(s.bottom)
            if L - 30 <= x <= R + 90:
                for j, (d, row) in enumerate(s.points):
                    if abs(self.vy(row) - y) <= tol:
                        return ("tie", i, j)
        for i in order:
            s = self.cal.sections[i]
            L, R = self.vx(s.left), self.vx(s.right or self.cal.width)
            T, B = self.vy(s.top), self.vy(s.bottom)
            if L - tol <= x <= R + tol:
                if abs(y - T) <= tol:
                    return ("edge", i, "top")
                if abs(y - B) <= tol:
                    return ("edge", i, "bottom")
            if T <= y <= B:
                if abs(x - L) <= tol:
                    return ("edge", i, "left")
                if abs(x - R) <= tol:
                    return ("edge", i, "right")
        for i, s in enumerate(self.cal.sections):
            if self.vy(s.top) <= y <= self.vy(s.bottom) and \
                    self.vx(s.left) - 30 <= x <= self.vx(s.right or self.cal.width) + 30:
                return ("in", i)
        return None

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, e):  # noqa: N802
        if e.button() != Qt.LeftButton:
            super().mousePressEvent(e)
            return
        h = self._hit(e.pos())
        sp = self.scene_pt(e.pos())
        if h and h[0] == "tie":
            self._select(h[1], h[2])
            self.aboutToChange.emit()
            self._drag = ("tie", h[1], h[2], sp.y() - self.cal.sections[h[1]].points[h[2]][1])
        elif h and h[0] == "edge":
            self._select(h[1], -1)
            self.aboutToChange.emit()
            self._drag = ("edge", h[1], h[2])
        elif h and h[0] == "in" and e.modifiers() & Qt.ShiftModifier:
            self._select(h[1], self.sel_pt if h[1] == self.sel else -1)
            self.aboutToChange.emit()
            s = self.cal.sections[h[1]]
            self._drag = ("slide", h[1], sp.y(), [p[1] for p in s.points])
        else:
            if h and h[0] == "in":
                self._select(h[1], -1 if h[1] != self.sel else self.sel_pt)
            self._drag = ("pan", e.pos(), self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            self.viewport().setCursor(Qt.ClosedHandCursor)
        e.accept()

    def mouseMoveEvent(self, e):  # noqa: N802
        sp = self.scene_pt(e.pos())
        d = self._drag
        if d is None:
            h = self._hit(e.pos())
            cur = Qt.ArrowCursor
            if h and h[0] == "tie":
                cur = Qt.SizeVerCursor
            elif h and h[0] == "edge":
                cur = Qt.SizeVerCursor if h[2] in ("top", "bottom") else Qt.SizeHorCursor
            self.viewport().setCursor(cur)
            i = self.cal.section_at(sp.y())
            md = self.cal.sections[i].md_at(sp.y(), self.cal.dpi) if i is not None else None
            self.hovered.emit(sp.y(), md)
            return
        if d[0] == "pan":
            dp = e.pos() - d[1]
            self.horizontalScrollBar().setValue(d[2] - dp.x())
            self.verticalScrollBar().setValue(d[3] - dp.y())
            return
        s = self.cal.sections[d[1]]
        row = max(0.0, min(float(self.cal.height - 1), sp.y()))
        if d[0] == "tie":
            s.points[d[2]][1] = round(row - d[3], 1)
        elif d[0] == "slide":
            dy = sp.y() - d[2]
            for p, r0 in zip(s.points, d[3]):
                p[1] = round(r0 + dy, 1)
        elif d[0] == "edge":
            side = d[2]
            if side == "top":
                s.top = int(row)
            elif side == "bottom":
                s.footer = int(max(s.top + 1, row))
            elif side == "left":
                s.left = int(max(0, min(sp.x(), (s.right or self.cal.width) - 10)))
            elif side == "right":
                s.right = int(min(self.cal.width, max(sp.x(), s.left + 10)))
            self.cal.normalise()
        self.changed.emit()
        self.viewport().update()

    def mouseReleaseEvent(self, e):  # noqa: N802
        d, self._drag = self._drag, None
        self.viewport().setCursor(Qt.ArrowCursor)
        if d is not None and d[0] != "pan":
            self.cal.normalise()
            self.committed.emit()
        self.viewport().update()

    def mouseDoubleClickEvent(self, e):  # noqa: N802
        sp = self.scene_pt(e.pos())
        self.doubleAt.emit(sp.x(), sp.y())

    def contextMenuEvent(self, e):  # noqa: N802
        sp = self.scene_pt(e.pos())
        h = self._hit(e.pos())
        if h and h[0] == "tie":
            self._select(h[1], h[2])
        elif h:
            self._select(h[1], -1)
        self.menuAt.emit(sp.x(), sp.y(), e.globalPos())

    def wheelEvent(self, e):  # noqa: N802
        mods = e.modifiers()
        dy = e.angleDelta().y() or e.angleDelta().x()
        if mods & (Qt.ControlModifier | Qt.ShiftModifier):
            f = 1.25 if dy > 0 else 0.8
            self.scale(1.0 if mods & Qt.ShiftModifier and not mods & Qt.ControlModifier else f, f)
            self.viewport().update()
            return
        super().wheelEvent(e)

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key_F:
            self.fit_section()
            return
        super().keyPressEvent(e)

    def _select(self, i, j=-1):
        if (i, j) != (self.sel, self.sel_pt):
            self.sel, self.sel_pt = i, j
            self.selectionChanged.emit()
        self.viewport().update()

    # ------------------------------------------------------------ drawing
    def drawForeground(self, p: QPainter, rect: QRectF):  # noqa: N802
        p.save()
        p.resetTransform()
        vw, vh = self.viewport().width(), self.viewport().height()
        font = QFont(self.font())
        font.setPointSizeF(8.5)
        p.setFont(font)
        fm = QFontMetrics(font)
        for i, s in enumerate(self.cal.sections):
            sel = i == self.sel
            col = SEL if sel else OTHER
            L, R = self.vx(s.left), self.vx(s.right or self.cal.width)
            T, B = self.vy(s.top), self.vy(s.bottom)
            if B < -50 or T > vh + 50:
                continue
            if s.header_top is not None and s.header_top < s.top:
                p.fillRect(QRectF(L, self.vy(s.header_top), R - L, T - self.vy(s.header_top)),
                           QBrush(QColor(255, 220, 120, 60), Qt.BDiagPattern))
            pen = QPen(col, 2.5 if sel else 1.2, Qt.SolidLine if sel else Qt.DashLine)
            p.setPen(pen)
            p.setBrush(QColor(30, 110, 230, 10) if sel else Qt.NoBrush)
            p.drawRect(QRectF(L, T, R - L, B - T))
            ipf = s.ipf(self.cal.dpi)
            tag = f"{i + 1}  {(s.label or '').replace('_', ' ').strip()}".rstrip()
            if ipf:
                tag += f"   {ipf:.2f} in/100 ft"
            rms = s.rms(self.cal.dpi)
            if rms is not None:
                tag += f"   rms {rms:.1f} ft"
            ty = max(T, 2)
            if ty < B - 14:
                p.fillRect(QRectF(L + 2, ty + 2, fm.horizontalAdvance(tag) + 8, fm.height() + 2), QColor(255, 255, 255, 220))
                p.setPen(col)
                p.drawText(QPointF(L + 6, ty + 2 + fm.ascent()), tag)
            f = s.fit(self.cal.dpi)
            if f is None:
                if sel and ty < B - 34:
                    msg = tr("double-click two printed depths to tie this section")
                    p.fillRect(QRectF(L + 2, ty + 20, fm.horizontalAdvance(msg) + 8, fm.height() + 2), QColor(255, 240, 200, 230))
                    p.setPen(QColor(150, 60, 0))
                    p.drawText(QPointF(L + 6, ty + 20 + fm.ascent()), msg)
            elif self.show_grid:
                self._grid(p, fm, s, f, L, R, max(T, 0), min(B, vh), sel)
            for j, (depth, row) in enumerate(s.points):
                y = self.vy(row)
                if y < -10 or y > vh + 10:
                    continue
                hot = sel and j == self.sel_pt
                p.setPen(QPen(TIE, 2.5 if hot else 1.5))
                p.drawLine(QPointF(L - 24, y), QPointF(R, y))
                p.setBrush(TIE if hot else QColor(255, 255, 255))
                p.drawEllipse(QPointF(L - 24, y), 5, 5)
                res = s.residuals(self.cal.dpi)[j]
                txt = f"{depth:,.1f}" + (f"  ({res:+.1f})" if res is not None and len(s.points) > 2 else "")
                w = fm.horizontalAdvance(txt) + 8
                bx = R + 4 if R + 4 + w <= vw else min(R, vw) - w - 4      # inside the log if no room
                box = QRectF(bx, y - fm.height() / 2 - 1, w, fm.height() + 2)
                p.fillRect(box, QColor(255, 255, 255, 230))
                p.setPen(TIE)
                p.drawText(box, Qt.AlignCenter, txt)
        p.restore()

    def _grid(self, p, fm, s, f, L, R, T, B, sel):
        """Depth lines from the fit: the registration drawn over the log, to
        compare with the printed grid."""
        a, b = f
        spf = self.sy() / b                       # screen px per ft
        if spf <= 0:
            return
        minor = None
        for st in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000):
            if st * spf >= 7:
                minor = st
                break
        if minor is None:
            return
        major = minor * (5 if str(minor)[0] == "2" else 10) if minor < 100 else minor * 5
        md_t = a + b * self.mapToScene(0, int(T)).y()
        md_b = a + b * self.mapToScene(0, int(B)).y()
        k0, k1 = math.ceil(md_t / minor), math.floor(md_b / minor)
        if k1 - k0 > 2000:
            return
        alpha = 150 if sel else 70
        for k in range(k0, k1 + 1):
            md = k * minor
            y = self.vy((md - a) / b)
            is_major = abs(md / major - round(md / major)) < 1e-6
            p.setPen(QPen(QColor(GRID.red(), GRID.green(), GRID.blue(), alpha if is_major else alpha // 2),
                          1.3 if is_major else 0.7))
            p.drawLine(QPointF(L, y), QPointF(R, y))
            if is_major:
                txt = f"{md:,.0f}"
                w = fm.horizontalAdvance(txt) + 6
                p.fillRect(QRectF(L + 2, y - fm.height() - 1, w, fm.height()), QColor(255, 255, 255, 200))
                p.setPen(QColor(0, 110, 40))
                p.drawText(QPointF(L + 5, y - 3), txt)


class RegEditDialog(QDialog):
    """saved(EditCal, {ext: path}, move_picks)"""
    saved = pyqtSignal(object, dict, bool)

    def __init__(self, cal: ce.EditCal, title: str = "", n_picks: int = 0,
                 loader: Optional[Callable] = None, parent=None, focus_md: Optional[float] = None):
        super().__init__(parent)
        self.cal = cal
        self.n_picks = n_picks
        self.save_folder = None        # None: beside the registration file / image (tests set a folder)
        self.undo, self.redo = [], []
        self.dirty = False
        self._busy = False
        self.setWindowTitle(tr("Depth registration: {}").format(title or os.path.basename(cal.image_path)))
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint | Qt.WindowMinimizeButtonHint)
        self.resize(1250, 900)
        self.view = RegView(cal, self)
        self._build()
        v = self.view
        v.aboutToChange.connect(self._snapshot)
        v.changed.connect(lambda: self._refresh(tables=False))
        v.committed.connect(lambda: self._refresh())
        v.selectionChanged.connect(lambda: self._refresh())
        v.hovered.connect(self._hover)
        v.menuAt.connect(self._menu)
        v.doubleAt.connect(self._double)
        for seq, fn in ((QKeySequence.Undo, self.do_undo), (QKeySequence.Redo, self.do_redo),
                        (QKeySequence.Save, self.save_and_close), (QKeySequence.Delete, self.delete_tie)):
            QShortcut(seq, self, fn)
        self._refresh()
        self._focus_md = focus_md
        if loader is not None:
            self.status.setText(tr("reading the image…"))
            loader(cal.image_path, cal.width, cal.height, self._image_loaded)

    # ------------------------------------------------------------ layout
    def _build(self):
        side = QWidget()
        lay = QVBoxLayout(side)
        lay.setContentsMargins(4, 4, 4, 4)
        c = self.cal
        src = c.source or tr("(none)")
        who = f" ({c.creator})" if c.creator else ""
        self.info = QLabel(f"<b>{os.path.basename(c.image_path)}</b><br>{c.width:,} × {c.height:,} px"
                           f"<br>{tr('Registration')}: {os.path.basename(src)}{who}")
        self.info.setWordWrap(True)
        self.info.setToolTip(f"{c.image_path}\n{src}")
        lay.addWidget(self.info)
        row = QHBoxLayout()
        self.b_text = QPushButton(tr("Open file in text editor"))
        self.b_text.setToolTip(tr("Open the LIC / DRA file in the program Windows uses for it"))
        self.b_text.clicked.connect(self._open_text)
        self.b_text.setEnabled(c.source_kind in ("lic", "dra") and os.path.exists(c.source))
        b_img = QPushButton(tr("Open image"))
        b_img.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(c.image_path)))
        row.addWidget(self.b_text)
        row.addWidget(b_img)
        lay.addLayout(row)

        g = QGroupBox(tr("Sections"))
        gl = QVBoxLayout(g)
        self.secs = QTableWidget(0, 8)
        self.secs.setHorizontalHeaderLabels([tr("Label"), tr("Top"), tr("Bottom"), tr("Left"), tr("Right"),
                                             tr("Ties"), tr("in/100ft"), tr("RMS ft")])
        self.secs.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.secs.setSelectionMode(QAbstractItemView.SingleSelection)
        self.secs.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.secs.horizontalHeader().setStretchLastSection(True)
        self.secs.setMaximumHeight(150)
        self.secs.itemSelectionChanged.connect(self._sec_selected)
        self.secs.itemChanged.connect(self._sec_edited)
        gl.addWidget(self.secs)
        r2 = QHBoxLayout()
        b = QPushButton(tr("New section"))
        b.setToolTip(tr("A new section over the rows in view (or double-click outside the sections)"))
        b.clicked.connect(lambda: self.new_section(None))
        r2.addWidget(b)
        b = QPushButton(tr("Delete section"))
        b.clicked.connect(self.delete_section)
        r2.addWidget(b)
        b = QPushButton(tr("Fit"))
        b.setToolTip(tr("Zoom to the selected section (F)"))
        b.clicked.connect(lambda: self.view.fit_section())
        r2.addWidget(b)
        gl.addLayout(r2)
        lay.addWidget(g)

        g = QGroupBox(tr("Tie points of the selected section"))
        gl = QVBoxLayout(g)
        self.ties = QTableWidget(0, 3)
        self.ties.setHorizontalHeaderLabels([tr("Depth ft"), tr("Image row"), tr("Misfit ft")])
        self.ties.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.ties.setSelectionMode(QAbstractItemView.SingleSelection)
        self.ties.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.ties.itemSelectionChanged.connect(self._tie_selected)
        self.ties.itemChanged.connect(self._tie_edited)
        gl.addWidget(self.ties)
        r3 = QHBoxLayout()
        b = QPushButton(tr("Add tie"))
        b.setToolTip(tr("Add a tie point at the middle of the view (or double-click on the log)"))
        b.clicked.connect(lambda: self.add_tie(None))
        r3.addWidget(b)
        b = QPushButton(tr("Delete tie"))
        b.clicked.connect(self.delete_tie)
        r3.addWidget(b)
        gl.addLayout(r3)
        f = QFormLayout()
        r4 = QHBoxLayout()
        self.shift = QDoubleSpinBox()
        self.shift.setRange(-50000, 50000)
        self.shift.setDecimals(1)
        self.shift.setSuffix(" ft")
        b = QPushButton(tr("Apply"))
        b.setToolTip(tr("Add this to the depth of every tie point of the section (a bulk depth shift)"))
        b.clicked.connect(self.shift_depths)
        r4.addWidget(self.shift)
        r4.addWidget(b)
        f.addRow(tr("Shift depths"), r4)
        self.scale = QDoubleSpinBox()
        self.scale.setRange(0, 100)
        self.scale.setDecimals(2)
        self.scale.setSpecialValueText(tr("from label"))
        self.scale.setToolTip(tr("Used when a section has a single tie point: the depth scale in inches "
                                 "per 100 ft (1, 2, 2.5, 5...) at the image DPI"))
        self.scale.valueChanged.connect(self._scale_changed)
        f.addRow(tr("Scale, in/100 ft"), self.scale)
        self.dpi = QDoubleSpinBox()
        self.dpi.setRange(0, 2400)
        self.dpi.setDecimals(0)
        self.dpi.setValue(self.cal.dpi)
        self.dpi.setSpecialValueText(tr("unknown"))
        self.dpi.valueChanged.connect(self._dpi_changed)
        f.addRow(tr("Image DPI"), self.dpi)
        gl.addLayout(f)
        lay.addWidget(g, 1)

        self.grid = QCheckBox(tr("Depth grid from the registration"))
        self.grid.setChecked(True)
        self.grid.setToolTip(tr("Green depth lines computed from the tie points: they should sit on the "
                                "printed depth grid of the log"))
        self.grid.toggled.connect(self._grid_toggled)
        lay.addWidget(self.grid)

        g = QGroupBox(tr("Save"))
        gl = QVBoxLayout(g)
        r5 = QHBoxLayout()
        tg = ce.targets(self.cal)
        self.f_lic = QCheckBox("LIC (Petra)")
        self.f_dra = QCheckBox("DRA (GeoGraphix / MJ)")
        self.f_lic.setChecked(True)
        self.f_dra.setChecked(c.source_kind != "lic" or os.path.exists(tg["dra"]))
        r5.addWidget(self.f_lic)
        r5.addWidget(self.f_dra)
        gl.addLayout(r5)
        self.target = QLabel(tr("to {}").format(os.path.dirname(tg["lic"])))
        self.target.setWordWrap(True)
        self.target.setToolTip(tr("A file that is already there is kept once as <name>.orig before it is "
                                  "replaced"))
        gl.addWidget(self.target)
        self.move_picks = QCheckBox(tr("Move {} pick(s) on this log with the image").format(self.n_picks))
        self.move_picks.setToolTip(tr("Keep picks on the same feature of the log: their depths change with "
                                      "the registration. Off: picks keep their depths."))
        self.move_picks.setChecked(True)
        self.move_picks.setVisible(self.n_picks > 0)
        gl.addWidget(self.move_picks)
        r6 = QHBoxLayout()
        self.b_undo = QToolButton()
        self.b_undo.setText(tr("Undo"))
        self.b_undo.clicked.connect(self.do_undo)
        self.b_redo = QToolButton()
        self.b_redo.setText(tr("Redo"))
        self.b_redo.clicked.connect(self.do_redo)
        hb = QToolButton()
        hb.setText("?")
        hb.setToolTip(HELP)
        hb.clicked.connect(lambda: QMessageBox.information(self, tr("Depth registration editor"), HELP))
        self.b_save = QPushButton(tr("Save"))
        self.b_save.setDefault(False)
        self.b_save.setAutoDefault(False)
        self.b_save.setToolTip(tr("Save the registration and close (Ctrl+S)"))
        self.b_save.clicked.connect(self.save_and_close)
        b_close = QPushButton(tr("Close"))
        b_close.setAutoDefault(False)
        b_close.clicked.connect(self.reject)
        for w in (self.b_undo, self.b_redo, hb):
            r6.addWidget(w)
        r6.addStretch(1)
        r6.addWidget(self.b_save)
        r6.addWidget(b_close)
        gl.addLayout(r6)
        lay.addWidget(g)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.RichText)
        self.status.setToolTip(tr("Click a problem to zoom to it"))
        self.status.linkActivated.connect(self.go_to_problem)
        lay.addWidget(self.status)
        self.readout = QLabel("")
        lay.addWidget(self.readout)

        sp = QSplitter(Qt.Horizontal)
        sp.addWidget(self.view)
        sp.addWidget(side)
        sp.setStretchFactor(0, 3)
        sp.setStretchFactor(1, 1)
        sp.setSizes([850, 400])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(2, 2, 2, 2)
        outer.addWidget(sp)

    # ------------------------------------------------------------ image
    def _image_loaded(self, result, err=None):
        if err is not None or result is None:
            self.status.setText(tr("Can't read the image: {}").format(err))
            return
        self.view.set_image(*result)
        self._refresh()

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        if not getattr(self, "_shown", False):
            self._shown = True
            self.view.fit_section()
            if self._focus_md is not None:
                s = self.view.section()
                r = s.row_at(self._focus_md, self.cal.dpi) if s is not None else None
                if r is not None:
                    self.view.show_row(r)

    # ------------------------------------------------------------ undo
    def _snapshot(self):
        self.undo.append(self.cal.copy())
        self.redo.clear()
        del self.undo[:-100]
        self.dirty = True

    def _restore(self, cal):
        self.cal.__dict__.update(cal.copy().__dict__)
        self.view.sel = min(self.view.sel, len(self.cal.sections) - 1)
        self.view.sel_pt = -1
        self._refresh()

    def do_undo(self):
        if self.undo:
            self.redo.append(self.cal.copy())
            self._restore(self.undo.pop())
            self.dirty = True

    def do_redo(self):
        if self.redo:
            self.undo.append(self.cal.copy())
            self._restore(self.redo.pop())
            self.dirty = True

    # ------------------------------------------------------------ tables
    def _refresh(self, tables=True):
        v, c = self.view, self.cal
        self._busy = True
        try:
            if tables:
                self.secs.setRowCount(len(c.sections))
                for i, s in enumerate(c.sections):
                    ipf, rms = s.ipf(c.dpi), s.rms(c.dpi)
                    vals = [s.label, s.top, s.bottom, s.left, s.right or c.width, len(s.points),
                            f"{ipf:.2f}" if ipf else "", f"{rms:.1f}" if rms is not None else ""]
                    for k, val in enumerate(vals):
                        it = QTableWidgetItem(str(val))
                        if k not in (0, 1, 3, 4):
                            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                        self.secs.setItem(i, k, it)
                if 0 <= v.sel < len(c.sections):
                    self.secs.selectRow(v.sel)
                else:
                    self.secs.clearSelection()
            s = v.section()
            pts = s.points if s is not None else []
            res = s.residuals(c.dpi) if s is not None else []
            if tables or self.ties.rowCount() != len(pts):
                self.ties.setRowCount(len(pts))
            for j, (d, row) in enumerate(pts):
                r = res[j] if j < len(res) else None
                for k, val in enumerate((f"{d:.1f}", f"{row:.1f}", f"{r:+.2f}" if r is not None and len(pts) > 2 else "")):
                    it = self.ties.item(j, k)
                    if it is None:
                        it = QTableWidgetItem()
                        self.ties.setItem(j, k, it)
                    it.setText(val)
                    if k == 2:
                        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            if tables:
                if 0 <= v.sel_pt < len(pts):
                    self.ties.selectRow(v.sel_pt)
                else:
                    self.ties.clearSelection()
                if s is not None:
                    self.scale.setValue(s.scale_ipf or 0.0)
            probs = c.problems_at()
            if probs:
                import html
                self.status.setText("<br>".join(
                    f"<a href='{i}:{row:.0f}' style='color:#b04000'>{html.escape(msg)}</a>"
                    for msg, i, row in probs))
            else:
                self.status.setText(tr("unsaved changes") if self.dirty else "")
            self.b_save.setEnabled(not probs and (self.f_lic.isChecked() or self.f_dra.isChecked()))
            self.b_undo.setEnabled(bool(self.undo))
            self.b_redo.setEnabled(bool(self.redo))
            self.setWindowTitle(self.windowTitle().rstrip(" *") + (" *" if self.dirty else ""))
        finally:
            self._busy = False
        v.viewport().update()

    def go_to_problem(self, href: str):
        """Select the section of a problem and zoom to its row."""
        try:
            i, row = href.split(":")
            i, row = int(i), float(row)
        except ValueError:
            return
        v = self.view
        if 0 <= i < len(self.cal.sections):
            v.sel, v.sel_pt = i, -1
            s = self.cal.sections[i]
            near = [j for j, p in enumerate(s.points) if abs(p[1] - row) < 1]
            if near:
                v.sel_pt = near[0]
            w = (s.right or self.cal.width) - s.left
            v.fit_rect(QRectF(s.left - 40, row - w * 0.6, w + 80, w * 1.2), keep_width=True)
            v.show_row(row)
            self._refresh()

    def _sec_selected(self):
        if self._busy:
            return
        rows = {i.row() for i in self.secs.selectedIndexes()}
        if rows:
            i = min(rows)
            if i != self.view.sel:
                self.view.sel, self.view.sel_pt = i, -1
                self.view.fit_section(i)
                self._refresh()

    def _sec_edited(self, it):
        if self._busy:
            return
        s = self.cal.sections[it.row()]
        self._snapshot()
        try:
            if it.column() == 0:
                s.label = it.text().strip()
            else:
                v = int(float(it.text()))
                if it.column() == 1:
                    s.top = v
                elif it.column() == 3:
                    s.left = v
                elif it.column() == 4:
                    s.right = v
        except ValueError:
            self.undo.pop()
        self.cal.sort()
        self._refresh()

    def _tie_selected(self):
        if self._busy:
            return
        rows = {i.row() for i in self.ties.selectedIndexes()}
        if rows:
            j = min(rows)
            self.view.sel_pt = j
            s = self.view.section()
            if s is not None and j < len(s.points):
                r = s.points[j][1]
                top, bot = self.view.mapToScene(0, 0).y(), self.view.mapToScene(0, self.view.viewport().height()).y()
                if not top <= r <= bot:
                    self.view.show_row(r)
            self.view.viewport().update()

    def _tie_edited(self, it):
        if self._busy:
            return
        s = self.view.section()
        if s is None or it.row() >= len(s.points) or it.column() > 1:
            return
        try:
            val = float(it.text().replace(",", ""))
        except ValueError:
            self._refresh()
            return
        self._snapshot()
        s.points[it.row()][it.column()] = val
        self._refresh()

    def _scale_changed(self, v):
        if self._busy:
            return
        s = self.view.section()
        if s is not None:
            s.scale_ipf = v or None
            self.dirty = True
            self._refresh(tables=False)

    def _dpi_changed(self, v):
        self.cal.dpi = float(v)
        self._refresh()

    def _grid_toggled(self, on):
        self.view.show_grid = on
        self.view.viewport().update()

    def _hover(self, row, md):
        t = f"row {row:,.0f}"
        if md is not None:
            t += f"   MD {md:,.1f} ft"
        self.readout.setText(t)

    # ------------------------------------------------------------ edits
    def _ask_depth(self, title, value):
        v, ok = QInputDialog.getDouble(self, title, tr("Depth (ft MD) printed at this line"), value,
                                       -1000, 60000, 1)
        return v if ok else None

    def add_tie(self, row: Optional[float]):
        s = self.view.section()
        if s is None:
            QMessageBox.information(self, tr("Tie point"), tr("Select or create a section first."))
            return
        if row is None:
            row = self.view.mapToScene(self.view.viewport().rect().center()).y()
        guess = s.md_at(row, self.cal.dpi)
        if guess is not None:
            step = 10.0 if s.fit(self.cal.dpi)[1] * 20 < 10 else 100.0
            guess = round(guess / step) * step
        d = self._ask_depth(tr("New tie point"), guess if guess is not None else 0.0)
        if d is None:
            return
        self._snapshot()
        s.points.append([float(d), round(float(row), 1)])
        s.points.sort(key=lambda p: p[1])
        self.view.sel_pt = next(j for j, p in enumerate(s.points) if p[1] == round(float(row), 1))
        if row < s.top:
            s.top = int(row)
        self.cal.sort()
        self._refresh()

    def edit_tie(self, j):
        s = self.view.section()
        if s is None or not 0 <= j < len(s.points):
            return
        d = self._ask_depth(tr("Tie point depth"), s.points[j][0])
        if d is None:
            return
        self._snapshot()
        s.points[j][0] = float(d)
        self._refresh()

    def delete_tie(self):
        s = self.view.section()
        j = self.view.sel_pt
        if s is None or not 0 <= j < len(s.points):
            return
        self._snapshot()
        del s.points[j]
        self.view.sel_pt = -1
        self._refresh()

    def shift_depths(self):
        s = self.view.section()
        dz = self.shift.value()
        if s is None or not dz:
            return
        self._snapshot()
        for p in s.points:
            p[0] += dz
        self._refresh()

    def new_section(self, row: Optional[float]):
        v, c = self.view, self.cal
        if row is None:
            top = max(0, int(v.mapToScene(0, 0).y()))
            bot = min(c.height, int(v.mapToScene(0, v.viewport().height()).y()))
        else:
            top, bot = int(row), c.height
        left = c.sections[v.sel].left if v.section() is not None else 0
        right = c.sections[v.sel].right if v.section() is not None else c.width
        self._snapshot()
        new = ce.EditSection(points=[], top=top, bottom=bot, left=left, right=right, header_top=None,
                             group_id=max([s.group_id for s in c.sections] + [-1]) + 1)
        c.sections.append(new)
        c.sort()
        v.sel, v.sel_pt = c.sections.index(new), -1
        self._refresh()

    def delete_section(self):
        v = self.view
        if v.section() is None:
            return
        if QMessageBox.question(self, tr("Delete section"), tr("Delete section {} and its tie points?").format(
                v.sel + 1)) != QMessageBox.Yes:
            return
        self._snapshot()
        del self.cal.sections[v.sel]
        self.cal.normalise()
        v.sel = min(v.sel, len(self.cal.sections) - 1)
        v.sel_pt = -1
        self._refresh()

    def _double(self, x, row):
        v = self.view
        h = v._hit(v.mapFromScene(QPointF(x, row)))
        if h and h[0] == "tie":
            v.sel, v.sel_pt = h[1], h[2]
            self.edit_tie(h[2])
        elif h and h[0] in ("in", "edge"):
            v.sel = h[1]
            self.add_tie(row)
        else:
            if QMessageBox.question(self, tr("New section"), tr("Start a new log section at row {:,.0f}?").format(
                    row)) == QMessageBox.Yes:
                self.new_section(row)

    def _menu(self, x, row, gpos):
        v = self.view
        m = QMenu(self)
        s = v.section()
        i = self.cal.section_at(row)
        if s is not None and 0 <= v.sel_pt < len(s.points):
            j = v.sel_pt
            m.addAction(tr("Edit depth of tie {:,.1f}…").format(s.points[j][0]), lambda: self.edit_tie(j))
            m.addAction(tr("Delete tie {:,.1f}").format(s.points[j][0]), self.delete_tie)
            m.addSeparator()
        if i is not None:
            m.addAction(tr("Add tie point here…"), lambda: (setattr(v, "sel", i), self.add_tie(row)))
            m.addAction(tr("Section {} starts here").format(i + 1), lambda: self._set_edge(i, "top", row))
            m.addAction(tr("Section {} ends here").format(i + 1), lambda: self._set_edge(i, "bottom", row))
            m.addAction(tr("Left edge here"), lambda: self._set_edge(i, "left", x))
            m.addAction(tr("Right edge here"), lambda: self._set_edge(i, "right", x))
            m.addSeparator()
        m.addAction(tr("New section starting here"), lambda: self.new_section(row))
        if s is not None:
            m.addAction(tr("Delete section {}").format(v.sel + 1), self.delete_section)
        m.exec_(gpos)

    def _set_edge(self, i, side, val):
        self._snapshot()
        s = self.cal.sections[i]
        if side == "top":
            s.top = int(val)
        elif side == "bottom":
            s.footer = int(max(s.top + 1, val))
        elif side == "left":
            s.left = int(val)
        elif side == "right":
            s.right = int(val)
        self.cal.sort()
        self._refresh()

    # ------------------------------------------------------------ files
    def _open_text(self):
        if self.cal.source and os.path.exists(self.cal.source):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.cal.source))

    def save(self):
        probs = self.cal.problems()
        if probs:
            QMessageBox.warning(self, tr("Save"), "\n".join(probs))
            return False
        fmts = [e for e, cb in (("lic", self.f_lic), ("dra", self.f_dra)) if cb.isChecked()]
        if not fmts:
            return False
        try:
            written = ce.save(self.cal, fmts, folder=self.save_folder)
        except OSError as e:
            from qgis.PyQt.QtWidgets import QFileDialog
            folder = QFileDialog.getExistingDirectory(self, tr("Can't write there ({}). Save to folder").format(e))
            if not folder:
                return False
            written = ce.save(self.cal, fmts, folder=folder)
        self.dirty = False
        self.saved.emit(self.cal, written, self.move_picks.isChecked() and self.n_picks > 0)
        self.cal.source = written.get("lic") or written.get("dra")
        self.cal.source_kind = "lic" if "lic" in written else "dra"
        self.cal.creator = ce.CREATOR
        c = self.cal
        self.info.setText(f"<b>{os.path.basename(c.image_path)}</b><br>{c.width:,} × {c.height:,} px"
                          f"<br>{tr('Registration')}: {os.path.basename(c.source)} ({c.creator})")
        self.info.setToolTip(f"{c.image_path}\n{c.source}")
        self.b_text.setEnabled(True)
        self._refresh(tables=False)
        self.status.setText(tr("saved {} in {}").format(", ".join(os.path.basename(p) for p in written.values()),
                                                       os.path.dirname(next(iter(written.values())))))
        self.status.setToolTip("\n".join(written.values()))
        return True

    def save_and_close(self):
        if self.save():
            self.accept()
            return True
        return False

    def reject(self):
        """Close (button, Esc or the window's X); asks about unsaved changes."""
        if self.dirty:
            r = QMessageBox.question(self, tr("Depth registration"), tr("Save the changes?"),
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if r == QMessageBox.Cancel or (r == QMessageBox.Save and not self.save()):
                return
        super().reject()
