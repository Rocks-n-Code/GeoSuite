"""The Xsec control dock: section path, inputs (rasters, point clouds, meshes),
sampling and display options, update and export."""
from __future__ import annotations

import os

from qgis.core import (QgsCoordinateReferenceSystem, QgsFieldProxyModel, QgsMapLayer,
                       QgsMapLayerProxyModel, QgsProject, QgsWkbTypes)
from qgis.gui import (QgsCollapsibleGroupBox, QgsColorButton, QgsDockWidget, QgsFieldComboBox,
                      QgsMapLayerComboBox, QgsProjectionSelectionWidget)
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox,
                                 QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                                 QFormLayout, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                                 QListWidget, QListWidgetItem, QPushButton, QRadioButton,
                                 QScrollArea, QSpinBox, QTableWidget, QToolButton, QVBoxLayout,
                                 QWidget)

from . import qgis_io as qio
from .config import (MESH_ROLES, POINT_ROLES, RASTER_ROLES, ROLE_LABELS,
                     ROLE_LABELS_POINTS_HORIZON, ROLE_TIPS, ROLE_TIPS_POINTS_HORIZON, InputItem,
                     SectionConfig, guess_role)

MESH_FILTER = "Meshes (*.stl *.STL *.ts *.TS *.obj *.OBJ);;STL (*.stl *.STL);;GOCAD TSurf (*.ts);;OBJ (*.obj)"


def tr(s):
    from qgis.PyQt.QtCore import QCoreApplication
    return QCoreApplication.translate("XsecDock", s)


def _role_label(kind, role):
    if kind == "points" and role == "horizon":
        return ROLE_LABELS_POINTS_HORIZON
    return ROLE_LABELS[role]


def _role_tip(kind, role):
    if kind == "points" and role == "horizon":
        return ROLE_TIPS_POINTS_HORIZON
    return ROLE_TIPS[role]


def _spin(lo, hi, dec=2, val=0.0, special=None, suffix="", step=None):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setValue(val)
    if special:
        s.setSpecialValueText(special)
    if suffix:
        s.setSuffix(suffix)
    if step:
        s.setSingleStep(step)
    return s


class LayerPickDialog(QDialog):
    """Pick project layers of one kind: tick them, or select several rows
    (Shift / Ctrl click) and press Space. Layers selected in the Layers panel
    start ticked."""

    def __init__(self, layers, title, parent=None, preselect=(), in_use=()):
        super().__init__(parent)
        self.setWindowTitle(title)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(tr("Tick layers, or select rows (Shift/Ctrl+click) and press Space.")))
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        pre, used = set(preselect), set(in_use)
        for lyr in layers:
            label = lyr.name() + (tr("  (already an input)") if lyr.id() in used else "")
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, lyr.id())
            it.setToolTip(f"{lyr.name()}\n{lyr.crs().authid()}\n{lyr.source()}")
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if lyr.id() in pre else Qt.Unchecked)
            if lyr.id() in used:
                it.setForeground(QColor("gray"))
            self.list.addItem(it)
        self.list.installEventFilter(self)
        lay.addWidget(self.list)
        if not layers:
            lay.addWidget(QLabel(tr("No suitable layers in the project.")))
        hb = QHBoxLayout()
        for text, fn in ((tr("All"), lambda: self._set_all(Qt.Checked)),
                         (tr("None"), lambda: self._set_all(Qt.Unchecked)),
                         (tr("Tick selected"), self._tick_selected)):
            b = QToolButton()
            b.setText(text)
            b.clicked.connect(fn)
            hb.addWidget(b)
        hb.addStretch(1)
        lay.addLayout(hb)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(360, 420)

    def _set_all(self, state):
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(state)

    def _tick_selected(self):
        sel = self.list.selectedItems()
        state = Qt.Unchecked if sel and all(i.checkState() == Qt.Checked for i in sel) else Qt.Checked
        for it in sel:
            it.setCheckState(state)

    def eventFilter(self, obj, ev):  # noqa: N802
        from qgis.PyQt.QtCore import QEvent
        if obj is self.list and ev.type() == QEvent.KeyPress and ev.key() == Qt.Key_Space:
            self._tick_selected()
            return True
        return super().eventFilter(obj, ev)

    def chosen(self):
        """Ticked layers; if none are ticked, the selected rows."""
        ticked = [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                  if self.list.item(i).checkState() == Qt.Checked]
        return ticked or [it.data(Qt.UserRole) for it in self.list.selectedItems()]


