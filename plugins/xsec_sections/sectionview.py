"""The section view: a dock with the matplotlib figure, a section picker, the
vertical exaggeration, and a readout that follows the cursor (and moves a
marker on the map)."""
from __future__ import annotations

from qgis.gui import QgsDockWidget
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QSizePolicy,
                                 QVBoxLayout, QWidget)


def tr(s):
    from qgis.PyQt.QtCore import QCoreApplication
    return QCoreApplication.translate("XsecSectionView", s)


class SectionView(QgsDockWidget):
    hovered = pyqtSignal(object, float, float)     # section, distance (map units), z; None = left
    sectionChanged = pyqtSignal(str)
    veChanged = pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(tr("Xsec section view"), parent)
        self.setObjectName("XsecSectionView")
        try:
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
        except ImportError:                       # matplotlib < 3.5
            from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg, NavigationToolbar2QT
        from matplotlib.figure import Figure

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        top.addWidget(QLabel(tr("Section")))
        self.pick = QComboBox()
        self.pick.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        top.addWidget(self.pick)
        top.addSpacing(12)
        top.addWidget(QLabel(tr("VE")))
        self.ve = QDoubleSpinBox()
        self.ve.setRange(0, 1000)
        self.ve.setDecimals(1)
        self.ve.setSpecialValueText(tr("fit"))
        self.ve.setToolTip(tr("Vertical exaggeration (true scale distance vs elevation). 'fit' fills the view."))
        top.addWidget(self.ve)
        top.addStretch(1)
        self.readout = QLabel("")
        self.readout.setTextInteractionFlags(Qt.TextSelectableByMouse)
        top.addWidget(self.readout)
        lay.addLayout(top)

        try:
            self.figure = Figure(figsize=(10, 4), dpi=100, layout="constrained")
        except TypeError:                         # matplotlib < 3.5
            self.figure = Figure(figsize=(10, 4), dpi=100, constrained_layout=True)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.toolbar = NavigationToolbar2QT(self.canvas, w)
        lay.addWidget(self.toolbar)
        lay.addWidget(self.canvas, 1)
        self.setWidget(w)

        self.result = None
        self.k = 1.0
        self.zunits = "ft"
        self._busy = False
        self.canvas.mpl_connect("motion_notify_event", self._on_move)
        self.canvas.mpl_connect("axes_leave_event", lambda e: self._leave())
        self.canvas.mpl_connect("figure_leave_event", lambda e: self._leave())
        self.pick.currentTextChanged.connect(self._picked)
        self.ve.valueChanged.connect(lambda v: None if self._busy else self.veChanged.emit(float(v)))

    # ------------------------------------------------------------------
    def set_sections(self, names, current=None):
        self._busy = True
        self.pick.clear()
        self.pick.addItems(list(names))
        if current in names:
            self.pick.setCurrentText(current)
        self._busy = False

    def set_ve(self, v):
        self._busy = True
        self.ve.setValue(v)
        self._busy = False

    def current_name(self):
        return self.pick.currentText()

    def _picked(self, name):
        if not self._busy and name:
            self.sectionChanged.emit(name)

    def draw(self, plot_fn, result, sec, k, zunits):
        """plot_fn(ax) draws the section; keeps the toolbar's home view."""
        self.result, self.sec, self.k, self.zunits = result, sec, k, zunits
        self.figure.clear()
        ax = self.figure.add_subplot(111)
        plot_fn(ax)
        self.canvas.draw_idle()
        self.toolbar.update()          # reset the zoom history

    def show_message(self, text):
        self.result = None
        self.sec = None
        self.figure.clear()
        self.figure.text(0.5, 0.5, text, ha="center", va="center", wrap=True, color="0.3")
        self.canvas.draw_idle()

    def _on_move(self, e):
        sec = getattr(self, "sec", None)
        if sec is None or e.inaxes is None or e.xdata is None:
            self._leave()
            return
        d = e.xdata / self.k
        if d < 0 or d > sec.path.length:
            self._leave()
            return
        self.readout.setText(f"{sec.name}  d = {e.xdata:,.0f} {self.zunits}   z = {e.ydata:,.1f} {self.zunits}")
        self.hovered.emit(sec, float(d), float(e.ydata))

    def _leave(self):
        self.readout.setText("")
        self.hovered.emit(None, 0.0, 0.0)
