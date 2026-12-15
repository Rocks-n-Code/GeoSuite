"""The Well Tops control dock: data (tops GeoPackage, well layer, log folders,
reference tops), elevation (KB) source, the tops list and the section wells.
Widgets only; plugin.Controller does the work."""
from __future__ import annotations

from qgis.core import QgsFieldProxyModel, QgsMapLayerProxyModel
from qgis.gui import QgsDockWidget, QgsFieldComboBox, QgsMapLayerComboBox
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QIcon, QPixmap
from qgis.PyQt.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox, QFormLayout,
                                 QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                                 QListWidgetItem,
                                 QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QToolButton,
                                 QVBoxLayout, QWidget)


def tr(s):
    from qgis.PyQt.QtCore import QCoreApplication
    return QCoreApplication.translate("WellTopsDock", s)


def swatch(color: str, size: int = 14) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(QColor(color))
    return QIcon(pm)


def _btn(text, tip="", tool=False):
    b = QToolButton() if tool else QPushButton(text)
    if tool:
        b.setText(text)
    b.setToolTip(tip)
    return b


class WellTopsDock(QgsDockWidget):
    def __init__(self, parent=None):
        super().__init__(tr("Well Tops"), parent)
        self.setObjectName("WellTopsDock")
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(4, 4, 4, 4)

        # ------------------------------------------------------------ data
        g = QGroupBox(tr("Data"))
        f = QFormLayout(g)
        row = QHBoxLayout()
        self.gpkg = QLineEdit()
        self.gpkg.setReadOnly(True)
        self.gpkg.setPlaceholderText(tr("no tops file: New… or Open…"))
        self.b_new = _btn(tr("New…"), tr("Create a tops GeoPackage (in the project CRS)"))
        self.b_open = _btn(tr("Open…"), tr("Open a tops GeoPackage"))
        row.addWidget(self.gpkg, 1)
        row.addWidget(self.b_new)
        row.addWidget(self.b_open)
        f.addRow(tr("Tops file"), row)
        self.well_layer = QgsMapLayerComboBox()
        self.well_layer.setFilters(QgsMapLayerProxyModel.PointLayer)
        self.well_layer.setAllowEmptyLayer(True)
        f.addRow(tr("Well spots"), self.well_layer)
        self.api_field = QgsFieldComboBox()
        self.name_field = QgsFieldComboBox()
        self.name_field.setAllowEmptyFieldName(True)
        f.addRow(tr("API field"), self.api_field)
        f.addRow(tr("Name field"), self.name_field)
        self.folders = QListWidget()
        self.folders.setMaximumHeight(64)
        self.folders.setToolTip(tr("Folders with depth-registered logs: LogVision output (summary.jsonl / "
                                   "*.json.gz) or images with .LIC / .DRA calibrations next to them. Every subfolder is scanned too, so a parent folder with county "
                                   "subfolders can be added once. LAS files (*.las) are found too."))
        frow = QHBoxLayout()
        self.b_add_folder = _btn("+", tr("Add a log folder"), True)
        self.b_del_folder = _btn("−", tr("Remove the selected folder"), True)
        self.b_index = _btn(tr("Rebuild index"), tr("Scan the folders and all their subfolders for calibrated logs"))
        frow.addWidget(self.b_add_folder)
        frow.addWidget(self.b_del_folder)
        frow.addStretch(1)
        frow.addWidget(self.b_index)
        fl = QVBoxLayout()
        fl.addWidget(self.folders)
        fl.addLayout(frow)
        self.index_label = QLabel(tr("no index"))
        self.index_label.setStyleSheet("color: #555")
        fl.addWidget(self.index_label)
        f.addRow(tr("Log folders"), fl)
        self.b_with_logs = _btn(tr("Wells with logs: add / refresh"),
                                tr("Add a saved layer (GeoPackage) of the well spots that have registered logs, "
                                   "or refresh it. It is kept in the tops GeoPackage when one is open, otherwise "
                                   "in the QGIS profile, and is refreshed after every index rebuild."))
        f.addRow("", self.b_with_logs)
        self.reftops = QListWidget()
        self.reftops.setMaximumHeight(70)
        self.reftops.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.reftops.setToolTip(tr("Tops from other sources, shown as reference ticks: text (KGS ks_tops.txt, "
                                   "CSV exports), GeoPackage layers, shapefiles, Excel. Add with +: you choose "
                                   "the API, name and depth columns. Double-click one to change its columns. "
                                   "All listed are used together."))
        rrow = QHBoxLayout()
        self.b_add_ref = _btn("+", tr("Add reference tops files"), True)
        self.b_del_ref = _btn("−", tr("Remove the selected files"), True)
        rrow.addWidget(self.b_add_ref)
        rrow.addWidget(self.b_del_ref)
        rrow.addStretch(1)
        rl = QVBoxLayout()
        rl.addWidget(self.reftops)
        rl.addLayout(rrow)
        f.addRow(tr("Reference tops"), rl)
        self.ref_label = QLabel("")
        self.ref_label.setStyleSheet("color: #555")
        f.addRow("", self.ref_label)
        self.interpreter = QLineEdit()
        self.interpreter.setPlaceholderText(tr("your initials (stored with picks)"))
        f.addRow(tr("Interpreter"), self.interpreter)
        lay.addWidget(g)

        # ----------------------------------------------------------- KB
        g = QGroupBox(tr("Elevation (KB)"))
        f = QFormLayout(g)
        self.kb_layer = QgsMapLayerComboBox()
        self.kb_layer.setFilters(QgsMapLayerProxyModel.VectorLayer)
        self.kb_layer.setAllowEmptyLayer(True)
        self.kb_layer.setToolTip(tr("A layer or table with an elevation per API (can be the well layer)"))
        f.addRow(tr("Layer"), self.kb_layer)
        self.kb_api = QgsFieldComboBox()
        self.kb_field = QgsFieldComboBox()
        self.kb_field.setFilters(QgsFieldProxyModel.Numeric)
        self.kb_ref = QgsFieldComboBox()
        self.kb_ref.setAllowEmptyFieldName(True)
        f.addRow(tr("API field"), self.kb_api)
        f.addRow(tr("Elevation (ft)"), self.kb_field)
        f.addRow(tr("Reference field"), self.kb_ref)
        self.kb_fallback = QComboBox()
        self.kb_fallback.addItem(tr("none"), "none")
        self.kb_fallback.addItem(tr("USGS 3DEP ground (online)"), "3dep")
        self.kb_fallback.addItem(tr("DEM layer"), "dem")
        self.kb_fallback.setToolTip(tr("Used for wells without a value in the layer above (or when no layer "
                                       "is set)"))
        f.addRow(tr("Otherwise"), self.kb_fallback)
        self.dem_layer = QgsMapLayerComboBox()
        self.dem_layer.setFilters(QgsMapLayerProxyModel.RasterLayer)
        self.dem_layer.setAllowEmptyLayer(True)
        self.dem_units = QComboBox()
        self.dem_units.addItems(["ft", "m"])
        drow = QHBoxLayout()
        drow.addWidget(self.dem_layer, 1)
        drow.addWidget(self.dem_units)
        f.addRow(tr("DEM"), drow)
        self.kb_offset = QDoubleSpinBox()
        self.kb_offset.setRange(-100, 500)
        self.kb_offset.setDecimals(1)
        self.kb_offset.setSuffix(" ft")
        self.kb_offset.setToolTip(tr("Added to ground elevations (3DEP or DEM) to estimate the KB"))
        f.addRow(tr("KB above ground"), self.kb_offset)
        self.b_kb = _btn(tr("Refresh KB of section wells"))
        f.addRow("", self.b_kb)
        lay.addWidget(g)

        # --------------------------------------------------------- tops
        g = QGroupBox(tr("Tops"))
        v = QVBoxLayout(g)
        self.tops = QTableWidget(0, 4)
        self.tops.setHorizontalHeaderLabels(["", tr("Top"), tr("Picks"), tr("Zone")])
        self.tops.horizontalHeaderItem(3).setToolTip(
            tr("Tops used to flag logs that are likely out of zone (section headers and the Wells with "
               "logs layer). None ticked: the active top."))
        self.tops.verticalHeader().setVisible(False)
        self.tops.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tops.setSelectionMode(QAbstractItemView.SingleSelection)
        hh = self.tops.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self._zone = set()
        self.tops.setMinimumHeight(130)
        self.tops.setToolTip(tr("The selected top is the one you pick (keys 1-9 and 0 in the section). "
                                "Double-click the colour to change it, the name to rename."))
        v.addWidget(self.tops)
        row = QHBoxLayout()
        self.b_top_add = _btn(tr("Add…"), tr("New top"))
        self.b_top_ref = _btn(tr("From reference…"), tr("Add tops named in the reference tops file"))
        self.b_top_del = _btn(tr("Delete"), tr("Delete the top and its picks"))
        self.b_top_up = _btn("▲", tr("Shallower"), True)
        self.b_top_down = _btn("▼", tr("Deeper"), True)
        for b in (self.b_top_add, self.b_top_ref, self.b_top_del):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.b_top_up)
        row.addWidget(self.b_top_down)
        v.addLayout(row)
        self.b_ref_picks = _btn(tr("Copy reference picks of this top to section wells"),
                                tr("Wells that have no pick yet get the reference depth (source = reference)"))
        v.addWidget(self.b_ref_picks)
        lay.addWidget(g)

        # ------------------------------------------------------ section
        g = QGroupBox(tr("Section"))
        v = QVBoxLayout(g)
        row = QHBoxLayout()
        self.b_pick_wells = _btn(tr("Pick wells on map"), tr("Click wells in order; right click or Esc to stop"))
        self.b_pick_wells.setCheckable(True)
        self.b_box = _btn(tr("Box → section"), tr("Drag a box on the map: its wells with logs are projected "
                                                  "onto the centre line of the box's long axis, in order "
                                                  "and spaced by their distance along it"))
        self.b_box.setCheckable(True)
        self.b_clear = _btn(tr("Clear"))
        self.b_reverse = _btn(tr("Reverse"))
        row.addWidget(self.b_pick_wells, 1)
        row.addWidget(self.b_box, 1)
        row.addWidget(self.b_reverse)
        row.addWidget(self.b_clear)
        v.addLayout(row)
        self.wells = QListWidget()
        self.wells.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.wells.setDragDropMode(QAbstractItemView.InternalMove)
        self.wells.setMinimumHeight(90)
        self.wells.setToolTip(tr("Drag to reorder; Del removes"))
        v.addWidget(self.wells)
        row = QHBoxLayout()
        self.b_well_del = _btn(tr("Remove"))
        row.addWidget(self.b_well_del)
        row.addStretch(1)
        v.addLayout(row)
        row = QHBoxLayout()
        self.saved = QComboBox()
        self.saved.setEditable(True)
        self.saved.setInsertPolicy(QComboBox.NoInsert)
        self.saved.lineEdit().setPlaceholderText(tr("section name"))
        self.b_save_sec = _btn(tr("Save"), tr("Save the well order in the tops file"))
        self.b_load_sec = _btn(tr("Load"))
        self.b_del_sec = _btn(tr("Delete"))
        row.addWidget(self.saved, 1)
        row.addWidget(self.b_save_sec)
        row.addWidget(self.b_load_sec)
        row.addWidget(self.b_del_sec)
        v.addLayout(row)
        lay.addWidget(g)
        lay.addStretch(1)

        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setWidget(inner)
        self.setWidget(sa)

        self.well_layer.layerChanged.connect(self._well_layer_changed)
        self.kb_layer.layerChanged.connect(self._kb_layer_changed)

    def set_well_layer(self, lyr):
        """setLayer() from code doesn't emit layerChanged: fill the fields too."""
        self.well_layer.setLayer(lyr)
        self._well_layer_changed(lyr)

    def set_kb_layer(self, lyr):
        self.kb_layer.setLayer(lyr)
        self._kb_layer_changed(lyr)

    def _well_layer_changed(self, lyr):
        self.api_field.setLayer(lyr)
        self.name_field.setLayer(lyr)
        if lyr is not None:
            names = [f.name() for f in lyr.fields()]
            for cand in ("API_NUMBER", "API", "UWI", "API10", "API_NUM_NODASH"):
                for n in names:
                    if n.upper() == cand:
                        self.api_field.setField(n)
                        break
                else:
                    continue
                break
            for cand in ("LEASE_WELL_NAME", "WELL_NAME", "WELLNAME", "NAME", "LEASE"):
                hit = [n for n in names if n.upper() == cand]
                if hit:
                    self.name_field.setField(hit[0])
                    break

    def _kb_layer_changed(self, lyr):
        for w in (self.kb_api, self.kb_field, self.kb_ref):
            w.setLayer(lyr)
        if lyr is None:
            return
        names = [f.name() for f in lyr.fields()]
        up = {n.upper(): n for n in names}
        for cand in ("API_NUMBER", "API", "UWI", "API10"):
            if cand in up:
                self.kb_api.setField(up[cand])
                break
        for cand in ("KB", "KB_ELEV", "ELEV_KB", "ELEVATION", "ELEV", "DATUM_ELEV"):
            if cand in up:
                self.kb_field.setField(up[cand])
                break
        for cand in ("ELEV_REF", "ELEVREF", "DATUM", "DEPTH_REF"):
            if cand in up:
                self.kb_ref.setField(up[cand])
                break

    # -------------------------------------------------------- tops table
    def set_tops(self, defs, counts: dict, active: str = ""):
        self.tops.blockSignals(True)
        self.tops.setRowCount(len(defs))
        sel = 0
        for i, d in enumerate(defs):
            c = QTableWidgetItem()
            c.setIcon(swatch(d.color))
            c.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            if i < 10:
                c.setText("1234567890"[i])                     # its key in the section window
            c.setToolTip(tr("Double-click to change the colour"))
            n = QTableWidgetItem(d.name)
            n.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            n.setToolTip(f"{d.name}  (key {'1234567890'[i]})" if i < 10 else d.name)
            k = QTableWidgetItem(str(counts.get(d.name, 0)))
            k.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            k.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.tops.setItem(i, 0, c)
            self.tops.setItem(i, 1, n)
            self.tops.setItem(i, 2, k)
            z = QTableWidgetItem()
            z.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            z.setCheckState(Qt.Checked if d.name in self._zone else Qt.Unchecked)
            self.tops.setItem(i, 3, z)
            if d.name == active:
                sel = i
        if defs:
            self.tops.selectRow(sel)
        self.tops.blockSignals(False)

    def zone_tops(self) -> list:
        """Tops ticked in the Zone column."""
        out = []
        for i in range(self.tops.rowCount()):
            z, n = self.tops.item(i, 3), self.tops.item(i, 1)
            if z is not None and n is not None and z.checkState() == Qt.Checked:
                out.append(n.text())
        return out

    def set_zone_tops(self, names):
        self._zone = set(names)
        self.tops.blockSignals(True)
        for i in range(self.tops.rowCount()):
            z, n = self.tops.item(i, 3), self.tops.item(i, 1)
            if z is not None and n is not None:
                z.setCheckState(Qt.Checked if n.text() in self._zone else Qt.Unchecked)
        self.tops.blockSignals(False)

    def active_top(self) -> str:
        r = self.tops.currentRow()
        it = self.tops.item(r, 1) if r >= 0 else None
        return it.text() if it else ""

    def select_top(self, name: str):
        for i in range(self.tops.rowCount()):
            if self.tops.item(i, 1).text() == name:
                self.tops.selectRow(i)
                return

    # ------------------------------------------------------- well list
    def set_wells(self, rows: list[tuple[str, str]]):
        """rows: [(api10, label)]"""
        self.wells.blockSignals(True)
        self.wells.clear()
        for a, label in rows:
            self.wells.addItem(label)
            self.wells.item(self.wells.count() - 1).setData(Qt.UserRole, a)
        self.wells.blockSignals(False)

    def well_order(self) -> list[str]:
        return [self.wells.item(i).data(Qt.UserRole) for i in range(self.wells.count())]

    def ref_list(self) -> list[str]:
        """The reference tops sources (file path, with ?layer=...&api=... when set)."""
        return [self.reftops.item(i).data(Qt.UserRole) for i in range(self.reftops.count())]

    def add_ref(self, src: str, row: int = -1):
        from .core.reftops import describe, make_source, parse_source
        path, opts = parse_source(src)
        src = make_source(path, opts)
        it = QListWidgetItem(describe(src))
        it.setData(Qt.UserRole, src)
        it.setToolTip(src)
        if row < 0:
            self.reftops.addItem(it)
        else:
            self.reftops.insertItem(row, it)

    def set_ref_list(self, sources):
        self.reftops.clear()
        for s in sources:
            self.add_ref(s)

    def folder_list(self) -> list[str]:
        return [self.folders.item(i).text() for i in range(self.folders.count())]
