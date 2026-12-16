"""The dock that holds the log section view and its toolbar."""
from __future__ import annotations

from qgis.core import QgsMapLayerProxyModel
from qgis.gui import QgsDockWidget, QgsMapLayerComboBox
from qgis.PyQt.QtCore import QSize, Qt
from qgis.PyQt.QtGui import QKeySequence
from qgis.PyQt.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                                 QLabel, QShortcut, QSpinBox, QStyle, QTextBrowser, QToolButton, QVBoxLayout,
                                 QWidget)

from .logview import LogSectionView


def tr(s):
    from qgis.PyQt.QtCore import QCoreApplication
    return QCoreApplication.translate("WellTopsView", s)


HELP = ("Click a log: pick the active top    Drag a pick: move it    Drag elsewhere: pan\n"
        "Wheel: scroll    Shift+wheel: scroll sideways    Ctrl+wheel: zoom depth\n"
        "Ctrl+Shift+wheel: zoom width    Alt+wheel: zoom both    F: fit    F11: full screen\n"
        "Click ? for all of the help")

HELP_HTML = """
<h3>Well Tops section: how to use it</h3>
<h4>Picking</h4>
<table cellpadding="3">
<tr><td><b>Click a log</b></td><td>pick the active top there (moves its pick if the well has one)</td></tr>
<tr><td><b>Drag a pick</b></td><td>move it</td></tr>
<tr><td><b>1 – 9, 0</b></td><td>choose the active top by its place in the Tops list (0 = the 10th); also the <i>Top</i> box</td></tr>
<tr><td><b>Tab / Shift+Tab</b></td><td>next / previous top (wraps around)</td></tr>
<tr><td><b>Del</b> over a pick</td><td>delete it</td></tr>
<tr><td><b>Ctrl+Z / Ctrl+Y</b></td><td>undo / redo picks</td></tr>
<tr><td><b>Right click</b> a log</td><td>pick here, delete, quality, comment, well status, choose another
  log, section or LAS file, edit the depth registration, open the image, LIC/DRA or LAS file, set the KB,
  remove the well</td></tr>
<tr><td><b>C</b> over a well</td><td>mark it <i>checked</i> (all tops looked at) or back to not checked.
  Statuses: not checked, in progress (set by the first pick), checked, skip. They are saved in the tops
  GeoPackage and colour the Wells with logs layer.</td></tr>
</table>
<h4>LAS curves</h4>
<p><i>Logs</i> in the toolbar: <b>Raster + LAS</b> (side by side, LAS on the left), Raster only, or LAS only.
<i>LAS display…</i> sets the tracks: which curves (by family: GR, RESD, NPHI... or by mnemonic), scale,
log/linear, colour, shading. GR 0–150 is the default. Curve names are matched to families with the AlasKA
dictionaries (FRI Energy Analytics) and your own aliases (the <i>Aliases</i> tab). Right-click a well to
choose another LAS file.</p>
<h4>Zone</h4>
<p>Tick tops in the <i>Zone</i> column of the Tops list. For each well the expected depth of each ticked top
comes from its pick, its reference top, or an estimate from nearby wells; a well whose logs do not reach it
is flagged <span style="color:#c00">out of zone</span> in the section header (orange: some tops), and
in the Wells with logs layer (red outline). Dotted lines in the logs show expected depths not yet picked.</p>
<h4>Wells with logs layer</h4>
<p>Colour = status (blue not checked, orange in progress, green checked, grey skip); shape = data
(circle raster, square LAS, diamond both); red / orange outline = out of zone / partly.</p>
<h4>Moving around</h4>
<table cellpadding="3">
<tr><td><b>W A S D</b></td><td>scroll up / left / down / right (Shift: half a screen)</td></tr>
<tr><td><b>Wheel</b></td><td>scroll up / down</td></tr>
<tr><td><b>Shift + wheel</b></td><td>scroll left / right</td></tr>
<tr><td><b>Ctrl + wheel</b></td><td>zoom depth (vertical exaggeration)</td></tr>
<tr><td><b>Ctrl + Shift + wheel</b></td><td>zoom width</td></tr>
<tr><td><b>Alt + wheel</b></td><td>zoom both ways</td></tr>
<tr><td><b>+ / −</b></td><td>zoom depth</td></tr>
<tr><td><b>Drag</b> off a pick, or <b>middle button</b></td><td>pan</td></tr>
<tr><td><i>Box → section</i> (Section group)</td><td>drag a box on the map: its wells with logs are
  projected at right angles onto the centre line of the box's long axis, ordered along it and spaced by
  their distance along it</td></tr>
<tr><td><b>Overview</b> (bottom right)</td><td>the whole section; the red box is the part in view.
  Click to jump there, drag the box to move. <i>Overview</i> in the toolbar hides it.</td></tr>
<tr><td><b>F</b> / <i>Fit</i></td><td>fit the whole section</td></tr>
<tr><td><i>Zoom to top</i></td><td>zoom to the active top's picks (or its reference tops)</td></tr>
</table>
<h4>Window</h4>
<table cellpadding="3">
<tr><td><b>Title bar buttons</b></td><td>help, minimize (rolls the docked window up to its title; a
  floating window goes to the taskbar), full screen, float / dock, close</td></tr>
<tr><td><b>F11</b></td><td>full screen on / off (Esc leaves it)</td></tr>
<tr><td>Floating window</td><td>has its own minimize / maximize / close buttons; <i>Dock</i> in the
  toolbar puts it back</td></tr>
</table>
<h4>Display</h4>
<p><b>Datum</b>: subsea Z (elevation = KB − MD, the default), measured depth, or flattened on a surface
raster. <b>Spacing</b>: equal or by distance. <b>Width</b>: log column width.
<b>Reference tops</b>: ticks in the top's colour at the right edge of each log, labelled
<i>name (ref)</i> (<i>all</i>: every reference top, including tops not in your list, in grey).</p>
<p>Correlation lines are <b>solid</b> between wells that both have a pick and <b>dashed</b> through wells
that do not have one yet.</p>
<h4>Depth registration</h4>
<p><i>Registration…</i> (or right-click a log) opens the log image with its tie points and a depth grid:
drag tie lines, double-click to add ties or sections, Shift+drag to slide the grid, then save LIC / DRA.
Its own <b>?</b> button lists the keys.</p>
<p>Every pick is saved to the tops GeoPackage at once (x, y, MD, KB, elevation, source, interpreter).</p>
"""