class ItemDialog(QDialog):
    """Details of one input: z conversion, z field, mesh CRS, slab, outline options."""

    def __init__(self, item: InputItem, parent=None, others=()):
        super().__init__(parent)
        self.item = item
        self.others = [o for o in others if o is not item]
        self.setWindowTitle(tr("Input settings: ") + item.name)
        form = QFormLayout(self)
        self.name = QComboBox()
        self.name.setEditable(True)
        self.name.setEditText(item.name)
        form.addRow(tr("Name"), self.name)
        self.group = QComboBox()
        self.group.setEditable(True)
        self.group.addItem("")
        for g in dict.fromkeys(o.group for o in self.others if o.group):
            self.group.addItem(g)
        self.group.setEditText(item.group)
        self.group.setToolTip(tr("Inputs in a group share one colour and opacity and one legend entry "
                                 "(e.g. 'Caverns'). Empty = no group."))
        form.addRow(tr("Group"), self.group)
        self.zs = _spin(-1e6, 1e6, 6, item.z_scale)
        self.zs.setToolTip(tr("Multiply values (e.g. 3.28084 for metres on a feet section, -1 for depths)."))
        form.addRow(tr("Z scale"), self.zs)
        self.zo = _spin(-1e9, 1e9, 3, item.z_offset)
        form.addRow(tr("Z offset"), self.zo)
        self.alpha = _spin(0, 1, 2, item.fill_alpha, step=0.05)
        form.addRow(tr("Fill opacity"), self.alpha)
        self.zf = self.slab = self.close = self.stat = self.crs = self.path = self.cuts = None
        self.relief = self.about = None
        if item.kind in ("raster", "points"):
            row = QHBoxLayout()
            self.relief = _spin(0.01, 1000, 2, item.relief or 1.0, step=1)
            self.relief.setPrefix("\u00d7 ")
            self.relief.setToolTip(tr("Exaggerate this surface's relief only (e.g. the ground surface), "
                                      "about a centre elevation that stays where it is: "
                                      "z' = centre + factor (z - centre). 1 = off."))
            self.about = _spin(-1e9, 1e9, 2, -1e9 if item.relief_about is None else item.relief_about,
                               special=tr("mid-range"))
            self.about.setToolTip(tr("Centre elevation of the exaggeration. 'mid-range': the middle of "
                                     "the surface's range along each section. Set an elevation (e.g. "
                                     "ground level) to keep crossing sections consistent."))
            row.addWidget(self.relief)
            row.addWidget(QLabel(tr("about")))
            row.addWidget(self.about, 1)
            form.addRow(tr("Relief exaggeration"), row)
        if item.kind == "points":
            lyr = QgsProject.instance().mapLayer(item.layer_id)
            self.zf = QgsFieldComboBox()
            self.zf.setFilters(QgsFieldProxyModel.Numeric)
            self.zf.setAllowEmptyFieldName(True)
            if lyr is not None:
                self.zf.setLayer(lyr)
            self.zf.setField(item.z_field)
            self.zf.setToolTip(tr("Empty: use the geometry Z."))
            form.addRow(tr("Z field (empty = geometry Z)"), self.zf)
            self.slab = _spin(0, 1e9, 2, item.slab, special=tr("section default"))
            self.slab.setToolTip(tr("Half-width of the slab of points projected onto the section, in map units."))
            form.addRow(tr("Slab half-width"), self.slab)
            self.close = QCheckBox(tr("Close the base (shell open at the bottom, e.g. top of salt)"))
            self.close.setChecked(item.close_base)
            form.addRow("", self.close)
            self.cuts = QCheckBox(tr("Cuts horizons (blank horizons inside the outline, e.g. salt)"))
            self.cuts.setChecked(item.cuts)
            form.addRow("", self.cuts)
            self.stat = QComboBox()
            self.stat.addItems(["median", "mean", "max", "min"])
            self.stat.setCurrentText(item.trace_stat)
            self.stat.setToolTip(tr("Statistic of the trace through a surface cloud ('max' = upper envelope)."))
            form.addRow(tr("Surface trace"), self.stat)
        if item.kind == "mesh":
            self.cuts = QCheckBox(tr("Cuts horizons (blank horizons inside closed cuts)"))
            self.cuts.setChecked(item.cuts)
            form.addRow("", self.cuts)
            self.path = QLabel(item.path)
            self.path.setWordWrap(True)
            form.addRow(tr("File"), self.path)
            self.crs = QgsProjectionSelectionWidget()
            self.crs.setOptionVisible(QgsProjectionSelectionWidget.CrsNotSet, True)
            if item.crs:
                self.crs.setCrs(QgsCoordinateReferenceSystem(item.crs))
            else:
                self.crs.setCrs(QgsCoordinateReferenceSystem())
            self.crs.setToolTip(tr("CRS of the mesh coordinates (mesh files don't store one). "
                                   "Not set = the section CRS."))
            row = QHBoxLayout()
            row.addWidget(self.crs, 1)
            g = QToolButton()
            g.setText(tr("Guess"))
            g.setToolTip(tr("Use the CRS of the project layers whose extent holds the mesh."))
            g.clicked.connect(self._guess_crs)
            row.addWidget(g)
            form.addRow(tr("Mesh CRS"), row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _guess_crs(self):
        from . import runner
        from qgis.PyQt.QtWidgets import QApplication, QMessageBox
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            c, box = runner.guess_mesh_crs(self.item.path)
        except Exception as e:  # noqa: BLE001
            c, box = None, str(e)
        finally:
            QApplication.restoreOverrideCursor()
        if c is not None:
            self.crs.setCrs(c)
        else:
            QMessageBox.information(self, tr("Mesh CRS"),
                                    tr("No project layer covers the mesh (x, y range {}). Choose its "
                                       "CRS by hand.").format(box))

    def apply(self):
        it = self.item
        new = self.name.currentText().strip()
        if new and new != it.name:
            others = [o.name for o in self.others]
            n, i = new, 2
            while n in others:
                n, i = f"{new}_{i}", i + 1
            it.name = n
        it.z_scale = self.zs.value()
        it.z_offset = self.zo.value()
        new_group = self.group.currentText().strip()
        alpha_changed = abs(self.alpha.value() - it.fill_alpha) > 1e-9
        it.fill_alpha = self.alpha.value()
        if new_group != it.group:
            ref = next((o for o in self.others if o.group == new_group), None) if new_group else None
            it.group = new_group
            if ref is not None and not alpha_changed:
                it.color, it.fill_alpha = ref.color, ref.fill_alpha
        if self.zf is not None:
            it.z_field = self.zf.currentField()
            it.slab = self.slab.value()
            it.close_base = self.close.isChecked()
            it.trace_stat = self.stat.currentText()
        if self.cuts is not None:
            it.cuts = self.cuts.isChecked()
        if self.relief is not None:
            it.relief = self.relief.value()
            a = self.about.value()
            it.relief_about = None if a <= self.about.minimum() else a
        if self.crs is not None:
            c = self.crs.crs()
            it.crs = c.authid() or (c.toWkt() if c.isValid() else "")


class XsecDock(QgsDockWidget):
    drawRequested = pyqtSignal()
    updateRequested = pyqtSignal()
    exportFigureRequested = pyqtSignal()
    exportGpkgRequested = pyqtSignal()
    configChanged = pyqtSignal()

    COLS = ("", tr("Name"), tr("Role"), tr("Colour"), tr("Z scale"), tr("EPSG"), "")

    def __init__(self, iface, parent=None):
        super().__init__(tr("Xsec cross sections"), parent)
        self.setObjectName("XsecDock")
        self.iface = iface
        self.cfg = SectionConfig()
        self._loading = False

        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(4, 4, 4, 4)

        # ---------------------------------------------------------- path
        g = QgsCollapsibleGroupBox(tr("Section line"))
        gl = QGridLayout(g)
        self.r_drawn = QRadioButton(tr("Drawn"))
        self.r_layer = QRadioButton(tr("From layer"))
        bg = QButtonGroup(self)
        bg.addButton(self.r_drawn)
        bg.addButton(self.r_layer)
        self.b_draw = QPushButton(tr("Draw on map"))
        self.b_draw.setToolTip(tr("Left click: add vertices (snapping on). Right click or Enter: finish. "
                                  "Backspace: undo a vertex. Esc: cancel."))
        self.l_drawn = QLabel(tr("no line yet"))
        self.l_drawn.setStyleSheet("color: gray")
        gl.addWidget(self.r_drawn, 0, 0)
        gl.addWidget(self.b_draw, 0, 1)
        gl.addWidget(self.l_drawn, 0, 2)
        self.c_lines = QgsMapLayerComboBox()
        self.c_lines.setFilters(QgsMapLayerProxyModel.LineLayer)
        self.c_lines.setAllowEmptyLayer(True)
        self.c_name = QgsFieldComboBox()
        self.c_name.setAllowEmptyFieldName(True)
        self.c_name.setToolTip(tr("Field that names each section (default A, B, C...)."))
        self.k_sel = QCheckBox(tr("Selected only"))
        gl.addWidget(self.r_layer, 1, 0)
        gl.addWidget(self.c_lines, 1, 1, 1, 2)
        gl.addWidget(QLabel(tr("Name field")), 2, 0)
        gl.addWidget(self.c_name, 2, 1)
        gl.addWidget(self.k_sel, 2, 2)
        self.s_extend = _spin(0, 1e9, 1, 0.0)
        self.s_extend.setToolTip(tr("Extend both ends of each line (map units)."))
        gl.addWidget(QLabel(tr("Extend ends by")), 3, 0)
        gl.addWidget(self.s_extend, 3, 1)
        root.addWidget(g)

        # -------------------------------------------------------- inputs
        g = QgsCollapsibleGroupBox(tr("Inputs (top to bottom)"))
        vl = QVBoxLayout(g)
        self.l_crs = QLabel()
        self.l_crs.setWordWrap(True)
        self.l_crs.setTextFormat(Qt.RichText)
        self.l_crs.linkActivated.connect(self._crs_link)
        vl.addWidget(self.l_crs)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setMinimumSectionSize(24)
        for c in (0, 2, 3, 4, 5, 6):
            h.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.setMinimumHeight(170)
        self.table.cellDoubleClicked.connect(lambda r, c: self._edit_item(r) if c in (1,) else None)
        vl.addWidget(self.table)
        hb = QHBoxLayout()
        self.b_add_r = QPushButton(tr("+ Rasters"))
        self.b_add_p = QPushButton(tr("+ Point layers"))
        self.b_add_m = QPushButton(tr("+ Mesh files"))
        self.b_add_r.setToolTip(tr("Gridded horizons (GeoTIFF or any GDAL raster), or a DEM drawn as a line."))
        self.b_add_p.setToolTip(tr("Point clouds: Point Z layers, or 2D points with an elevation field "
                                   "(sonar shots, salt-diapir shells, top of caprock)."))
        self.b_add_m.setToolTip(tr("STL, GOCAD TSurf (.ts) or OBJ meshes, cut by the section plane."))
        for b in (self.b_add_r, self.b_add_p, self.b_add_m):
            hb.addWidget(b)
        vl.addLayout(hb)
        hb = QHBoxLayout()
        self.b_rm = QToolButton()
        self.b_rm.setText(tr("Remove"))
        self.b_rm.setToolTip(tr("Remove the selected inputs (Shift/Ctrl+click names to select several)."))
        self.b_top = QToolButton()
        self.b_top.setText("\u2912")
        self.b_top.setToolTip(tr("Move the selected inputs to the top"))
        self.b_up = QToolButton()
        self.b_up.setArrowType(Qt.UpArrow)
        self.b_up.setToolTip(tr("Move the selected inputs up"))
        self.b_dn = QToolButton()
        self.b_dn.setArrowType(Qt.DownArrow)
        self.b_dn.setToolTip(tr("Move the selected inputs down"))
        self.b_bot = QToolButton()
        self.b_bot.setText("\u2913")
        self.b_bot.setToolTip(tr("Move the selected inputs to the bottom"))
        self.b_sort = QToolButton()
        self.b_sort.setText(tr("Sort rasters by elevation"))
        self.b_sort.setCheckable(True)
        self.b_sort.setToolTip(tr("Order the horizons by their mean elevation along each section "
                                  "instead of the table order."))
        from qgis.PyQt.QtWidgets import QMenu
        self.b_bulk = QToolButton()
        self.b_bulk.setText(tr("Selected \u25be"))
        self.b_bulk.setPopupMode(QToolButton.InstantPopup)
        self.b_bulk.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0px; }")
        self.b_bulk.setToolTip(tr("Change several inputs at once: select them (Shift/Ctrl+click names, or "
                                  "'Select all meshes'), then set their CRS, z scale, colour... "
                                  "Also on right-click in the table."))
        self.bulk_menu = QMenu(self.b_bulk)
        self.bulk_menu.aboutToShow.connect(self._fill_bulk_menu)
        self.b_bulk.setMenu(self.bulk_menu)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(
            lambda pos: self.bulk_menu.exec_(self.table.viewport().mapToGlobal(pos)))
        for b in (self.b_rm, self.b_top, self.b_up, self.b_dn, self.b_bot, self.b_bulk, self.b_sort):
            hb.addWidget(b)
        hb.addStretch(1)
        vl.addLayout(hb)
        root.addWidget(g)

        # ------------------------------------------------------ sampling
        g = QgsCollapsibleGroupBox(tr("Sampling"))
        f = QFormLayout(g)
        self.s_step = _spin(0, 1e9, 2, 0, special=tr("auto"))
        self.s_step.setToolTip(tr("Station spacing in map units. Auto: the finest raster cell."))
        f.addRow(tr("Station step"), self.s_step)
        self.s_swath = _spin(0, 1e9, 1, 0, special=tr("none"))
        self.s_swath.setToolTip(tr("Total width of a band averaged across the path (map units)."))
        f.addRow(tr("Swath width"), self.s_swath)
        row = QHBoxLayout()
        self.s_swath_n = QSpinBox()
        self.s_swath_n.setRange(2, 101)
        self.s_swath_n.setValue(9)
        self.c_stat = QComboBox()
        self.c_stat.addItems(["mean", "median"])
        row.addWidget(self.s_swath_n)
        row.addWidget(QLabel(tr("paths,")))
        row.addWidget(self.c_stat)
        f.addRow(tr("Swath samples"), row)
        self.c_method = QComboBox()
        self.c_method.addItems(["bilinear", "nearest"])
        f.addRow(tr("Raster sampling"), self.c_method)
        self.s_slab = _spin(0, 1e9, 2, 0, special=tr("auto"))
        self.s_slab.setToolTip(tr("Half-width of the slab of point-cloud points projected onto the section "
                                  "(map units). Auto: 1 % of the section length."))
        f.addRow(tr("Point slab half-width"), self.s_slab)
        self.k_zero = QCheckBox(tr("Raster value 0 is data (default: 0 = no surface)"))
        f.addRow("", self.k_zero)
        from qgis.PyQt.QtWidgets import QLineEdit
        self.e_nodata = QLineEdit()
        self.e_nodata.setToolTip(tr("Raster values treated as no data besides each file's own no-data value "
                                    "(fill values written with the wrong metadata). Comma separated."))
        f.addRow(tr("Also no data"), self.e_nodata)
        root.addWidget(g)

        # ------------------------------------------------------ clean-up
        g = QgsCollapsibleGroupBox(tr("Horizon clean-up"))
        f = QFormLayout(g)
        self.k_proj = QCheckBox(tr("Fill gaps by hanging off neighbouring horizons (dashed)"))
        self.k_order = QCheckBox(tr("Keep stratigraphic order (no crossings)"))
        f.addRow(self.k_proj)
        f.addRow(self.k_order)
        self.s_smooth = _spin(0, 1e9, 1, 0, special=tr("off"))
        self.s_smooth.setToolTip(tr("Savitzky-Golay smoothing window, map units."))
        f.addRow(tr("Smoothing window"), self.s_smooth)
        self.s_minth = _spin(0, 1e9, 2, 0)
        f.addRow(tr("Min unit thickness"), self.s_minth)
        g.setCollapsed(True)
        root.addWidget(g)

        # ------------------------------------------------------- display
        g = QgsCollapsibleGroupBox(tr("Display"))
        f = QFormLayout(g)
        self.c_zunits = QComboBox()
        self.c_zunits.addItems(["ft", "m"])
        self.c_zunits.setToolTip(tr("Elevation unit of the data; distances are converted to it so the VE is true."))
        f.addRow(tr("Elevation units"), self.c_zunits)
        self.s_ve = _spin(0, 1000, 1, 0, special=tr("fit"))
        f.addRow(tr("Vertical exaggeration"), self.s_ve)
        row = QHBoxLayout()
        self.k_points = QCheckBox(tr("show"))
        self.s_psize = _spin(0.1, 50, 1, 3.0)
        row.addWidget(self.k_points)
        row.addWidget(QLabel(tr("size")))
        row.addWidget(self.s_psize)
        f.addRow(tr("Cloud points"), row)
        self.c_wells = QgsMapLayerComboBox()
        self.c_wells.setFilters(QgsMapLayerProxyModel.PointLayer)
        self.c_wells.setAllowEmptyLayer(True)
        f.addRow(tr("Wells"), self.c_wells)
        self.c_wname = QgsFieldComboBox()
        self.c_wname.setAllowEmptyFieldName(True)
        f.addRow(tr("Well name"), self.c_wname)
        row = QHBoxLayout()
        self.c_wtop = QgsFieldComboBox()
        self.c_wtop.setAllowEmptyFieldName(True)
        self.c_wtop.setFilters(QgsFieldProxyModel.Numeric)
        self.c_wbase = QgsFieldComboBox()
        self.c_wbase.setAllowEmptyFieldName(True)
        self.c_wbase.setFilters(QgsFieldProxyModel.Numeric)
        row.addWidget(self.c_wtop)
        row.addWidget(self.c_wbase)
        f.addRow(tr("Well top / base elev."), row)
        self.s_woff = _spin(0, 1e9, 1, 0, special=tr("5 % of length"))
        f.addRow(tr("Wells within"), self.s_woff)
        g.setCollapsed(True)
        root.addWidget(g)

        # ------------------------------------------------------- actions
        hb = QHBoxLayout()
        self.b_update = QPushButton(tr("Update section"))
        self.b_update.setDefault(True)
        self.b_update.setStyleSheet("font-weight: bold")
        self.k_auto = QCheckBox(tr("auto"))
        self.k_auto.setToolTip(tr("Update the section whenever an input or option changes."))
        hb.addWidget(self.b_update, 1)
        hb.addWidget(self.k_auto)
        root.addLayout(hb)
        hb = QHBoxLayout()
        self.b_fig = QPushButton(tr("Export figure..."))
        self.b_gpkg = QPushButton(tr("Export GeoPackage..."))
        hb.addWidget(self.b_fig)
        hb.addWidget(self.b_gpkg)
        root.addLayout(hb)
        hb = QHBoxLayout()
        self.b_save = QToolButton()
        self.b_save.setText(tr("Save settings..."))
        self.b_load = QToolButton()
        self.b_load.setText(tr("Load settings..."))
        self.b_reset = QToolButton()
        self.b_reset.setText(tr("Reset..."))
        self.b_reset.setToolTip(tr("Clear the inputs, or reset every setting to its default."))
        hb.addWidget(self.b_save)
        hb.addWidget(self.b_load)
        hb.addWidget(self.b_reset)
        hb.addStretch(1)
        root.addLayout(hb)
        root.addStretch(1)

        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setWidget(body)
        self.setWidget(sa)

        # ------------------------------------------------------ wiring
        self.b_draw.clicked.connect(self.drawRequested)
        self.b_update.clicked.connect(self.updateRequested)
        self.b_fig.clicked.connect(self.exportFigureRequested)
        self.b_gpkg.clicked.connect(self.exportGpkgRequested)
        self.b_add_r.clicked.connect(self.add_rasters)
        self.b_add_p.clicked.connect(self.add_points)
        self.b_add_m.clicked.connect(self.add_meshes)
        self.b_rm.clicked.connect(self.remove_item)
        self.b_up.clicked.connect(lambda: self.move_item(-1))
        self.b_dn.clicked.connect(lambda: self.move_item(1))
        self.b_top.clicked.connect(lambda: self.move_to_end(top=True))
        self.b_bot.clicked.connect(lambda: self.move_to_end(top=False))
        self.b_reset.clicked.connect(self.reset)
        QgsProject.instance().crsChanged.connect(self.update_crs_label)
        self.b_save.clicked.connect(self.save_settings)
        self.b_load.clicked.connect(self.load_settings)
        self.c_lines.layerChanged.connect(self.c_name.setLayer)
        self.c_lines.layerChanged.connect(
            lambda ly: self.r_layer.setChecked(True) if (ly is not None and not self._loading) else None)
        self.c_wells.layerChanged.connect(self.c_wname.setLayer)
        self.c_wells.layerChanged.connect(self.c_wtop.setLayer)
        self.c_wells.layerChanged.connect(self.c_wbase.setLayer)
        for w in (self.r_drawn, self.r_layer, self.k_sel, self.k_zero, self.k_proj, self.k_order,
                  self.k_points, self.b_sort):
            w.toggled.connect(self._changed)
        for w in (self.s_extend, self.s_step, self.s_swath, self.s_slab, self.s_smooth, self.s_minth,
                  self.s_ve, self.s_psize, self.s_woff):
            w.editingFinished.connect(self._changed)
        self.s_swath_n.editingFinished.connect(self._changed)
        self.e_nodata.editingFinished.connect(self._changed)
        for w in (self.c_stat, self.c_method, self.c_zunits):
            w.currentIndexChanged.connect(self._changed)
        for w in (self.c_lines, self.c_wells):
            w.layerChanged.connect(self._changed)
        for w in (self.c_name, self.c_wname, self.c_wtop, self.c_wbase):
            w.fieldChanged.connect(self._changed)
        self.set_config(self.cfg)

    # ------------------------------------------------------------ config
    def _changed(self, *a):
        if self._loading:
            return
        self.collect()
        self.update_crs_label()
        self.configChanged.emit()

    def update_crs_label(self, *a):
        """Show the CRS sections are built in, and where it comes from."""
        try:
            from . import runner
            prj = QgsProject.instance()
            crs = runner.working_crs(self.cfg, prj)
        except Exception:  # noqa: BLE001
            return
        pc = QgsProject.instance().crs()
        if not crs.isValid():
            txt = tr("<b>Section CRS:</b> none yet. Set a projected project CRS "
                     "(<a href='prj'>Project properties</a>).")
        else:
            from qgis.core import QgsUnitTypes
            unit = QgsUnitTypes.toAbbreviatedString(crs.mapUnits())
            src = (tr("the project CRS") if crs == pc else
                   tr("project CRS is geographic, so taken from the inputs"))
            txt = (tr("<b>Section CRS:</b> {} {} ({}), {}. Other layers are reprojected; "
                      "mesh files need their CRS set. <a href='prj'>Change</a>")
                   .format(crs.authid(), crs.description(), unit, src))
        missing = [it.name for it in self.cfg.items if it.kind == "mesh" and not it.crs]
        if missing and crs.isValid():
            txt += "<br><span style='color:#b00'>" + tr("No CRS set (taken as the section CRS): ") \
                   + ", ".join(missing) + "</span>"
        self.l_crs.setText(txt)

    def _crs_link(self, _):
        try:
            self.iface.showProjectPropertiesDialog("tabCRS")
        except Exception:  # noqa: BLE001
            self.iface.showProjectPropertiesDialog()

    def reset(self):
        from qgis.PyQt.QtWidgets import QMessageBox
        box = QMessageBox(QMessageBox.Question, tr("Reset Xsec"),
                          tr("Clear the input list, or reset every setting (section line, inputs, "
                             "sampling and display options) to its default?"), parent=self)
        b_inputs = box.addButton(tr("Clear inputs"), QMessageBox.AcceptRole)
        b_all = box.addButton(tr("Reset all settings"), QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.exec_()
        if box.clickedButton() is b_inputs:
            self.cfg.items = []
            self.refresh_table()
        elif box.clickedButton() is b_all:
            self.set_config(SectionConfig())
        else:
            return
        self._changed()

    def set_config(self, cfg: SectionConfig):
        self._loading = True
        try:
            self.cfg = cfg
            prj = QgsProject.instance()
            (self.r_layer if cfg.line_source == "layer" else self.r_drawn).setChecked(True)
            self.c_lines.setLayer(prj.mapLayer(cfg.line_layer_id) if cfg.line_layer_id else None)
            self.c_name.setLayer(self.c_lines.currentLayer())
            self.c_name.setField(cfg.name_field)
            self.k_sel.setChecked(cfg.selected_only)
            self.s_extend.setValue(cfg.extend)
            self.s_step.setValue(cfg.step)
            self.s_swath.setValue(cfg.swath)
            self.s_swath_n.setValue(cfg.swath_n)
            self.c_stat.setCurrentText(cfg.stat)
            self.c_method.setCurrentText(cfg.method)
            self.s_slab.setValue(cfg.slab)
            self.k_zero.setChecked(cfg.keep_zero)
            self.e_nodata.setText(cfg.nodata)
            self.b_sort.setChecked(cfg.order == "z")
            self.k_proj.setChecked(cfg.project_gaps)
            self.k_order.setChecked(cfg.enforce_order)
            self.s_smooth.setValue(cfg.smooth)
            self.s_minth.setValue(cfg.min_thickness)
            self.c_zunits.setCurrentText(cfg.zunits)
            self.s_ve.setValue(cfg.ve)
            self.k_points.setChecked(cfg.show_points)
            self.s_psize.setValue(cfg.point_size)
            self.c_wells.setLayer(prj.mapLayer(cfg.wells_layer_id) if cfg.wells_layer_id else None)
            for c in (self.c_wname, self.c_wtop, self.c_wbase):
                c.setLayer(self.c_wells.currentLayer())
            self.c_wname.setField(cfg.wells_name_field)
            self.c_wtop.setField(cfg.wells_top_field)
            self.c_wbase.setField(cfg.wells_base_field)
            self.s_woff.setValue(cfg.wells_max_offset)
            self.set_drawn_label()
            self.refresh_table()
        finally:
            self._loading = False
        self.update_crs_label()

    def collect(self) -> SectionConfig:
        c = self.cfg
        c.line_source = "layer" if self.r_layer.isChecked() else "drawn"
        lyr = self.c_lines.currentLayer()
        c.line_layer_id = lyr.id() if lyr else ""
        c.name_field = self.c_name.currentField()
        c.selected_only = self.k_sel.isChecked()
        c.extend = self.s_extend.value()
        c.step = self.s_step.value()
        c.swath = self.s_swath.value()
        c.swath_n = self.s_swath_n.value()
        c.stat = self.c_stat.currentText()
        c.method = self.c_method.currentText()
        c.slab = self.s_slab.value()
        c.keep_zero = self.k_zero.isChecked()
        c.nodata = self.e_nodata.text()
        c.order = "z" if self.b_sort.isChecked() else "given"
        c.project_gaps = self.k_proj.isChecked()
        c.enforce_order = self.k_order.isChecked()
        c.smooth = self.s_smooth.value()
        c.min_thickness = self.s_minth.value()
        c.zunits = self.c_zunits.currentText()
        c.ve = self.s_ve.value()
        c.show_points = self.k_points.isChecked()
        c.point_size = self.s_psize.value()
        w = self.c_wells.currentLayer()
        c.wells_layer_id = w.id() if w else ""
        c.wells_name_field = self.c_wname.currentField()
        c.wells_top_field = self.c_wtop.currentField()
        c.wells_base_field = self.c_wbase.currentField()
        c.wells_max_offset = self.s_woff.value()
        return c

    def set_drawn(self, coords, crs):
        self.cfg.drawn = [[float(x), float(y)] for x, y in coords]
        self.cfg.drawn_crs = crs.authid() or crs.toWkt()
        self.r_drawn.setChecked(True)
        self.cfg.line_source = "drawn"
        self.set_drawn_label()

    def set_drawn_label(self):
        c = self.cfg.drawn
        if len(c) >= 2:
            import numpy as np
            a = np.asarray(c)
            L = float(np.hypot(*np.diff(a, axis=0).T).sum())
            self.l_drawn.setText(f"{L:,.0f} long, {len(c)} vertices")
        else:
            self.l_drawn.setText(tr("no line yet"))

    # ------------------------------------------------------------- table
    def refresh_table(self):
        t = self.table
        t.setRowCount(0)
        for r, it in enumerate(self.cfg.items):
            t.insertRow(r)
            chk = QCheckBox()
            chk.setChecked(it.enabled)
            chk.setStyleSheet("margin-left: 6px")
            chk.toggled.connect(lambda v, it=it: (setattr(it, "enabled", v), self._changed()))
            t.setCellWidget(r, 0, chk)
            from qgis.PyQt.QtWidgets import QTableWidgetItem
            ni = QTableWidgetItem(it.name)
            tip = {"raster": tr("raster"), "points": tr("point cloud"), "mesh": tr("mesh")}[it.kind]
            src = it.path if it.kind == "mesh" else (
                QgsProject.instance().mapLayer(it.layer_id).name()
                if QgsProject.instance().mapLayer(it.layer_id) else tr("(layer missing)"))
            ni.setToolTip(f"{tip}: {src}\n"
                          + (tr("Group: ") + it.group + "\n" if it.group else "")
                          + tr("Double-click for settings"))
            if it.group:
                bg = QColor(it.color)
                bg.setAlpha(45)
                ni.setBackground(bg)
                f = ni.font()
                f.setItalic(True)
                ni.setFont(f)
            t.setItem(r, 1, ni)
            cb = QComboBox()
            roles = {"raster": RASTER_ROLES, "points": POINT_ROLES, "mesh": MESH_ROLES}[it.kind]
            for j, role in enumerate(roles):
                cb.addItem(_role_label(it.kind, role), role)
                cb.setItemData(j, _role_tip(it.kind, role), Qt.ToolTipRole)
            cb.setToolTip(_role_tip(it.kind, it.role) if it.role in roles else "")
            cb.setCurrentIndex(max(roles.index(it.role), 0) if it.role in roles else 0)
            cb.currentIndexChanged.connect(lambda i, it=it, cb=cb: (setattr(it, "role", cb.currentData()),
                                                                    self._changed()))
            t.setCellWidget(r, 2, cb)
            col = QgsColorButton()
            col.setColor(QColor(it.color))
            col.setShowMenu(False) if hasattr(col, "setShowMenu") else None
            col.setFixedWidth(40)
            col.colorChanged.connect(lambda c, it=it: self._colour_changed(it, c))
            t.setCellWidget(r, 3, col)
            zs = _spin(-1e6, 1e6, 4, it.z_scale)
            zs.setButtonSymbols(QDoubleSpinBox.NoButtons)
            zs.setFixedWidth(58)
            zs.setToolTip(tr("Multiply values, e.g. 3.28084 for a metre DEM on a feet section, -1 for depths."))
            zs.editingFinished.connect(lambda it=it, zs=zs: (setattr(it, "z_scale", zs.value()), self._changed()))
            t.setCellWidget(r, 4, zs)
            t.setCellWidget(r, 5, self._crs_cell(it))
            b = QToolButton()
            b.setText("...")
            b.setToolTip(tr("Settings: z field, slab, close base, relief exaggeration, mesh CRS..."))
            b.clicked.connect(lambda _=False, r=r: self._edit_item(r))
            t.setCellWidget(r, 6, b)
        self.update_crs_label()

    def _crs_cell(self, it):
        if it.kind != "mesh":
            lyr = QgsProject.instance().mapLayer(it.layer_id)
            a = (lyr.crs().authid() or "?") if lyr is not None else ""
            w = QLabel(a[5:] if a.startswith("EPSG:") else a)
            w.setStyleSheet("color: gray; margin: 0 4px")
            w.setToolTip(a + "\n" + tr("Layer CRS; reprojected to the section CRS automatically."))
            return w
        b = QToolButton()
        c = QgsCoordinateReferenceSystem(it.crs) if it.crs else QgsCoordinateReferenceSystem()
        a = c.authid()
        b.setText((a[5:] if a.startswith("EPSG:") else a) or (tr("custom") if c.isValid() else tr("set")))
        if not c.isValid():
            b.setStyleSheet("color: #b00; font-weight: bold")
        b.setToolTip((a + "\n" if a else "") + tr("CRS of the mesh file's coordinates (EPSG code). Click to "
                                                   "choose; with several meshes selected, sets them all."))
        b.clicked.connect(lambda _=False, it=it: self._pick_mesh_crs(it))
        return b

    def _pick_mesh_crs(self, it):
        """CRS button of a mesh row: applies to every selected mesh when this
        row is part of the selection."""
        sel = self._targets("mesh")
        targets = sel if (it in sel and len(sel) > 1) else [it]
        self.set_mesh_crs(targets)

    def _choose_crs(self, title, initial=""):
        from qgis.gui import QgsProjectionSelectionDialog
        d = QgsProjectionSelectionDialog(self)
        d.setWindowTitle(title)
        d.setCrs(QgsCoordinateReferenceSystem(initial) if initial else QgsProject.instance().crs())
        return d.crs() if d.exec_() else None

    def set_mesh_crs(self, items, crs=None):
        """Set the CRS of mesh `items` (ask when `crs` is None)."""
        items = [it for it in items if it.kind == "mesh"]
        if not items:
            return
        if crs is None:
            title = tr("CRS of ") + (items[0].name if len(items) == 1 else tr("{} meshes").format(len(items)))
            crs = self._choose_crs(title, items[0].crs)
            if crs is None:
                return
        if isinstance(crs, str):
            crs = QgsCoordinateReferenceSystem(crs)
        val = crs.authid() or (crs.toWkt() if crs.isValid() else "")
        for it in items:
            it.crs = val
        self._refresh_keep_selection()
        self._changed()

    def guess_mesh_crs(self, items):
        from . import runner
        from qgis.PyQt.QtWidgets import QApplication
        from qgis.PyQt.QtWidgets import QProgressDialog
        found, unknown = [], []
        items = [it for it in items if it.kind == "mesh"]
        prog = None
        if len(items) > 5:
            prog = QProgressDialog(tr("Reading mesh extents..."), tr("Cancel"), 0, len(items), self)
            prog.setWindowTitle(tr("Mesh CRS"))
            prog.setWindowModality(Qt.WindowModal)
            prog.setMinimumDuration(500)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for i, it in enumerate(items):
                if prog is not None:
                    prog.setValue(i)
                    QApplication.processEvents()
                    if prog.wasCanceled():
                        unknown.extend(x for x in items[i:] if not x.crs)
                        break
                try:
                    c, _ = runner.guess_mesh_crs(it.path)
                except Exception as e:  # noqa: BLE001
                    c = None
                    self.iface.messageBar().pushWarning("Xsec", f"{it.name}: {e}")
                if c is not None:
                    it.crs = c.authid() or c.toWkt()
                    found.append(it)
                else:
                    unknown.append(it)
        finally:
            QApplication.restoreOverrideCursor()
            if prog is not None:
                prog.setValue(len(items))
        return found, unknown

    def _colour_changed(self, it, c):
        it.color = c.name()
        if it.group:
            from qgis.PyQt.QtCore import QTimer
            self.cfg.sync_group(it)
            # rebuild the table after this signal returns (the button is one of its cells)
            QTimer.singleShot(0, self._refresh_keep_selection)
        self._changed()

    def group_items(self, items, group):
        """Put `items` in `group` ('' = ungroup) and refresh."""
        self.cfg.set_group(items, group)
        self._refresh_keep_selection()
        self._changed()

    def select_group(self, group):
        self._reselect([i for i, it in enumerate(self.cfg.items) if it.group == group])

    # ----------------------------------------------------- bulk editing
    def _targets(self, kind=None):
        items = [self.cfg.items[r] for r in self.selected_rows()]
        return [it for it in items if kind is None or it.kind == kind]

    def select_kind(self, kind):
        self._reselect([i for i, it in enumerate(self.cfg.items) if it.kind == kind])

    def _refresh_keep_selection(self):
        rows = self.selected_rows()
        self.refresh_table()
        self._reselect(rows)

    def bulk_set(self, items, **values):
        """Set attributes on several inputs, e.g. bulk_set(items, z_scale=3.28084)."""
        for it in items:
            for k, v in values.items():
                setattr(it, k, v)
        if "color" in values or "fill_alpha" in values:
            for it in items:
                self.cfg.sync_group(it)
        self._refresh_keep_selection()
        self._changed()

    def _fill_bulk_menu(self):
        from qgis.PyQt.QtWidgets import QColorDialog, QInputDialog
        m = self.bulk_menu
        m.clear()
        sel = self._targets()
        meshes = [it for it in sel if it.kind == "mesh"]
        n_all_mesh = sum(it.kind == "mesh" for it in self.cfg.items)
        for kind, label in (("mesh", tr("Select all meshes")), ("points", tr("Select all point clouds")),
                            ("raster", tr("Select all rasters"))):
            a = m.addAction(label)
            a.setEnabled(any(it.kind == kind for it in self.cfg.items))
            a.triggered.connect(lambda _=False, k=kind: self.select_kind(k))
        names = self.cfg.group_names()
        if names:
            gm = m.addMenu(tr("Select group"))
            for g in names:
                a = gm.addAction(g)
                a.triggered.connect(lambda _=False, g=g: self.select_group(g))
        m.addSeparator()
        n = len(sel)
        head = m.addAction(tr("{} selected").format(n) if n else tr("Nothing selected"))
        head.setEnabled(False)
        a = m.addAction(tr("Set CRS of {} mesh(es)...").format(len(meshes)))
        a.setEnabled(bool(meshes))
        a.triggered.connect(lambda: self.set_mesh_crs(meshes))
        a = m.addAction(tr("Guess CRS of {} mesh(es) from the project layers").format(len(meshes)))
        a.setEnabled(bool(meshes))
        a.triggered.connect(lambda: self._guess_and_report(meshes))
        a = m.addAction(tr("Set CRS of all {} meshes...").format(n_all_mesh))
        a.setEnabled(n_all_mesh > 0)
        a.triggered.connect(lambda: self.set_mesh_crs([it for it in self.cfg.items if it.kind == "mesh"]))
        m.addSeparator()

        def ask_number(title, label, attr, lo, hi, dec):
            v, ok = QInputDialog.getDouble(self, title, label, getattr(sel[0], attr), lo, hi, dec)
            if ok:
                self.bulk_set(sel, **{attr: v})

        for text, fn in (
                (tr("Z scale..."), lambda: ask_number(tr("Z scale"), tr("Multiply elevations by"),
                                                      "z_scale", -1e6, 1e6, 6)),
                (tr("Z offset..."), lambda: ask_number(tr("Z offset"), tr("Add to elevations"),
                                                       "z_offset", -1e9, 1e9, 3)),
                (tr("Fill opacity..."), lambda: ask_number(tr("Fill opacity"), tr("Opacity (0-1)"),
                                                           "fill_alpha", 0, 1, 2))):
            a = m.addAction(text)
            a.setEnabled(n > 0)
            a.triggered.connect(fn)

        def pick_colour():
            c = QColorDialog.getColor(QColor(sel[0].color), self, tr("Colour of the selected inputs"))
            if c.isValid():
                for it in sel:
                    it.color = c.name()
                    self.cfg.sync_group(it)
                self._refresh_keep_selection()
                self._changed()

        def ask_group():
            names = self.cfg.group_names()
            default = sel[0].group or (names[0] if names else tr("Caverns"))
            items = [default] + [g for g in names if g != default]
            g, ok = QInputDialog.getItem(self, tr("Group"),
                                         tr("Group name (one legend entry, shared colour):"),
                                         items, 0, True)
            if ok and g.strip():
                self.group_items(sel, g)

        a = m.addAction(tr("Group as..."))
        a.setEnabled(n > 0)
        a.setToolTip(tr("One legend entry and colour for the selected inputs."))
        a.triggered.connect(ask_group)
        a = m.addAction(tr("Ungroup"))
        a.setEnabled(any(it.group for it in sel))
        a.triggered.connect(lambda: self.group_items(sel, ""))

        a = m.addAction(tr("One colour..."))
        a.setEnabled(n > 0)
        a.triggered.connect(pick_colour)
        cutters = [it for it in sel if it.kind in ("mesh", "points")]
        for text, v in ((tr("Cut horizons"), True), (tr("Don't cut horizons"), False)):
            a = m.addAction(text)
            a.setEnabled(bool(cutters))
            a.triggered.connect(lambda _=False, v=v: self.bulk_set(cutters, cuts=v))
        for text, v in ((tr("Turn on"), True), (tr("Turn off"), False)):
            a = m.addAction(text)
            a.setEnabled(n > 0)
            a.triggered.connect(lambda _=False, v=v: self.bulk_set(sel, enabled=v))
        m.addSeparator()
        a = m.addAction(tr("Remove {}").format(n))
        a.setEnabled(n > 0)
        a.triggered.connect(self.remove_item)

    def _guess_and_report(self, items):
        found, unknown = self.guess_mesh_crs(items)
        self._refresh_keep_selection()
        self._changed()
        if found:
            crs = sorted({it.crs for it in found})
            self.iface.messageBar().pushInfo("Xsec", tr("CRS set for {} mesh(es): {}").format(
                len(found), ", ".join(crs)))
        if unknown:
            self.iface.messageBar().pushWarning("Xsec", tr("No project layer covers {} mesh(es): {}").format(
                len(unknown), ", ".join(it.name for it in unknown[:8]) + (" ..." if len(unknown) > 8 else "")))

    def _edit_item(self, r):
        it = self.cfg.items[r]
        d = ItemDialog(it, self, self.cfg.items)
        if d.exec_():
            d.apply()
            self.cfg.sync_group(it)
            self.refresh_table()
            self._changed()

    def _add(self, item):
        item.name = self.cfg.unique_name(item.name)
        item.color = self.cfg.next_color()
        self.cfg.items.append(item)

    def _project_layers(self, pred):
        """Layers in Layers-panel order."""
        root = QgsProject.instance().layerTreeRoot()
        order = [ly for ly in root.layerOrder()] if root is not None else []
        rest = [ly for ly in QgsProject.instance().mapLayers().values() if ly not in order]
        return [ly for ly in order + rest if ly is not None and pred(ly)]

    def _panel_selection(self):
        try:
            return [ly.id() for ly in self.iface.layerTreeView().selectedLayers()]
        except Exception:  # noqa: BLE001
            return []

    def _in_use(self):
        return [it.layer_id for it in self.cfg.items if it.layer_id]

    def add_rasters(self):
        lyrs = self._project_layers(lambda ly: ly.type() == QgsMapLayer.RasterLayer)
        d = LayerPickDialog(lyrs, tr("Add raster horizons"), self, self._panel_selection(), self._in_use())
        if not d.exec_():
            return
        for lid in d.chosen():
            lyr = QgsProject.instance().mapLayer(lid)
            role, _ = guess_role("raster", lyr.name())
            self._add(InputItem(kind="raster", name=lyr.name(), layer_id=lid, role=role))
        self.refresh_table()
        self._changed()

    def add_points(self):
        lyrs = self._project_layers(lambda ly: ly.type() == QgsMapLayer.VectorLayer and
                                    QgsWkbTypes.geometryType(ly.wkbType()) == QgsWkbTypes.PointGeometry)
        d = LayerPickDialog(lyrs, tr("Add point clouds"), self, self._panel_selection(), self._in_use())
        if not d.exec_():
            return
        for lid in d.chosen():
            lyr = QgsProject.instance().mapLayer(lid)
            role, close = guess_role("points", lyr.name())
            zf = "" if qio.has_z(lyr) else qio.guess_z_field(lyr)
            self._add(InputItem(kind="points", name=lyr.name(), layer_id=lid, role=role,
                                close_base=close, cuts=close, z_field=zf))
            if not qio.has_z(lyr) and not zf:
                self.iface.messageBar().pushWarning(
                    "Xsec", tr("{} has no Z: choose an elevation field in its settings (...).").format(lyr.name()))
        self.refresh_table()
        self._changed()

    def add_meshes(self):
        files, _ = QFileDialog.getOpenFileNames(self, tr("Add mesh files"), self._last_dir(), MESH_FILTER)
        if not files:
            return
        new = []
        for f in files:
            it = InputItem(kind="mesh", name=os.path.splitext(os.path.basename(f))[0], path=f,
                           role="cut", fill_alpha=0.25)
            self._add(it)
            new.append(it)
        self._remember_dir(files[0])
        found, unknown = self.guess_mesh_crs(new)
        self.refresh_table()
        first = len(self.cfg.items) - len(new)
        self._reselect(list(range(first, len(self.cfg.items))))
        if found:
            crs = sorted({it.crs for it in found})
            self.iface.messageBar().pushInfo(
                "Xsec", tr("CRS of {} mesh(es) taken from the project layers that cover them: {}. "
                           "Check the EPSG column.").format(len(found), ", ".join(crs)))
        if unknown:
            from qgis.PyQt.QtWidgets import QMessageBox
            names = ", ".join(it.name for it in unknown[:6]) + (" ..." if len(unknown) > 6 else "")
            if QMessageBox.question(
                    self, tr("Mesh CRS"),
                    tr("No project layer covers {} of the meshes ({}). Mesh files store no CRS.\n\n"
                       "Choose one CRS for all of them now?").format(len(unknown), names)) == QMessageBox.Yes:
                crs = self._choose_crs(tr("CRS of {} meshes").format(len(unknown)))
                if crs is not None:
                    for it in unknown:
                        it.crs = crs.authid() or crs.toWkt()
                    self.refresh_table()
        self._changed()

    def selected_rows(self):
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        if not rows and 0 <= self.table.currentRow() < len(self.cfg.items):
            rows = [self.table.currentRow()]
        return [r for r in rows if 0 <= r < len(self.cfg.items)]

    def _reselect(self, rows):
        from qgis.PyQt.QtCore import QItemSelectionModel
        sm = self.table.selectionModel()
        sm.clearSelection()
        for r in rows:
            sm.select(self.table.model().index(r, 1),
                      QItemSelectionModel.Select | QItemSelectionModel.Rows)
        if rows:
            self.table.setCurrentCell(rows[0], 1, QItemSelectionModel.NoUpdate)

    def remove_item(self):
        rows = self.selected_rows()
        if rows:
            for r in reversed(rows):
                del self.cfg.items[r]
            self.refresh_table()
            self._changed()

    def move_item(self, step):
        """Move the selected rows one place up (-1) or down (+1), as a block."""
        items, rows = self.cfg.items, self.selected_rows()
        if not rows:
            return
        sel = set(rows)
        order = rows if step < 0 else rows[::-1]
        for r in order:
            j = r + step
            if 0 <= j < len(items) and j not in sel:
                items[r], items[j] = items[j], items[r]
                sel.discard(r)
                sel.add(j)
        self.refresh_table()
        self._reselect(sorted(sel))
        self._changed()

    def move_to_end(self, top=True):
        items, rows = self.cfg.items, self.selected_rows()
        if not rows:
            return
        moved = [items[r] for r in rows]
        rest = [it for i, it in enumerate(items) if i not in set(rows)]
        self.cfg.items = moved + rest if top else rest + moved
        self.refresh_table()
        n = len(moved)
        self._reselect(list(range(n)) if top else list(range(len(self.cfg.items) - n, len(self.cfg.items))))
        self._changed()

    # --------------------------------------------------------- settings
    def _last_dir(self):
        from qgis.core import QgsSettings
        return QgsSettings().value("xsec/last_dir", os.path.expanduser("~"))

    def _remember_dir(self, f):
        from qgis.core import QgsSettings
        QgsSettings().setValue("xsec/last_dir", os.path.dirname(f))

    def save_settings(self):
        f, _ = QFileDialog.getSaveFileName(self, tr("Save section settings"), self._last_dir(),
                                           "Xsec settings (*.json)")
        if f:
            if not f.lower().endswith(".json"):
                f += ".json"
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(self.collect().to_json())
            self._remember_dir(f)

    def load_settings(self):
        f, _ = QFileDialog.getOpenFileName(self, tr("Load section settings"), self._last_dir(),
                                           "Xsec settings (*.json)")
        if f:
            with open(f, encoding="utf-8") as fh:
                self.set_config(SectionConfig.from_json(fh.read()))
            self._remember_dir(f)
            self._changed()
