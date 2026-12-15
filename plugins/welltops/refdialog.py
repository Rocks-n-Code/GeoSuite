"""Dialog: which columns of a tops table are the API, the pick name, the depth...

Opens when a reference tops file is added (columns pre-filled from their names) and
on double-click in the Reference tops list. Returns one source string per chosen
layer (see core.reftops)."""
from __future__ import annotations

from qgis.PyQt.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                                 QHBoxLayout, QLabel, QLineEdit, QListWidget, QTableWidget,
                                 QTableWidgetItem, QVBoxLayout)

from .core import reftops as R

NONE = "—"
PREVIEW_ROWS = 12


def tr(s):
    from qgis.PyQt.QtCore import QCoreApplication
    return QCoreApplication.translate("WellTops", s)


def _wrap(text):
    lb = QLabel(text)
    lb.setWordWrap(True)
    return lb


class TopsSourceDialog(QDialog):
    def __init__(self, source: str, parent=None):
        super().__init__(parent)
        self.path, self.opts = R.parse_source(source)
        self.setWindowTitle(tr("Reference tops columns"))
        self.resize(760, 620)
        v = QVBoxLayout(self)
        v.addWidget(_wrap(tr("<b>{}</b><br>Choose the columns that hold each well's API number and the "
                             "pick depth (measured depth, ft). Use a formation-name column when the table has "
                             "one row per pick; with one row per well, leave it at — and give the pick a name. "
                             "A base column adds a second pick named “… base”.").format(self.path)))
        self.layers = QListWidget()
        self.layers.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.layers.setMaximumHeight(110)
        names = R.layers(self.path)
        self.layer_names = [n for n in names if n]
        self.layers.addItems(self.layer_names)
        f = QFormLayout()
        if self.layer_names:
            self.layers.setToolTip(tr("Select one or more layers; they get the same columns."))
            f.addRow(tr("Layers"), self.layers)
            want = self.opts.get("layer") or self.layer_names[0]
            for i, n in enumerate(self.layer_names):
                if n == want:
                    self.layers.item(i).setSelected(True)
            self.layers.itemSelectionChanged.connect(self._layer_changed)
        self.api, self.name, self.md, self.base, self.src = (QComboBox() for _ in range(5))
        self.fixed = QLineEdit()
        self.where = QComboBox()
        self.keep = QLineEdit()
        self.keep.setPlaceholderText(tr("values to keep, comma-separated (e.g. high, medium)"))
        self.seen = QLabel("")
        self.seen.setStyleSheet("color: #555")
        self.seen.setWordWrap(True)
        f.addRow(tr("API column"), self.api)
        f.addRow(tr("Formation name column"), self.name)
        f.addRow(tr("Pick name (no name column)"), self.fixed)
        f.addRow(tr("Top depth (MD) column"), self.md)
        f.addRow(tr("Base depth (MD) column"), self.base)
        f.addRow(tr("Source column"), self.src)
        fr = QHBoxLayout()
        fr.addWidget(self.where, 1)
        fr.addWidget(self.keep, 2)
        f.addRow(tr("Only rows where"), fr)
        f.addRow("", self.seen)
        v.addLayout(f)
        v.addWidget(QLabel(tr("First rows:")))
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        v.addWidget(self.table, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        self.ok_button = bb.button(QDialogButtonBox.Ok)
        v.addWidget(bb)
        for c in (self.api, self.name, self.md, self.base, self.src):
            c.currentIndexChanged.connect(self._check)
        self.name.currentIndexChanged.connect(self._name_changed)
        self.where.currentIndexChanged.connect(self._where_changed)
        self.fixed.textChanged.connect(self._check)
        self._fill(first=True)

    # ------------------------------------------------------------ layers
    def selected_layers(self) -> list[str]:
        if not self.layer_names:
            return [""]
        return [self.layer_names[i] for i in range(len(self.layer_names)) if self.layers.item(i).isSelected()]

    def _layer_changed(self):
        self._fill(first=False)

    def _fill(self, first: bool):
        lays = self.selected_layers()
        layer = lays[0] if lays else ""
        try:
            self.head = R.header(self.path, layer) if lays else []
        except Exception as e:  # noqa: BLE001
            self.head = []
            self.status.setText(tr("Can't read: {}").format(e))
        g = R.guess(self.head)
        if first and any(r in self.opts for r in R.ROLES):
            g = {r: self.opts.get(r, "") for r in R.ROLES}
        elif not first:                          # keep the user's choices where the columns exist
            cur = self.columns()
            g = {r: (cur[r] if cur[r] in self.head else g[r]) for r in R.ROLES}
        for combo, role, optional in ((self.api, "api", False), (self.name, "name", True), (self.md, "md", False),
                                      (self.base, "base", True), (self.src, "source", True)):
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(([NONE] if optional or not g[role] else []) + self.head)
            combo.setCurrentText(g[role] if g[role] else NONE)
            combo.blockSignals(False)
        self.where.blockSignals(True)
        self.where.clear()
        self.where.addItems([NONE] + self.head)
        w = self.opts.get("where", "") if first else ""
        self.where.setCurrentText(w if w in self.head else NONE)
        self.where.blockSignals(False)
        if first:
            self.keep.setText(self.opts.get("in", "").replace(",", ", "))
            self.fixed.setText(self.opts.get("fixed") or R.default_name(self.path, layer))
        elif not self.fixed.isModified():
            self.fixed.setText(R.default_name(self.path, layer))
        self._preview(layer)
        self._name_changed()
        self._where_changed()

    def _preview(self, layer):
        self.table.clear()
        if not self.head:
            return
        try:
            rws = list(R.rows(self.path, layer, self.head, limit=PREVIEW_ROWS))
        except Exception as e:  # noqa: BLE001
            self.status.setText(tr("Can't read: {}").format(e))
            return
        self.table.setColumnCount(len(self.head))
        self.table.setRowCount(len(rws))
        self.table.setHorizontalHeaderLabels(self.head)
        for i, r in enumerate(rws):
            for j, x in enumerate(r):
                self.table.setItem(i, j, QTableWidgetItem("" if x is None else str(x)))
        self.table.resizeColumnsToContents()
        for j in range(len(self.head)):
            self.table.setColumnWidth(j, min(self.table.columnWidth(j), 180))

    # ------------------------------------------------------------- state
    def _cur(self, combo) -> str:
        t = combo.currentText()
        return "" if t == NONE else t

    def columns(self) -> dict:
        return dict(api=self._cur(self.api), name=self._cur(self.name), md=self._cur(self.md),
                    base=self._cur(self.base), source=self._cur(self.src))

    def _name_changed(self, *_):
        self.fixed.setEnabled(not self._cur(self.name))
        self._check()

    def _where_changed(self, *_):
        col = self._cur(self.where)
        self.keep.setEnabled(bool(col))
        self.seen.setText("")
        if not col:
            return
        lays = self.selected_layers()
        vals = {}
        try:
            for (x,) in R.rows(self.path, lays[0] if lays else "", [col], limit=5000):
                k = R._norm(x)
                vals[k] = vals.get(k, 0) + 1
        except Exception:  # noqa: BLE001
            return
        top = sorted(vals.items(), key=lambda kv: -kv[1])[:12]
        self.seen.setText(tr("Values in the first rows: ") + ", ".join(f"{k or '(empty)'} ({n})" for k, n in top)
                          + (" …" if len(vals) > 12 else ""))

    def _check(self, *_):
        c = self.columns()
        ok = bool(c["api"] and c["md"] and self.selected_layers() and (c["name"] or self.fixed.text().strip()))
        self.ok_button.setEnabled(ok)
        if not ok:
            self.status.setText(tr("Choose an API column, a top depth column and (without a name column) a pick name."))
        elif not self.status.text().startswith(tr("Can't read")):
            self.status.setText("")

    # ---------------------------------------------------------------- out
    def sources(self) -> list[str]:
        c = self.columns()
        lays = self.selected_layers()
        fixed = self.fixed.text().strip()
        default_first = R.default_name(self.path, lays[0] if lays else "")
        out = []
        for layer in lays:
            o = dict(layer=layer, api=c["api"], name=c["name"], md=c["md"], base=c["base"], source=c["source"])
            if not c["name"]:
                # several layers keep their own names unless the user typed one
                o["fixed"] = R.default_name(self.path, layer) if (len(lays) > 1 and fixed == default_first) else fixed
            w = self._cur(self.where)
            keep = ",".join(s.strip() for s in self.keep.text().split(",") if s.strip())
            if w and keep:
                o["where"], o["in"] = w, keep
            out.append(R.make_source(self.path, o))
        return out

    def _ok(self):
        try:
            R.RefTops.mapping(self.sources()[0])
        except Exception as e:  # noqa: BLE001
            self.status.setText(str(e))
            return
        self.accept()


def ask_sources(source: str, parent=None) -> list[str]:
    """Run the dialog; [] when cancelled."""
    d = TopsSourceDialog(source, parent)
    return d.sources() if d.exec_() == QDialog.Accepted else []

