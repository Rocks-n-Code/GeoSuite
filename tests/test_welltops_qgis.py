"""Headless integration test of the Well Tops plugin on Kansas data (local
only: needs D:/KS/Raster (images + LogVision output), C:/GIS/KS/WELLS_20250722.gpkg, C:/GIS/KS/ks_tops.txt).

    set QT_QPA_PLATFORM=windows   (fonts in screenshots; offscreen has none)
    "C:\\Program Files\\QGIS 3.36.2\\bin\\python-qgis.bat" tests\\test_welltops_qgis.py [outdir]
"""
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsProject, QgsVectorLayer  # noqa: E402

app = QgsApplication([], True)
app.initQgis()

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="welltops_"))
OUT.mkdir(parents=True, exist_ok=True)
WELLS = "C:/GIS/KS/WELLS_20250722.gpkg"
LOGS = "D:/KS/Raster"          # LogVision output now sits in the county folders
REF = "C:/GIS/KS/ks_tops.txt"
SECTION = ["1505510016", "1505520930", "1505520823", "1505520660", "1505521302", "1505520910"]
results = []


def check(name, fn):
    t = time.time()
    try:
        fn()
        results.append((name, True, ""))
        print(f"ok   {name} ({time.time() - t:.1f}s)", flush=True)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        results.append((name, False, str(e)))
        print("FAIL", name, e, flush=True)


import welltops.plugin as wp  # noqa: E402

CACHE = OUT / "cache"
CACHE.mkdir(exist_ok=True)
wp.cache_dir = lambda: str(CACHE)
from qgis.testing.mocked import get_iface  # noqa: E402
from qgis.PyQt.QtWidgets import QMessageBox  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402

QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)


def _box(kind):
    """A message box would wait for a click forever (offscreen): print it and go on."""
    def f(parent, title, text, *a, **k):
        print(f"     [{kind}] {title}: {text}", flush=True)
        return QMessageBox.Ok
    return staticmethod(f)


for _k in ("warning", "information", "critical"):
    setattr(QMessageBox, _k, _box(_k))
iface = get_iface()
prj = QgsProject.instance()
prj.setCrs(QgsCoordinateReferenceSystem("EPSG:26914"))
S = {}


def t_setup():
    lyr = QgsVectorLayer(WELLS, "KS wells", "ogr")
    assert lyr.isValid()
    lyr.setSubsetString("\"API_NUMBER\" LIKE '15-055-%'")
    prj.addMapLayer(lyr)
    S["wells"] = lyr
    pl = wp.WellTopsPlugin(iface)
    pl.sync = True
    pl.initGui()
    pl._ensure_ui()
    pl.dock.show()
    pl.sdock.show()
    S["pl"] = pl
    d = pl.dock
    d.set_well_layer(lyr)
    assert d.api_field.currentField() == "API_NUMBER", d.api_field.currentField()
    assert d.name_field.currentField() == "LEASE_WELL_NAME"
    d.set_kb_layer(lyr)
    assert d.kb_field.currentField() == "ELEVATION" and d.kb_ref.currentField() == "ELEV_REF"
    d.folders.clear()
    d.folders.addItem(LOGS)
    pl.rebuild_index()
    assert len(pl.index) > 10000, len(pl.index)
    pl.add_reftops(REF)
    assert len(pl.ref) > 1_000_000
    d.interpreter.setText("test")


def t_store():
    pl = S["pl"]
    from welltops.store import TopsStore
    gp = OUT / "tops_test.gpkg"
    if gp.exists():
        gp.unlink()
    TopsStore.create(str(gp), prj.crs().toWkt())
    pl.open_store(str(gp))
    for name in ("Stone Corral Formation", "Hutchinson Salt Member", "Hutchinson Salt Member base"):
        pl.add_top(name)
    assert [d.name for d in pl.defs][1] == "Hutchinson Salt Member"
    pl.defs[0].color = "#2ca02c"
    pl.defs[1].color = "#d62728"
    pl.defs[2].color = "#1f77b4"
    pl._save_defs()


def t_wells():
    pl = S["pl"]
    lyr = S["wells"]
    from welltops.core import api
    feats = {}
    for f in lyr.getFeatures():
        a = api.api10(f["API_NUMBER"])
        if a in SECTION and a not in feats:
            feats[a] = f
    for a in SECTION:
        pl.add_well_feature(feats[a])
    assert pl.section == SECTION, pl.section
    for a in SECTION:
        w = pl.wells[a]
        assert w.kb and w.kb > 2500, (a, w.kb)
        assert w.log_image, a
    assert all(c.strip is not None for c in pl.view.columns), [c.error for c in pl.view.columns]