def show_help(parent=None):
    d = QDialog(parent)
    d.setWindowTitle(tr("Well Tops help"))
    lay = QVBoxLayout(d)
    t = QTextBrowser()
    t.setHtml(HELP_HTML)
    t.setOpenExternalLinks(True)
    lay.addWidget(t)
    bb = QDialogButtonBox(QDialogButtonBox.Close)
    bb.rejected.connect(d.reject)
    lay.addWidget(bb)
    d.resize(640, 720)
    d.show()
    return d


class TitleBar(QWidget):
    """The section dock's title bar: title, help, minimize, full screen,
    float / dock and close."""

    def __init__(self, dock):
        super().__init__(dock)
        self.dock = dock
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 1, 2, 1)
        lay.setSpacing(1)
        self.label = QLabel(dock.windowTitle())
        f = self.label.font()
        f.setBold(True)
        self.label.setFont(f)
        lay.addWidget(self.label)
        lay.addStretch(1)
        st = self.style()

        def btn(icon, tip, fn):
            b = QToolButton(self)
            b.setIcon(st.standardIcon(icon))
            b.setToolTip(tip)
            b.setAutoRaise(True)
            b.setIconSize(QSize(12, 12))
            b.clicked.connect(fn)
            lay.addWidget(b)
            return b
        self.b_help = btn(QStyle.SP_TitleBarContextHelpButton, tr("Help: mouse, keys and buttons"),
                          lambda: show_help(dock))
        self.b_min = btn(QStyle.SP_TitleBarMinButton, tr("Minimize (roll up to the title bar)"), dock.toggle_minimized)
        self.b_full = btn(QStyle.SP_TitleBarMaxButton, tr("Full screen (F11)"), dock.toggle_full_screen)
        self.b_float = btn(QStyle.SP_TitleBarNormalButton, tr("Float as its own window / dock it again"),
                           dock.toggle_floating)
        self.b_close = btn(QStyle.SP_TitleBarCloseButton, tr("Close"), dock.close)

    def sync(self):
        st = self.style()
        d = self.dock
        self.b_min.setIcon(st.standardIcon(QStyle.SP_TitleBarUnshadeButton if d.rolled else QStyle.SP_TitleBarMinButton))
        self.b_min.setToolTip(tr("Restore") if d.rolled else tr("Minimize (roll up to the title bar)"))

    def mouseDoubleClickEvent(self, e):  # noqa: N802
        self.dock.toggle_floating()


