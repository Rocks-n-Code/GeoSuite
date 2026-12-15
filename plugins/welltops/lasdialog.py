"""LAS display settings: the tracks and curves drawn for LAS files, and the
user's curve aliases (mnemonic -> family)."""
from __future__ import annotations

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog,
                                 QDialogButtonBox, QDoubleSpinBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                                 QMenu, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
                                 QVBoxLayout, QWidget)

from .core import lasdisplay
from .core.las import FAMILIES


def _wrap(text):
    lb = QLabel(text)
    lb.setWordWrap(True)
    return lb


def tr(s):
    return s


def _color_button(color: str):
    b = QPushButton()
    b.setProperty("color", color)
    b.setStyleSheet(f"background:{color}; min-width:40px")

    def pick():
        c = QColorDialog.getColor(QColor(b.property("color")), b)
        if c.isValid():
            b.setProperty("color", c.name())
            b.setStyleSheet(f"background:{c.name()}; min-width:40px")
    b.clicked.connect(pick)
    return b


class LasDisplayDialog(QDialog):
    COLS = [tr("Track"), tr("Curve (family or mnemonic)"), tr("Min"), tr("Max"), tr("Log"), tr("Colour"),
            tr("Width"), tr("Shade")]

    def __init__(self, styles, aliases, section_curves=(), parent=None):
        """section_curves: [(mnemonic, unit, description)] of the LAS files in the section."""
        super().__init__(parent)
        self.setWindowTitle(tr("LAS display"))
        self.aliases = aliases
        self.resize(820, 560)
        tabs = QTabWidget()
        # ------------------------------------------------------- tracks
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(_wrap(tr("Curves drawn for every LAS file, by track (left to right). A curve is a family "
                              "(found with the aliases) or a mnemonic. Missing curves are skipped.")))
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        v.addWidget(self.table)
        row = QHBoxLayout()
        b = QPushButton(tr("Add curve"))
        b.clicked.connect(lambda: self._add(lasdisplay.CurveStyle(curve="RESD", lo=0.2, hi=2000, log=True,
                                                                  color="#d62728", track=2)))
        row.addWidget(b)
        pm = QMenu(self)
        for k, st in lasdisplay.PRESETS.items():
            pm.addAction(f"{k}  ({FAMILIES.get(k, '')})", lambda st=st: self._add(st))
        b = QPushButton(tr("Add preset"))
        b.setMenu(pm)
        row.addWidget(b)
        b = QPushButton(tr("Remove"))
        b.clicked.connect(self._remove)
        row.addWidget(b)
        b = QPushButton(tr("Reset to GR"))
        b.clicked.connect(lambda: self._load(list(lasdisplay.DEFAULT)))
        row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        tabs.addTab(w, tr("Tracks"))
        # ------------------------------------------------------ aliases
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(_wrap(tr("Your aliases win over the built-in AlasKA dictionaries ({:,} mnemonics, "
                              "FRI Energy Analytics, MIT licence). Curves of the LAS files in the section are "
                              "listed; set a family to fix one.").format(len(aliases.base))))
        self.alias = QTableWidget(0, 4)
        self.alias.setHorizontalHeaderLabels([tr("Mnemonic"), tr("Description"), tr("Family"), tr("From")])
        self.alias.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.alias.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        v.addWidget(self.alias)
        row = QHBoxLayout()
        b = QPushButton(tr("Add alias"))
        b.clicked.connect(lambda: self._add_alias("", "", ""))
        row.addWidget(b)
        b = QPushButton(tr("Remove"))
        b.clicked.connect(lambda: [self.alias.removeRow(r) for r in sorted(
            {i.row() for i in self.alias.selectedIndexes()}, reverse=True)])
        row.addWidget(b)
        row.addStretch(1)
        row.addWidget(QLabel(tr("Test a mnemonic")))
        self.test = QLineEdit()
        self.test.setMaximumWidth(120)
        self.test_out = QLabel("")
        self.test.textChanged.connect(lambda t: self.test_out.setText(
            (self.aliases.family(t) or tr("unknown")) if t.strip() else ""))
        row.addWidget(self.test)
        row.addWidget(self.test_out)
        v.addLayout(row)
        v.addWidget(_wrap(tr("Families: ") + ", ".join(f"{k} ({d})" for k, d in FAMILIES.items())))
        tabs.addTab(w, tr("Aliases"))
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._load(styles)
        seen = set()
        for m, d in sorted(aliases.user.items()):
            self._add_alias(m, "", d, "yours")
            seen.add(m.upper())
        rows = []
        for m, u, d in section_curves:
            if m.upper() in seen or m.upper() in ("DEPT", "DEPTH"):
                continue
            seen.add(m.upper())
            fam = aliases.family(m, d, u)
            rows.append((fam != "", m, d, fam))
        for _, m, d, fam in sorted(rows):
            self._add_alias(m, d, fam, "built-in" if fam else "")

    # ------------------------------------------------------------- tracks
    def _load(self, styles):
        self.table.setRowCount(0)
        for s in styles:
            self._add(s)

    def _add(self, s):
        r = self.table.rowCount()
        self.table.insertRow(r)
        tk = QSpinBox()
        tk.setRange(1, 8)
        tk.setValue(int(s.track or 1))
        self.table.setCellWidget(r, 0, tk)
        cb = QComboBox()
        cb.setEditable(True)
        cb.addItems(list(FAMILIES))
        cb.setCurrentText(s.curve)
        self.table.setCellWidget(r, 1, cb)
        for c, val in ((2, s.lo), (3, s.hi)):
            sp = QDoubleSpinBox()
            sp.setRange(-1e6, 1e6)
            sp.setDecimals(3)
            sp.setValue(val)
            self.table.setCellWidget(r, c, sp)
        lg = QCheckBox()
        lg.setChecked(bool(s.log))
        self.table.setCellWidget(r, 4, lg)
        self.table.setCellWidget(r, 5, _color_button(s.color))
        wd = QDoubleSpinBox()
        wd.setRange(0.2, 6)
        wd.setSingleStep(0.2)
        wd.setValue(s.width)
        self.table.setCellWidget(r, 6, wd)
        fl = QCheckBox()
        fl.setChecked(bool(s.fill))
        self.table.setCellWidget(r, 7, fl)

    def _remove(self):
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(r)

    def styles(self):
        out = []
        for r in range(self.table.rowCount()):
            w = lambda c: self.table.cellWidget(r, c)  # noqa: E731
            curve = w(1).currentText().strip()
            if not curve:
                continue
            out.append(lasdisplay.CurveStyle(curve=curve.upper(), lo=w(2).value(), hi=w(3).value(),
                                             log=w(4).isChecked(), color=w(5).property("color"),
                                             width=w(6).value(), fill=w(7).isChecked(), track=w(0).value()))
        return out or list(lasdisplay.DEFAULT)

    # ------------------------------------------------------------ aliases
    def _add_alias(self, m, d, fam, src=""):
        r = self.alias.rowCount()
        self.alias.insertRow(r)
        self.alias.setItem(r, 0, QTableWidgetItem(m))
        it = QTableWidgetItem(d)
        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
        self.alias.setItem(r, 1, it)
        cb = QComboBox()
        cb.setEditable(True)
        cb.addItems([""] + list(FAMILIES))
        cb.setCurrentText(fam)
        cb.setProperty("orig", fam)
        self.alias.setCellWidget(r, 2, cb)
        it = QTableWidgetItem(src)
        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
        self.alias.setItem(r, 3, it)
        if not fam:
            for c in (0, 1, 3):
                self.alias.item(r, c).setBackground(QColor(255, 240, 200))

    def user_aliases(self) -> dict:
        """The user's aliases: rows marked 'yours' plus rows whose family was changed."""
        out = {}
        for r in range(self.alias.rowCount()):
            m = (self.alias.item(r, 0).text() if self.alias.item(r, 0) else "").strip()
            cb = self.alias.cellWidget(r, 2)
            fam = cb.currentText().strip().upper()
            src = self.alias.item(r, 3).text() if self.alias.item(r, 3) else ""
            if m and fam and (src == "yours" or fam != (cb.property("orig") or "")):
                out[m] = fam
        return out