def t_picks():
    pl = S["pl"]
    pl.set_active("Hutchinson Salt Member")
    pl.copy_reference_picks()
    n = sum(1 for (a, t) in pl.picks if t == "Hutchinson Salt Member")
    assert n == 6, n
    # take two away so the line is dashed there; pick one by hand
    pl.delete_pick(SECTION[2], "Hutchinson Salt Member")
    pl.delete_pick(SECTION[3], "Hutchinson Salt Member")
    pl.pick_at(SECTION[3], 2360.0)
    pl.move_pick(SECTION[3], "Hutchinson Salt Member", 2348.5)
    assert pl.picks[(SECTION[3], "Hutchinson Salt Member")].md == 2348.5
    pl.do_undo()
    assert pl.picks[(SECTION[3], "Hutchinson Salt Member")].md == 2360.0
    pl.do_redo()
    pl.set_active("Stone Corral Formation")
    pl.copy_reference_picks()
    pl.set_active("Hutchinson Salt Member base")
    pl.copy_reference_picks()
    for a in SECTION[1:3]:
        pl.delete_pick(a, "Hutchinson Salt Member base")
    pl.set_active("Hutchinson Salt Member")
    # what is in the GeoPackage
    from welltops.store import TopsStore
    st = TopsStore(pl.store.path)
    ps = st.picks()
    assert len(ps) == len(pl.picks), (len(ps), len(pl.picks))
    w = pl.wells[SECTION[3]]
    lyr = QgsVectorLayer(f"{pl.store.path}|layername=tops", "t", "ogr")
    f = next(x for x in lyr.getFeatures() if x["api10"] == SECTION[3] and x["top"] == "Hutchinson Salt Member")
    assert abs(f["elev_ft"] - (w.kb - 2348.5)) < 1e-6
    assert abs(f.geometry().constGet().z() - f["elev_ft"]) < 1e-6
    st.close()


def t_section_save():
    pl = S["pl"]
    pl.dock.saved.setCurrentText("Finney W-E")
    pl.save_section()
    assert "Finney W-E" in pl.store.sections()
    pl.clear_section()
    pl.dock.saved.setCurrentText("Finney W-E")
    pl.load_section()
    assert pl.section == SECTION


def t_screens():
    pl = S["pl"]
    from qgis.PyQt.QtCore import QSize
    pl.sdock.resize(QSize(1500, 760))
    pl.sdock.widget().resize(QSize(1500, 760))
    pl.view.resize(1480, 680)
    pl.sdock.width.setValue(200)
    app.processEvents()
    pl.zoom_to_active()
    app.processEvents()
    pl.sdock.grab().save(str(OUT / "section_subsea.png"))
    pl.view.fit()
    app.processEvents()
    pl.sdock.grab().save(str(OUT / "section_subsea_full.png"))
    pl.sdock.datum.setCurrentIndex(pl.sdock.datum.findData("md"))
    pl.zoom_to_active()
    app.processEvents()
    pl.sdock.grab().save(str(OUT / "section_md.png"))
    pl.sdock.datum.setCurrentIndex(pl.sdock.datum.findData("subsea"))
    pl.zoom_to_active()
    pl.view.scale(1.0, 4.0)
    app.processEvents()
    pl.sdock.grab().save(str(OUT / "section_zoomed.png"))
    pl.dock.resize(QSize(420, 1100))
    pl.dock.widget().resize(QSize(420, 1100))
    pl.dock.widget().widget().resize(QSize(400, 1100))
    app.processEvents()
    pl.dock.widget().widget().grab().save(str(OUT / "dock.png"))


def t_with_logs():
    pl = S["pl"]
    lyr = pl.wells_with_logs_layer()
    n = lyr.featureCount()
    assert n > 300, n
    src = lyr.source()
    assert "tops_test.gpkg" in src and "wells_with_logs" in src, src     # saved, not a memory layer
    assert lyr.providerType() == "ogr"
    lyr2 = pl.wells_with_logs_layer()                                    # refresh: same layer, rewritten
    assert lyr2 is lyr and lyr.featureCount() == n, (lyr2, lyr.featureCount(), n)
    assert sum(1 for x in prj.mapLayers().values() if x.customProperty("welltops/wells_with_logs")) == 1
    fresh = QgsVectorLayer(src, "check", "ogr")
    assert fresh.featureCount() == n
    f = next(fresh.getFeatures())
    assert f["n_logs"] >= 1 and f["best_log"] and f["updated"], f.attributes()
    pl.rebuild_index()                                                   # refreshes it too
    assert lyr.featureCount() == n