class SectionDock(QgsDockWidget):
    def __init__(self, parent=None):
        super().__init__(tr("Well Tops section"), parent)
        self.setObjectName("WellTopsSectionDock")
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        bar = QHBoxLayout()
        bar.addWidget(QLabel(tr("Datum")))
        self.datum = QComboBox()
        self.datum.addItem(tr("Subsea Z (elevation)"), "subsea")
        self.datum.addItem(tr("Measured depth"), "md")
        self.datum.addItem(tr("Flatten on surface"), "flatten")
        bar.addWidget(self.datum)
        self.surface = QgsMapLayerComboBox()
        self.surface.setFilters(QgsMapLayerProxyModel.RasterLayer)
        self.surface.setAllowEmptyLayer(True)
        self.surface.setToolTip(tr("Elevation surface (e.g. a gridded top) to flatten on"))
        self.surface_units = QComboBox()
        self.surface_units.addItems(["ft", "m"])
        bar.addWidget(self.surface)
        bar.addWidget(self.surface_units)
        bar.addSpacing(8)
        bar.addWidget(QLabel(tr("Spacing")))
        self.spacing = QComboBox()
        self.spacing.addItem(tr("Equal"), "equal")
        self.spacing.addItem(tr("By distance"), "distance")
        bar.addWidget(self.spacing)
        bar.addWidget(QLabel(tr("Width")))
        self.width = QSpinBox()
        self.width.setRange(40, 1200)
        self.width.setValue(180)
        self.width.setSingleStep(20)
        self.width.setSuffix(" px")
        bar.addWidget(self.width)
        self.refs = QCheckBox(tr("Reference tops"))
        self.refs.setChecked(True)
        self.refs.setToolTip(tr("Show reference tops of the tops in the list (ticks at the right edge)"))
        self.refs_all = QCheckBox(tr("all"))
        self.refs_all.setToolTip(tr("Show every reference top, named"))
        bar.addWidget(self.refs)
        bar.addWidget(self.refs_all)
        bar.addSpacing(8)
        bar.addWidget(QLabel(tr("Top")))
        self.active = QComboBox()
        self.active.setMinimumContentsLength(14)
        bar.addWidget(self.active)
        self.b_fit = QToolButton()
        self.b_fit.setText(tr("Fit"))
        self.b_focus = QToolButton()
        self.b_focus.setText(tr("Zoom to top"))
        self.b_focus.setToolTip(tr("Zoom to the active top's picks (or reference picks)"))
        self.logs_mode = QComboBox()
        self.logs_mode.addItem(tr("Raster + LAS"), "both")
        self.logs_mode.addItem(tr("Raster"), "raster")
        self.logs_mode.addItem(tr("LAS"), "las")
        self.logs_mode.setToolTip(tr("What to show in each well column: the raster image, LAS curves, or both "
                                     "side by side (LAS on the left)"))
        self.b_las = QToolButton()
        self.b_las.setText(tr("LAS display…"))
        self.b_las.setToolTip(tr("Curves, scales and colours of the LAS tracks (GR by default), and curve "
                                 "name aliases"))
        self.b_reg = QToolButton()
        self.b_reg.setText(tr("Registration…"))
        self.b_reg.setToolTip(tr("Open the depth registration (LIC / DRA) of a log in the editor "
                                 "(also: right-click a log)"))
        self.overview = QCheckBox(tr("Overview"))
        self.overview.setChecked(True)
        self.overview.setToolTip(tr("The small map of the whole section in the corner: click or drag its box "
                                    "to move around"))
        self.b_help = QToolButton()
        self.b_help.setText("?")
        self.b_help.setToolTip(HELP)
        self.b_dock = QToolButton()
        self.b_dock.setText(tr("Dock"))
        self.b_dock.setToolTip(tr("Put the window back into the QGIS window"))
        self.b_dock.setVisible(False)
        self.b_help.setVisible(False)            # docked: the title bar has the help button
        self.b_dock.clicked.connect(lambda: self.set_floating_window(False))
        bar.addWidget(QLabel(tr("Logs")))
        bar.addWidget(self.logs_mode)
        bar.addWidget(self.b_las)
        bar.addWidget(self.b_fit)
        bar.addWidget(self.b_focus)
        bar.addWidget(self.b_reg)
        bar.addWidget(self.overview)
        bar.addWidget(self.b_help)
        bar.addStretch(1)
        bar.addWidget(self.b_dock)
        lay.addLayout(bar)
        self.view = LogSectionView()
        self.view.setFocusPolicy(Qt.StrongFocus)
        lay.addWidget(self.view, 1)
        self.readout = QLabel("")
        self.readout.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.readout.setStyleSheet("color: #333")
        lay.addWidget(self.readout)
        self.setWidget(w)
        self.datum.currentIndexChanged.connect(self._datum_ui)
        self._datum_ui()
        self.b_help.clicked.connect(lambda: show_help(self))
        self.overview.toggled.connect(self._overview)
        self.rolled = False
        self._normal_geom = None
        self._was_docked = False
        self.title = TitleBar(self)
        self.setTitleBarWidget(self.title)
        self.topLevelChanged.connect(self._top_level_changed)
        for seq, fn in (("F11", self.toggle_full_screen), ("Esc", self._escape)):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)

    # ------------------------------------------------------------ window
    def _overview(self, on):
        self.view.mini.setVisible(on)
        if on:
            self.view.mini.place()
            self.view._mini_key = None
            self.view.viewport().update()

    def _top_level_changed(self, floating):
        self.b_dock.setVisible(floating)
        self.b_help.setVisible(floating)
        if floating and not self.isFullScreen() and self.titleBarWidget() is not None:
            self._when_released()
        self._check_chrome_later()

    def _check_chrome_later(self):
        from qgis.PyQt.QtCore import QTimer
        QTimer.singleShot(0, self.check_chrome)

    def check_chrome(self):
        """Put the window buttons back whatever moved the dock: docked = our title bar
        (help, minimize, full screen, float, close); floating = a normal window with
        the system minimize / maximize / close. Docking by dragging, or QGIS restoring
        the dock's saved place, would otherwise leave a bare title or a tool window."""
        if self.isFullScreen():
            return
        if QApplication.mouseButtons() != Qt.NoButton:      # mid-drag: look again when released
            from qgis.PyQt.QtCore import QTimer
            QTimer.singleShot(150, self.check_chrome)
            return
        if not self.isFloating():
            if self.titleBarWidget() is not self.title:
                self.setTitleBarWidget(self.title)
                self.title.show()
            self.b_dock.setVisible(False)
            self.b_help.setVisible(False)            # docked: the title bar has the help button
        elif self.titleBarWidget() is not None or not (self.windowFlags() & Qt.WindowMinimizeButtonHint) \
                or (self.windowFlags() & Qt.Tool) == Qt.Tool:
            if self.isVisible():
                self.set_floating_window(True)

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self._check_chrome_later()

    def _when_released(self):
        """Turn a dock that was dragged out into a normal window once the mouse
        is up (changing the window in the middle of the drag would stop it)."""
        from qgis.PyQt.QtCore import QTimer
        if QApplication.mouseButtons() != Qt.NoButton:
            QTimer.singleShot(150, self._when_released)
        elif self.isFloating() and self.titleBarWidget() is not None:
            self.set_floating_window(True)

    def set_floating_window(self, on: bool):
        """Floating: a normal window with the system minimize / maximize / close
        buttons (and a taskbar entry). Docked: back in the QGIS window."""
        if on:
            if not self.isFloating():
                self.setFloating(True)
            self.setTitleBarWidget(None)          # the system title bar takes over
            g = self.geometry()
            self.setWindowFlags(Qt.Window | Qt.CustomizeWindowHint | Qt.WindowTitleHint |
                                Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint |
                                Qt.WindowCloseButtonHint)
            self.setGeometry(g)
            self.show()
            self.b_dock.setVisible(True)
            self.b_help.setVisible(True)             # floating: no title-bar help, so show it here
        else:
            if self.isFullScreen() or self.isMaximized():
                self.showNormal()
            self.setTitleBarWidget(self.title)
            self.setFloating(False)
            self.b_dock.setVisible(False)
            self.b_help.setVisible(False)            # docked: the title bar has the help button
            self.show()

    def toggle_floating(self):
        self.set_floating_window(not self.isFloating())

    def toggle_full_screen(self):
        if self.isFullScreen():
            self.showNormal()
            if self._was_docked:
                self.set_floating_window(False)
            elif self._normal_geom is not None:
                self.setGeometry(self._normal_geom)
            return
        if self.rolled:
            self.toggle_minimized()
        self._was_docked = not self.isFloating()
        if self._was_docked:
            self.set_floating_window(True)
        self._normal_geom = self.geometry()
        scr = (self.screen() if hasattr(self, "screen") else None) or QApplication.primaryScreen()
        self.setGeometry(scr.geometry())
        self.showFullScreen()
        self.activateWindow()
        self.view.setFocus()

    def _escape(self):
        if self.isFullScreen():
            self.toggle_full_screen()

    def toggle_minimized(self):
        if self.isFloating():
            self.showMinimized()
            return
        body = self.widget()
        self.rolled = not self.rolled
        body.setVisible(not self.rolled)
        if self.rolled:
            self._max_h = self.maximumHeight()
            self.setMaximumHeight(self.title.sizeHint().height() + 4)
        else:
            self.setMaximumHeight(getattr(self, "_max_h", 16777215))
        self.title.sync()

    def _datum_ui(self):
        fl = self.datum.currentData() == "flatten"
        self.surface.setVisible(fl)
        self.surface_units.setVisible(fl)

    def set_active_items(self, names, active):
        self.active.blockSignals(True)
        self.active.clear()
        self.active.addItems(list(names))
        if active in names:
            self.active.setCurrentText(active)
        self.active.blockSignals(False)