def t_window():
    """Title bar buttons, full screen, roll-up, overview map, help, wheel."""
    from qgis.PyQt.QtCore import QEvent, QPoint, QPointF, Qt
    from qgis.PyQt.QtGui import QMouseEvent, QWheelEvent
    from qgis.PyQt.QtWidgets import QApplication
    pl = S["pl"]
    sd, v = pl.sdock, pl.view
    from qgis.PyQt.QtWidgets import QMainWindow
    mw = iface.mainWindow()
    assert isinstance(mw, QMainWindow), type(mw)
    mw.addDockWidget(Qt.BottomDockWidgetArea, sd)
    sd.setFloating(False)
    mw.resize(1600, 980)
    mw.show()
    sd.show()
    app.processEvents()
    tb = sd.titleBarWidget()
    assert tb is sd.title and tb.b_full and tb.b_min and tb.b_close and tb.b_help
    # dragged out / dragged back in / QGIS restoring its place: the buttons come back
    for step, want_float in ((lambda: sd.setFloating(True), True), (lambda: sd.setFloating(False), False),
                             (lambda: sd.setFloating(True), True), (lambda: mw.restoreDockWidget(sd), True),
                             (lambda: sd.set_floating_window(False), False)):
        step()
        for _ in range(3):
            app.processEvents()
        if want_float:
            f = sd.windowFlags()
            assert sd.isFloating() and sd.titleBarWidget() is None and (f & Qt.WindowMinimizeButtonHint) \
                and (f & Qt.Tool) != Qt.Tool, (int(f), sd.titleBarWidget())
            assert sd.b_help.isVisible()                       # floating: the toolbar ? is the only help
        else:
            assert not sd.isFloating() and sd.titleBarWidget() is sd.title and sd.title.b_full.isVisible()
            assert not sd.b_help.isVisible()                   # docked: only the title bar's ?
    # opening Well Tops closes Xsec (setting "close": no prompt); "keep" leaves it open
    from qgis.core import QgsProject, QgsSettings
    from qgis.PyQt.QtWidgets import QDockWidget
    from welltops.switch import KEY, close_other
    old_choice = QgsSettings().value(KEY, None)
    xd = QDockWidget("Xsec", mw)
    xd.setObjectName("XsecDock")
    mw.addDockWidget(Qt.LeftDockWidgetArea, xd)
    xd.show()
    try:
        QgsSettings().setValue(KEY, "keep")
        close_other(iface, "welltops", "xsec_sections")
        assert xd.isVisible()
        QgsSettings().setValue(KEY, "close")
        close_other(iface, "welltops", "xsec_sections")
        assert not xd.isVisible()
    finally:
        QgsSettings().remove(KEY) if old_choice is None else QgsSettings().setValue(KEY, old_choice)
        mw.removeDockWidget(xd)
        xd.deleteLater()
    # the tops file is remembered for the project in the QGIS settings too
    prj = QgsProject.instance()
    old_name = prj.fileName()
    prj.setFileName(str(OUT / "remember.qgz"))
    try:
        pl._save_settings()
        assert pl._project_gpkg() == pl.store.path, (pl._project_gpkg(), pl.store.path)
    finally:
        QgsSettings().remove(pl._project_key())
        prj.setFileName(old_name)
    assert pl._project_key() == "" or old_name
    # overview: visible, inside the view, moves the view on click and drag
    pl.zoom_to_active()
    v.scale(1.0, 3.0)
    app.processEvents()
    m = v.mini
    assert m.isVisible() and v.rect().contains(m.geometry()), (m.geometry(), v.rect())
    before = v.visible_scene_rect().center()
    target = QPoint(m.width() // 2, int(m.height() * 0.85))

    def send(w, kind, pt, buttons):
        QApplication.sendEvent(w, QMouseEvent(kind, QPointF(pt), QPointF(w.mapToGlobal(pt)), Qt.LeftButton,
                                              buttons, Qt.NoModifier))
    send(m, QEvent.MouseButtonPress, target, Qt.LeftButton)
    send(m, QEvent.MouseButtonRelease, target, Qt.NoButton)
    after = v.visible_scene_rect().center()
    want = m.to_scene(QPointF(target))
    assert abs(after.y() - want.y()) < v.visible_scene_rect().height() * 0.6 and abs(after.y() - before.y()) > 1, \
        (before, after, want)
    bx = m.box().center().toPoint()
    send(m, QEvent.MouseButtonPress, bx, Qt.LeftButton)
    send(m, QEvent.MouseMove, bx + QPoint(0, -20), Qt.LeftButton)
    send(m, QEvent.MouseButtonRelease, bx + QPoint(0, -20), Qt.NoButton)
    assert v.visible_scene_rect().center().y() < after.y()
    sd.grab().save(str(OUT / "section_overview.png"))
    sd.overview.setChecked(False)
    assert not m.isVisible()
    sd.overview.setChecked(True)
    # wheel: Alt zooms both, Shift scrolls sideways
    t0 = v.transform()

    def wheel(mods, dy, horiz=False):
        pos = QPointF(v.viewport().width() / 2, v.viewport().height() / 2)
        ev = QWheelEvent(pos, QPointF(v.viewport().mapToGlobal(pos.toPoint())), QPoint(0, 0),
                         QPoint(dy, 0) if horiz else QPoint(0, dy), Qt.NoButton, mods, Qt.NoScrollPhase, False)
        v.wheelEvent(ev)
    wheel(Qt.AltModifier, 120, horiz=True)        # Qt sends Alt+wheel sideways
    t1 = v.transform()
    assert t1.m11() > t0.m11() * 1.2 and t1.m22() > t0.m22() * 1.2, (t0.m11(), t1.m11())
    wheel(Qt.ControlModifier, 120)
    assert abs(v.transform().m11() - t1.m11()) < 1e-9 and v.transform().m22() > t1.m22()
    h0 = v.horizontalScrollBar().value()
    v.horizontalScrollBar().setValue(v.horizontalScrollBar().maximum() // 2)
    h0 = v.horizontalScrollBar().value()
    wheel(Qt.ShiftModifier, -120)
    assert v.horizontalScrollBar().value() != h0
    # roll up and back
    tb.b_min.click()
    assert sd.rolled and not sd.widget().isVisible()
    tb.b_min.click()
    assert not sd.rolled and sd.widget().isVisible()
    # full screen and back
    tb.b_full.click()
    app.processEvents()
    assert sd.isFullScreen() and sd.isFloating()
    sd.toggle_full_screen()
    app.processEvents()
    assert not sd.isFullScreen() and not sd.isFloating(), (sd.isFullScreen(), sd.isFloating())
    # float as a real window (system minimize / maximize / close), then dock back
    tb.b_float.click()
    app.processEvents()
    assert sd.isFloating() and sd.windowFlags() & Qt.WindowMinimizeButtonHint and sd.b_dock.isVisible()
    sd.b_dock.click()
    app.processEvents()
    assert not sd.isFloating() and sd.titleBarWidget() is sd.title
    # help
    from welltops.viewdock import show_help
    d = show_help(sd)
    app.processEvents()
    d.grab().save(str(OUT / "help.png"))
    d.close()
    mw.grab().save(str(OUT / "docked.png"))
    sd.grab().save(str(OUT / "docked_sd.png"))

def t_regedit():
    """Open the registration editor on a log with picks, drag a tie, shift the
    depths, save to a test folder (never beside the real files) and check the
    index, the picks and a rebuild."""
    from qgis.PyQt.QtCore import QPoint, Qt
    from qgis.PyQt.QtTest import QTest
    pl = S["pl"]
    a10, top = SECTION[3], "Hutchinson Salt Member"
    p0 = pl.picks[(a10, top)]
    dlg = pl.edit_registration(a10, p0.md)
    assert dlg is not None and dlg.cal.sections, "no registration"
    assert dlg.view.item.levels, dlg.status.text()
    assert dlg.n_picks >= 1, dlg.n_picks
    dlg.resize(1250, 900)
    app.processEvents()
    dlg.view.fit_section()
    app.processEvents()
    dlg.grab().save(str(OUT / "regedit.png"))
    v = dlg.view
    s = v.section()
    assert s is not None and len(s.points) >= 2
    # drag the first tie down 40 screen px
    j = 0
    row0 = s.points[j][1]
    v.show_row(row0)
    app.processEvents()
    pos = QPoint(int(v.vx(s.left) + 30), int(v.vy(row0)))
    from qgis.PyQt.QtCore import QEvent, QPointF
    from qgis.PyQt.QtGui import QMouseEvent
    from qgis.PyQt.QtWidgets import QApplication

    def send(kind, pt, buttons):
        ev = QMouseEvent(kind, QPointF(pt), QPointF(v.viewport().mapToGlobal(pt)), Qt.LeftButton, buttons,
                         Qt.NoModifier)
        QApplication.sendEvent(v.viewport(), ev)
    send(QEvent.MouseButtonPress, pos, Qt.LeftButton)
    for k in range(1, 5):
        send(QEvent.MouseMove, pos + QPoint(0, 10 * k), Qt.LeftButton)
    send(QEvent.MouseButtonRelease, pos + QPoint(0, 40), Qt.NoButton)
    moved = s.points[j][1] - row0
    assert abs(moved - 40 / v.sy()) < 2 / v.sy() + 1, (moved, 40 / v.sy())
    dlg.do_undo()
    assert abs(v.section().points[j][1] - row0) < 1e-6
    # bulk shift +10 ft and save
    s = v.section()
    md_before = p0.md
    dlg.shift.setValue(10.0)
    dlg.shift_depths()
    dlg.save_folder = str(OUT / "reg")
    os.makedirs(dlg.save_folder, exist_ok=True)
    assert dlg.save(), dlg.status.text()
    lic = OUT / "reg" / (dlg.cal.stem + ".lic")
    assert lic.exists() and (OUT / "reg" / (dlg.cal.stem + ".dra")).exists()
    assert "Created by Well Tops" in lic.read_text(encoding="cp1252")
    p1 = pl.picks[(a10, top)]
    assert abs(p1.md - md_before - 10.0) < 0.2, (md_before, p1.md)
    im = next(x for x in pl.index.logs_for(a10) if os.path.normcase(x.path) == os.path.normcase(pl.wells[a10].log_image))
    assert os.path.normcase(im.source) == os.path.normcase(str(lic)), im.source
    dlg.grab().save(str(OUT / "regedit_saved.png"))
    pl.sdock.grab().save(str(OUT / "section_after_reg.png"))
    dlg.reject()
    app.processEvents()
    assert not dlg.isVisible()
    # a rebuild keeps the edit (registry of edited files)
    pl.rebuild_index()
    im = next(x for x in pl.index.logs_for(a10) if os.path.normcase(x.path) == os.path.normcase(pl.wells[a10].log_image))
    assert os.path.normcase(im.source) == os.path.normcase(str(lic)), im.source
    print(f"     pick {top} {md_before:.1f} -> {p1.md:.1f} ft after +10 ft shift")


def t_las():
    """LAS files: index (a copy of the Finney LAS in the test folder), columns with
    GR beside the raster, LAS only, display dialog and user aliases."""
    import shutil
    pl = S["pl"]
    src = Path("D:/KS/LAS")
    dst = OUT / "las"
    dst.mkdir(exist_ok=True)
    n = 0
    for f in src.iterdir():
        if f.name.startswith("15055") and f.suffix.lower() == ".las":
            if not (dst / f.name).exists():
                shutil.copy2(f, dst / f.name)
            n += 1
    assert n > 100, n
    pl.dock.folders.addItem(str(dst))
    pl.rebuild_index()
    assert pl.index.stats["las"] >= n - 2, pl.index.stats
    a10 = SECTION[0]
    assert pl.index.has_las(a10) and pl.index.has_raster(a10)
    pl._restore_section(SECTION)
    sd = pl.sdock
    sd.logs_mode.setCurrentIndex(sd.logs_mode.findData("both"))
    pl.refresh_columns()
    c = pl.view.column(a10)
    assert c.las_key and c.las is not None and c.has_raster, (c.las_key, c.las_note)
    fams = [st.curve for row in c.las_tracks for st, _ in row]
    assert "GR" in fams, (fams, c.las_note)
    gr = c.las.curves[c.las_tracks[0][0][1]]
    import numpy as np
    assert np.isfinite(gr).sum() > 100
    assert c.md_top <= min(c.r_top, c.las.depth[0] + 1) and c.md_bottom >= c.r_bottom
    pl.zoom_to_active()
    app.processEvents()
    sd.grab().save(str(OUT / "section_las_both.png"))
    sd.logs_mode.setCurrentIndex(sd.logs_mode.findData("las"))
    c = pl.view.column(a10)
    assert not c.has_raster and c.las is not None
    sd.grab().save(str(OUT / "section_las_only.png"))
    sd.logs_mode.setCurrentIndex(sd.logs_mode.findData("both"))
    # picking on the LAS part of the column works (md range is the union)
    assert pl.view.column(a10).md_bottom >= c.las.depth[-1] - 1
    # display dialog: add resistivity, a user alias, save
    dlg = pl.las_display_dialog(run=False)
    from welltops.core import lasdisplay
    dlg._add(lasdisplay.PRESETS["RESD"])
    dlg._add_alias("XGRX", "", "GR", "yours")
    dlg.resize(900, 520)
    app.processEvents()
    dlg.grab().save(str(OUT / "las_dialog.png"))
    dlg.accept()
    assert pl.aliases.family("XGRX") == "GR"
    assert any(x.curve == "RESD" for x in pl.las_styles())
    assert os.path.exists(os.path.join(wp.cache_dir(), "las_aliases.csv"))
    # a LAS-only well can go in a section
    only = sorted(set(pl.index.las_by_api) - set(pl.index.by_api))
    assert only, "no LAS-only wells"
    print(f"     {pl.index.stats['las']} LAS, curves {fams}, {len(only)} LAS-only wells")


def t_status():
    pl = S["pl"]
    a10 = SECTION[1]
    pl.set_status(a10, "")
    pl.toggle_checked(a10)
    assert pl.wells[a10].status == "checked" and pl.wells[a10].status_by == "test"
    assert pl.store.wells()[a10].status == "checked"
    assert pl.view.column(a10).status == "checked"
    pl.view.statusKey.emit(a10)                     # C again: back to not checked
    assert pl.wells[a10].status == ""
    pl.set_status(a10, "skip")
    # the first pick on a not-checked well marks it in progress
    a2 = SECTION[2]
    pl.set_status(a2, "")
    pl.dock.tops.selectRow(0)
    top = pl.active_top()
    old = pl.picks.get((a2, top))
    c = pl.view.column(a2)
    pl.pick_at(a2, (c.md_top + c.md_bottom) / 2)
    assert pl.wells[a2].status == "in progress", pl.wells[a2].status
    if old is not None:
        pl.pick_at(a2, old.md)
    lyr = pl.wells_with_logs_layer()
    got = {f["api10"]: (f["status"], f["data"]) for f in lyr.getFeatures()}
    assert got[a10][0] == "skip" and got[a2][0] == "in progress", (got[a10], got[a2])
    assert {d for _, d in got.values()} >= {"raster", "both", "las"}, {d for _, d in got.values()}
    pl.set_status(a10, "checked")                   # updates the layer in place
    got = {f["api10"]: f["status"] for f in lyr.getFeatures()}
    assert got[a10] == "checked"
    assert lyr.renderer().type() == "categorizedSymbol"
    iface.mapCanvas().setLayers([lyr, S["wells"]])
    from collections import Counter
    print("     wells with logs by data:", dict(Counter(d for _, d in
                                                       {f["api10"]: (0, f["data"]) for f in lyr.getFeatures()}.values())))


def t_zone():
    from welltops.core.zone import judge
    assert judge({"A": (1000, "estimate", 10)}, [(200, 800)], 100)[0] == "out"
    assert judge({"A": (1000, "estimate", 10)}, [(200, 950)], 100)[0] == "in"
    assert judge({"A": (1000, "pick", 0), "B": (3000, "estimate", 0)}, [(500, 1500)], 100)[0] == "partial"
    pl = S["pl"]
    top = "Hutchinson Salt Member"
    pl.dock.set_zone_tops([top])
    assert pl.dock.zone_tops() == [top]
    pl.refresh_columns(keep_view=True)
    zs = {c.api10: (c.zone, c.zone_note) for c in pl.view.columns}
    assert all(z in ("in", "partial", "out", "unknown") for z, _ in zs.values()), zs
    assert any(c.expected or pl.picks.get((c.api10, top)) for c in pl.view.columns)
    lyr = pl.wells_with_logs_layer()
    zc = {}
    for f in lyr.getFeatures():
        zc[f["zone"]] = zc.get(f["zone"], 0) + 1
    assert zc.get("in", 0) > 10 and sum(zc.values()) == lyr.featureCount(), zc
    print("     wells with logs by zone:", zc)
    pl.sdock.grab().save(str(OUT / "section_zone.png"))


def t_box():
    """Box -> section projected onto the long axis."""
    from qgis.core import QgsCoordinateTransform, QgsPointXY, QgsRectangle
    pl = S["pl"]
    ccrs = iface.mapCanvas().mapSettings().destinationCrs()
    ct = QgsCoordinateTransform(pl.store_crs, ccrs, prj)
    pts = [ct.transform(QgsPointXY(pl.wells[a].x, pl.wells[a].y)) for a in SECTION]
    r = QgsRectangle(min(p.x() for p in pts), min(p.y() for p in pts), max(p.x() for p in pts),
                     max(p.y() for p in pts))
    r.grow(max(r.width(), r.height()) * 0.02)
    n = pl.section_from_box(r, ask=False)
    assert n >= len(SECTION), (n, pl.section)
    assert set(SECTION) <= set(pl.section)
    al = [pl._along(pl.wells[a]) for a in pl.section]
    assert al == sorted(al)
    cols = pl.view.columns
    assert [c.api10 for c in cols] == pl.section
    assert len(pl.overlay.ticks.asGeometry().asGeometryCollection() or []) >= 0
    pl.dock.saved.setCurrentText("Box test")
    pl.save_section()
    line = pl.section_line
    pl.clear_section()
    assert pl.section_line is None
    pl.dock.saved.setCurrentText("Box test")
    pl.load_section()
    assert pl.section_line is not None and abs(pl.section_line[0][0] - line[0][0]) < 0.01
    pl.sdock.grab().save(str(OUT / "section_box.png"))
    print(f"     {n} wells in the box, line {line}")
    pl.dock.saved.setCurrentText("Finney W-E")
    pl.load_section()
    assert pl.section == SECTION and pl.section_line is None


def t_regedit_more():
    """The last section's bottom can be dragged (FOOTERTOP); problems are links."""
    from qgis.PyQt.QtCore import QEvent, QPoint, QPointF, Qt
    from qgis.PyQt.QtGui import QMouseEvent
    from qgis.PyQt.QtWidgets import QApplication
    from welltops.core import calibedit as ce
    pl = S["pl"]
    a10 = SECTION[3]
    dlg = pl.edit_registration(a10, pl.picks[(a10, "Hutchinson Salt Member")].md)
    dlg.resize(1250, 900)
    app.processEvents()
    v = dlg.view
    last = len(dlg.cal.sections) - 1
    v.sel = last
    s = dlg.cal.sections[last]
    v.fit_section(last)
    v.show_row(s.bottom)
    app.processEvents()
    B = s.bottom
    hit = v._hit(QPoint(int(v.vx((s.left + (s.right or dlg.cal.width)) / 2)), int(v.vy(B))))
    assert hit and hit[0] == "edge" and hit[2] == "bottom", hit

    def send(kind, pt, buttons):
        QApplication.sendEvent(v.viewport(), QMouseEvent(kind, QPointF(pt), QPointF(v.viewport().mapToGlobal(pt)),
                                                         Qt.LeftButton, buttons, Qt.NoModifier))
    # drag the bottom up, but stay below the deepest tie point (screen px per row depend on the display)
    deep = max((r for _, r in s.points), default=s.top)
    assert B - deep > 8, (B, deep)
    target = deep + (B - deep) // 2
    x = int(v.vx((s.left + (s.right or dlg.cal.width)) / 2))
    pos = QPoint(x, int(v.vy(B)))
    end = QPoint(x, int(v.vy(target)))
    assert end.y() < pos.y() - 3, (pos, end)
    send(QEvent.MouseButtonPress, pos, Qt.LeftButton)
    for k in range(1, 5):
        send(QEvent.MouseMove, pos + (end - pos) * k / 4, Qt.LeftButton)
    send(QEvent.MouseButtonRelease, end, Qt.NoButton)
    s = dlg.cal.sections[last]
    assert s.footer is not None and s.bottom < B, (s.footer, s.bottom, B)
    txt = ce.lic_text(dlg.cal)
    assert f"FOOTERTOP, {s.footer}" in txt
    dlg.save_folder = str(OUT / "reg2")
    os.makedirs(dlg.save_folder, exist_ok=True)
    assert dlg.save_and_close() and not dlg.isVisible()        # Save closes the editor
    dlg.show()
    app.processEvents()
    back = ce.read_lic_edit(str(OUT / "reg2" / (dlg.cal.stem + ".lic")), dlg.cal.image_path, dlg.cal.width,
                            dlg.cal.height, dlg.cal.dpi)
    assert back.sections[last].bottom == s.bottom, (back.sections[last].bottom, s.bottom)
    # a problem: tie depths reversed in section 1 -> a link that zooms there
    s0 = dlg.cal.sections[0]
    if len(s0.points) >= 2:
        s0.points[-1][0] = s0.points[0][0] - 50
        dlg._refresh()
        txt = dlg.status.text()
        assert "<a href='0:" in txt, txt
        href = txt.split("<a href='")[1].split("'")[0]
        v.sel = last
        dlg.status.linkActivated.emit(href)
        assert v.sel == 0
        row = float(href.split(":")[1])
        cy = v.mapToScene(v.viewport().rect().center()).y()
        assert abs(cy - row) < v.viewport().height() / v.sy(), (cy, row)
        dlg.grab().save(str(OUT / "regedit_problem.png"))
        dlg.do_undo() if hasattr(dlg, "do_undo") else None
    dlg.dirty = False
    dlg.reject()


def t_keys_refs():
    """Tab cycles tops; the LAS display button opens its dialog; two reference files."""
    from qgis.PyQt.QtCore import QEvent, Qt
    from qgis.PyQt.QtGui import QKeyEvent
    from qgis.PyQt.QtWidgets import QApplication
    import welltops.lasdialog as ld
    pl = S["pl"]
    v = pl.view
    names = [d.name for d in pl.defs]
    assert len(names) >= 2, names
    pl.set_active(names[0])
    v.setFocus()
    QApplication.sendEvent(v, QKeyEvent(QEvent.KeyPress, Qt.Key_Tab, Qt.NoModifier))
    assert pl.active_top() == names[1], (pl.active_top(), names)
    QApplication.sendEvent(v, QKeyEvent(QEvent.KeyPress, Qt.Key_Backtab, Qt.ShiftModifier))
    assert pl.active_top() == names[0]
    pl.set_active(names[-1])
    QApplication.sendEvent(v, QKeyEvent(QEvent.KeyPress, Qt.Key_Tab, Qt.NoModifier))
    assert pl.active_top() == names[0]                          # wraps around
    # number keys: 2 picks the 2nd top; 0 is the 10th (nothing if there are fewer)
    QApplication.sendEvent(v, QKeyEvent(QEvent.KeyPress, Qt.Key_2, Qt.NoModifier, "2"))
    assert pl.active_top() == names[1], pl.active_top()
    QApplication.sendEvent(v, QKeyEvent(QEvent.KeyPress, Qt.Key_0, Qt.NoModifier, "0"))
    assert pl.active_top() == (names[9] if len(names) >= 10 else names[1]), pl.active_top()
    so = QKeyEvent(QEvent.ShortcutOverride, Qt.Key_0, Qt.NoModifier, "0")
    QApplication.sendEvent(v, so)
    assert so.isAccepted()
    from qgis.PyQt.QtWidgets import QShortcut
    keys = {s.key().toString(): s for s in pl.sdock.findChildren(QShortcut)}
    assert all(k in keys for k in "1234567890"), sorted(keys)
    assert keys["1"].context() == Qt.WidgetWithChildrenShortcut
    keys["1"].activated.emit()                                  # e.g. focus on the Top box
    assert pl.active_top() == names[0]
    assert pl.dock.tops.item(0, 0).text() == "1"
    # reference ticks are labelled with the top's name
    from qgis.PyQt.QtWidgets import QGraphicsSimpleTextItem
    pl._refs_changed()
    labels = [it.text() for it in v._top_items if isinstance(it, QGraphicsSimpleTextItem)]
    refl = [t for t in labels if t.endswith(" (ref)")]
    assert "ref" not in labels and all(len(t) > 6 for t in refl), labels
    print("    ref labels:", len(refl), refl[:3])
    # WASD scrolls the section
    pl.zoom_to_active()
    v.scale(3.0, 3.0)
    app.processEvents()
    h0, v0 = v.horizontalScrollBar().value(), v.verticalScrollBar().value()
    QApplication.sendEvent(v, QKeyEvent(QEvent.KeyPress, Qt.Key_S, Qt.NoModifier, "s"))
    QApplication.sendEvent(v, QKeyEvent(QEvent.KeyPress, Qt.Key_D, Qt.NoModifier, "d"))
    assert v.verticalScrollBar().value() > v0 and v.horizontalScrollBar().value() > h0, (
        v0, v.verticalScrollBar().value(), h0, v.horizontalScrollBar().value())
    QApplication.sendEvent(v, QKeyEvent(QEvent.KeyPress, Qt.Key_W, Qt.NoModifier, "w"))
    QApplication.sendEvent(v, QKeyEvent(QEvent.KeyPress, Qt.Key_A, Qt.NoModifier, "a"))
    assert abs(v.verticalScrollBar().value() - v0) <= 1 and abs(v.horizontalScrollBar().value() - h0) <= 1
    so = QKeyEvent(QEvent.ShortcutOverride, Qt.Key_W, Qt.NoModifier, "w")
    QApplication.sendEvent(v, so)
    assert so.isAccepted()
    opened = []
    old = ld.LasDisplayDialog.exec_
    ld.LasDisplayDialog.exec_ = lambda self: opened.append(self) or 0
    try:
        pl.sdock.b_las.click()
    finally:
        ld.LasDisplayDialog.exec_ = old
    assert opened, "LAS display button opened nothing"
    # a second reference file, used together with the KGS one
    f2 = OUT / "my_tops.csv"
    f2.write_text("API,Formation,Depth\n" + f"{SECTION[0]},Test Marker,2500.0\n", encoding="utf-8")
    n1 = len(pl.ref)
    pl.add_reftops(str(f2))
    assert pl.dock.ref_list() == [os.path.normpath(REF), os.path.normpath(str(f2))], pl.dock.ref_list()
    assert len(pl.ref) == n1 + 1, (len(pl.ref), n1)
    rows = pl.ref.for_well(SECTION[0], ["Test Marker"])
    assert rows == [("Test Marker", 2500.0, "my_tops.csv")], rows
    pl.dock.reftops.item(1).setSelected(True)
    pl._del_ref()
    assert len(pl.ref) == n1 and pl.dock.ref_list() == [os.path.normpath(REF)]


def t_ref_formats():
    """Tops tables in other layouts: one row per well (CSV) and GeoPackage layers, with the
    column dialog, a row filter, double-click editing and an unreadable source."""
    import sqlite3
    from welltops import refdialog
    from welltops.core import reftops as R
    pl = S["pl"]
    a0, a1 = SECTION[0], SECTION[1]
    # one row per well, no formation column; confidence filter
    f = OUT / "salt_picks.csv"
    f.write_text("API,WELL_NAME,confidence,top_md,base_md\n"
                 f"{a0},A 1,high,1500.5,1900\n{a1},B 2,low,1600,\n", encoding="utf-8")
    d = refdialog.TopsSourceDialog(str(f))
    assert d.columns() == dict(api="API", name="", md="top_md", base="base_md", source=""), d.columns()
    assert d.fixed.isEnabled() and d.fixed.text() == "salt_picks" and d.ok_button.isEnabled()
    d.fixed.setText("Hutchinson Salt")
    d.where.setCurrentText("confidence")
    assert "high (1)" in d.seen.text(), d.seen.text()
    d.keep.setText("high, medium")
    srcs = d.sources()
    assert len(srcs) == 1 and "fixed=Hutchinson%20Salt" in srcs[0] and "in=high,medium" in srcs[0], srcs
    # a GeoPackage-like table with two layers (plain SQLite tables + gpkg_contents)
    g = OUT / "tops_layers.gpkg"
    if g.exists():
        g.unlink()
    con = sqlite3.connect(g)
    con.execute("CREATE TABLE gpkg_contents (table_name TEXT, data_type TEXT)")
    for t, unit, md in (("public_tops_sc", "SC", 700.0), ("public_tops_hut", "HUT", 1480.0)):
        con.execute(f"CREATE TABLE {t} (fid INTEGER PRIMARY KEY, geom BLOB, api10 TEXT, unit TEXT, top REAL, base REAL)")
        con.execute(f"INSERT INTO {t} (api10, unit, top, base) VALUES (?, ?, ?, NULL)", (a0, unit, md))
        con.execute("INSERT INTO gpkg_contents VALUES (?, 'features')", (t,))
    con.commit()
    con.close()
    d = refdialog.TopsSourceDialog(str(g))
    assert d.layer_names == ["public_tops_hut", "public_tops_sc"], d.layer_names
    assert d.columns()["name"] == "unit" and d.columns()["md"] == "top" and "geom" not in d.head
    for i in range(d.layers.count()):
        d.layers.item(i).setSelected(True)
    gsrcs = d.sources()
    assert len(gsrcs) == 2 and all("layer=public_tops_" in s for s in gsrcs), gsrcs
    # add them through the + button, the dialog answered by the code above
    old_files, old_ask = wp.QFileDialog.getOpenFileNames, refdialog.ask_sources
    answers = {os.path.normpath(str(f)): srcs, os.path.normpath(str(g)): gsrcs}
    wp.QFileDialog.getOpenFileNames = staticmethod(lambda *a, **k: ([str(f), str(g)], ""))
    refdialog.ask_sources = lambda src, parent=None: answers[R.parse_source(src)[0]]
    try:
        n0 = len(pl.dock.ref_list())
        pl._add_ref()
    finally:
        wp.QFileDialog.getOpenFileNames = old_files
    assert len(pl.dock.ref_list()) == n0 + 3, pl.dock.ref_list()
    assert pl.ref.for_well(a0, ["Hutchinson Salt", "Hutchinson Salt base"]) == [
        ("Hutchinson Salt", 1500.5, "salt_picks.csv (as Hutchinson Salt) [confidence in high,medium]"),
        ("Hutchinson Salt base", 1900.0, "salt_picks.csv (as Hutchinson Salt) [confidence in high,medium]")], \
        pl.ref.for_well(a0, ["Hutchinson Salt", "Hutchinson Salt base"])
    assert not pl.ref.for_well(a1, ["Hutchinson Salt"]), "low-confidence row was not filtered"
    assert [r[1] for r in pl.ref.for_well(a0, ["HUT", "SC"])] in ([1480.0, 700.0], [700.0, 1480.0])
    assert pl.dock.reftops.item(n0 + 1).text() == "tops_layers.gpkg : public_tops_hut"
    # double-click: rename the CSV pick
    it = pl.dock.reftops.item(n0)
    refdialog.ask_sources = lambda src, parent=None: [src.replace("Hutchinson%20Salt", "Salt%20top")]
    try:
        pl._edit_ref(it)
    finally:
        refdialog.ask_sources = old_ask
    assert pl.ref.for_well(a0, ["Salt top"]) and not pl.ref.for_well(a0, ["Hutchinson Salt"])
    assert pl.dock.reftops.item(n0).data(Qt.UserRole).count("Salt%20top") == 1
    # saved and restored with the project settings
    assert any("layer=public_tops_sc" in s for s in pl.dock.ref_list())
    # a source with a column that isn't there: the others still load, the bad one is named
    n_ok = len(pl.ref)
    pl.add_reftops(str(f), api="API", md="no_such_column")
    assert len(pl.ref) == n_ok and "can't read" in pl.dock.ref_label.text(), pl.dock.ref_label.text()
    for i in reversed(range(n0, pl.dock.reftops.count())):
        pl.dock.reftops.takeItem(i)
    pl.load_reftops()
    assert pl.dock.ref_list() == [os.path.normpath(REF)]


def t_3dep():
    from welltops.core import elevation
    from welltops.core.elevation import ground_ft
    elevation._cache.clear()                     # really ask the service (through QGIS network)
    w = S["pl"].wells[SECTION[0]]
    v = ground_ft([(w.lon, w.lat)], use_py3dep=False)[0]
    print(f"     3DEP ground {v:.1f} ft vs KB {w.kb} {w.kb_ref}")
    assert v is not None and 2000 < v < w.kb + 50


for name, fn in [("setup", t_setup), ("store", t_store), ("wells", t_wells), ("picks", t_picks),
                 ("section save/load", t_section_save), ("screenshots", t_screens),
                 ("wells with logs", t_with_logs), ("window", t_window), ("registration editor", t_regedit), ("registration footer + links", t_regedit_more),
                 ("reference tops formats", t_ref_formats),
                 ("las", t_las), ("status", t_status), ("zone", t_zone), ("box section", t_box), ("tab, LAS button, 2 reference files", t_keys_refs),
                 ("3dep", t_3dep)]:
    check(name, fn)
    if not results[-1][1] and name in ("setup", "store", "wells"):
        break

print(f"\n{sum(r[1] for r in results)}/{len(results)} passed; output in {OUT}")
for r in results:
    if not r[1]:
        print("  FAILED:", r[0], r[2])
S["pl"].unload() if "pl" in S else None
app.exitQgis()
