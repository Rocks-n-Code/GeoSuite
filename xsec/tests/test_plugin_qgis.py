"""Integration test of the QGIS plugin, headless. Run with QGIS's Python:

    set QT_QPA_PLATFORM=offscreen
    "C:\\Program Files\\QGIS 3.36.2\\bin\\python-qgis.bat" tests\\test_plugin_qgis.py [outdir]

Builds the salt-dome demo, samples sections through the runner, exports a
GeoPackage, runs every Processing algorithm, then opens the plugin GUI on a
mocked iface and saves screenshots of the docks to `outdir`.
"""
import os
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "plugins"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsProject,  # noqa: E402
                       QgsRasterLayer, QgsVectorLayer)

app = QgsApplication([], True)
app.initQgis()
for p in (Path(QgsApplication.prefixPath()) / "python" / "plugins",
          Path(sys.prefix).parent / "qgis" / "python" / "plugins"):
    if p.exists():
        sys.path.append(str(p))
import processing  # noqa: E402
from processing.core.Processing import Processing  # noqa: E402

Processing.initialize()

import numpy as np  # noqa: E402
import xsec_sections  # noqa: E402,F401
from xsec_sections import qgis_io as qio  # noqa: E402
from xsec_sections import runner  # noqa: E402
from xsec_sections.config import InputItem, SectionConfig  # noqa: E402
from xsec_sections.processing_provider.provider import XsecProvider  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402

provider = XsecProvider()
QgsApplication.processingRegistry().addProvider(provider)

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="xsec_qgis_"))
OUT.mkdir(parents=True, exist_ok=True)
DEMO = OUT / "demo"
results = []


def check(name, fn):
    try:
        fn()
        results.append((name, True, ""))
        print("ok  ", name, flush=True)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        results.append((name, False, str(e)))
        print("FAIL", name, e, flush=True)


state = {}


def t_demo():
    r = processing.run("xsec:demodata", {"FOLDER": str(DEMO), "LOAD": False})
    assert Path(r["GPKG"]).exists() and Path(r["STL"]).exists()
    prj = QgsProject.instance()
    prj.setCrs(QgsCoordinateReferenceSystem("EPSG:26915"))
    lay = {}
    for tif in sorted(DEMO.glob("*.tif")):
        l = QgsRasterLayer(str(tif), tif.stem.replace("_202601", ""))
        assert l.isValid(), tif
        prj.addMapLayer(l)
        lay[l.name()] = l
    for name in ("top_of_salt", "caprock_top", "cavern_1_sonar", "section_lines", "wells"):
        l = QgsVectorLayer(f"{r['GPKG']}|layername={name}", name, "ogr")
        assert l.isValid(), name
        prj.addMapLayer(l)
        lay[name] = l
    assert lay["top_of_salt"].featureCount() == 120000
    state.update(lay=lay, stl=r["STL"], gpkg=r["GPKG"])


def demo_config():
    lay = state["lay"]
    cfg = SectionConfig(line_source="layer", line_layer_id=lay["section_lines"].id(), name_field="name",
                        step=50, slab=60, zunits="ft", ve=1,
                        wells_layer_id=lay["wells"].id(), wells_name_field="name",
                        wells_top_field="top", wells_base_field="base", wells_max_offset=300)
    add = cfg.items.append
    add(InputItem("raster", "dem", lay["dem_ft"].id(), role="line", color="#2ca02c"))
    for n, c in zip(["Pliocene", "Miocene_A", "Miocene_B", "Oligocene", "Eocene"],
                    ["#e6c27a", "#9ecae1", "#fdae6b", "#a1d99b", "#bcbddc"]):
        add(InputItem("raster", n, lay[n].id(), role="horizon", color=c))
    add(InputItem("points", "Salt", lay["top_of_salt"].id(), role="body", close_base=True, cuts=True,
                  color="#d62790", fill_alpha=0.25))
    add(InputItem("points", "Caprock", lay["caprock_top"].id(), role="surface", trace_stat="max",
                  color="#8c564b"))
    add(InputItem("points", "Cavern 1 sonar", lay["cavern_1_sonar"].id(), role="body", slab=25,
                  color="#1f4e8c", fill_alpha=0.6))
    add(InputItem("mesh", "Cavern 2 STL", path=state["stl"], role="cut", color="#08306b", fill_alpha=0.6))
    return cfg


def t_runner():
    cfg = demo_config()
    res = runner.build(cfg)
    assert [s.name for s in res.sections] == ["A", "B"], [s.name for s in res.sections]
    assert abs(res.k - 3.28084) < 1e-4
    A = res.sections[0]
    print("     ", runner.summary(A))
    salt = next(c for c in A.clouds if c.name == "Salt")
    assert len(salt.outlines) == 1
    son = next(c for c in A.clouds if c.name == "Cavern 1 sonar")
    assert len(son.outlines) == 1
    assert A.meshes[0].closed == [True]
    # the salt cuts the deep horizons near the dome centre (d ~ 8500 m) ...
    mid = np.abs(A.dist - 8500) < 500
    assert A.cut_mask["Oligocene"][mid].all() and not A.cut_mask["Oligocene"][A.dist < 3000].any()
    from xsec_sections.xsec_engine import contact_rows, unit_rows
    olig = [c for c in contact_rows(A) if c["surface"] == "Oligocene"]
    assert len(olig) >= 2 and all(c["d1"] <= 7050 or c["d0"] >= 9950 for c in olig), \
        [(c["d0"], c["d1"]) for c in olig]
    # ... and no unit overlaps the salt
    from shapely import Polygon
    salt = Polygon(next(c for c in A.clouds if c.name == "Salt").outlines[0])
    for u in unit_rows(A, exclude=("dem",)):
        assert Polygon(u["sec_ring"], u.get("sec_holes")).intersection(salt).area < 1e-3 * salt.area, u["unit"]
    assert len(res.wells) == 3
    # relief exaggeration of the DEM: range x10, the middle of the range stays put
    import copy
    c2 = copy.deepcopy(cfg)
    dem = next(it for it in c2.items if it.name == "dem")
    dem.relief = 10.0
    A2 = runner.build(c2, only="A").sections[0]
    z0, z1 = A.z["dem"], A2.z["dem"]
    assert abs(np.nanmax(z1) - np.nanmin(z1) - 10 * (np.nanmax(z0) - np.nanmin(z0))) < 1e-6
    assert abs((np.nanmax(z1) + np.nanmin(z1)) - (np.nanmax(z0) + np.nanmin(z0))) < 1e-6
    assert A2.relief["dem"][0] == 10.0
    dem.relief_about = 0.0
    A3 = runner.build(c2, only="A").sections[0]
    assert np.allclose(A3.z["dem"], 10 * z0, equal_nan=True)
    # point-cloud relief: the caprock trace about 0 doubles
    cap = next(it for it in c2.items if it.name == "Caprock")
    cap.relief, cap.relief_about = 2.0, 0.0
    A4 = runner.build(c2, only="A").sections[0]
    c0 = next(c for c in A.clouds if c.name == "Caprock")
    c4 = next(c for c in A4.clouds if c.name == "Caprock")
    assert np.allclose(c4.z, 2 * c0.z)
    # mesh files carry no CRS: guessed from the project layers that cover them
    mesh_it = next(it for it in cfg.items if it.kind == "mesh")
    crs, box = runner.guess_mesh_crs(mesh_it.path)
    assert crs is not None and crs.authid() == "EPSG:26915", (crs, box)
    # a mesh in the wrong CRS is reported, not silently missing
    c5 = copy.deepcopy(cfg)
    next(it for it in c5.items if it.kind == "mesh").crs = "EPSG:3857"
    r5 = runner.build(c5, only="A")
    assert any("check its CRS" in m for m in r5.messages), r5.messages
    state["res"], state["cfg"] = res, cfg
    from matplotlib.figure import Figure
    for s in res.sections:
        fig = Figure(figsize=(16, 7))
        runner.plot(res, s, fig.add_subplot(111), cfg)
        fig.savefig(OUT / f"runner_{s.name}.png", dpi=80, bbox_inches="tight")


def t_export():
    res, cfg = state["res"], state["cfg"]
    tables, specs = runner.export_tables(res, cfg)
    mem = qio.feature_layers_to_memory(tables, specs, res.crs)
    p = str(OUT / "export.gpkg")
    uris = qio.write_gpkg(mem, p)
    for name in ("contacts", "units", "bodies", "traces", "cloud_points", "section_units"):
        assert name in uris, name
    u = QgsVectorLayer(uris["units"], "u", "ogr")
    assert u.isValid() and u.featureCount() > 5
    from qgis.core import QgsWkbTypes
    assert QgsWkbTypes.hasZ(u.wkbType())
    b = QgsVectorLayer(uris["bodies"], "b", "ogr")
    kinds = sorted({f["kind"] for f in b.getFeatures()})
    assert kinds == ["cloud_outline", "mesh_cut"], kinds
    su = QgsVectorLayer(uris["section_units"], "su", "ogr")
    assert su.featureCount() == u.featureCount()
    del u, b, su
    # overwriting works while nothing has the file open; refused while it is in the project
    uris = qio.write_gpkg(mem, p)
    lyr = QgsVectorLayer(uris["units"], "loaded_units", "ogr")
    QgsProject.instance().addMapLayer(lyr)
    try:
        qio.write_gpkg(mem, p)
        raise AssertionError("overwrote a GeoPackage that is open in the project")
    except IOError as e:
        assert "open in the project" in str(e)
    QgsProject.instance().removeMapLayer(lyr.id())
    assert qio.safe_name("A/A'") == "A_A'" and qio.safe_name(" : ") == "section"
    # duplicate / empty line names become unique
    sq = [(0, 0), (1000, 0)]
    r = runner.build(cfg, lines=[("X", sq), ("X", sq), (None, sq)], crs=res.crs)
    assert [x.name for x in r.sections] == ["X", "X_2", "A"], [x.name for x in r.sections]


def t_processing_sections():
    lay = state["lay"]
    out = str(OUT / "proc.gpkg")
    figs = str(OUT / "proc_figs")
    r = processing.run("xsec:crosssections", {
        "LINES": lay["section_lines"], "NAME_FIELD": "name",
        "RASTERS": [lay[n] for n in ["Eocene", "Pliocene", "Miocene_B", "Miocene_A", "Oligocene"]],
        "RASTER_ORDER": 1, "LINE_RASTERS": [lay["dem_ft"]],
        "POINT_BODIES": [lay["top_of_salt"]], "POINT_SURFACES": [lay["caprock_top"]],
        "CLOSE_BASE": True, "BODIES_CUT_HORIZONS": True,
        "MESHES": [state["stl"]], "STEP": 50, "SLAB": 60, "VE": 2, "FIGURES": [1],
        "LOAD_LAYERS": False, "OUTPUT_GPKG": out, "OUTPUT_FOLDER": figs})
    assert Path(r["OUTPUT_GPKG"]).exists()
    assert sorted(os.listdir(figs)) == ["A.png", "B.png"], os.listdir(figs)
    c = QgsVectorLayer(f"{out}|layername=contacts", "c", "ogr")
    names = {f["surface"] for f in c.getFeatures()}
    assert {"Pliocene", "Eocene", "dem_ft"} <= names, names


def t_processing_slab_and_cut():
    lay = state["lay"]
    r = processing.run("xsec:slabpoints", {"INPUT": lay["cavern_1_sonar"], "LINES": lay["section_lines"],
                                           "NAME_FIELD": "name", "SLAB": 25, "OUTPUT": "memory:"})
    o = r["OUTPUT"]
    o = o if isinstance(o, QgsVectorLayer) else QgsProcessingUtils_map(o)
    assert o.featureCount() > 100
    assert {f["section"] for f in o.getFeatures()} == {"A"}
    r = processing.run("xsec:meshcut", {"MESH": state["stl"], "LINES": lay["section_lines"],
                                        "NAME_FIELD": "name", "OUTPUT": "memory:"})
    o = r["OUTPUT"]
    o = o if isinstance(o, QgsVectorLayer) else QgsProcessingUtils_map(o)
    feats = list(o.getFeatures())
    assert len(feats) == 1 and feats[0]["closed"] == 1 and feats[0]["area"] > 0


def QgsProcessingUtils_map(o):  # noqa: N802
    from qgis.core import QgsProcessingContext, QgsProcessingUtils
    return QgsProcessingUtils.mapLayerFromString(o, QgsProcessingContext())


def t_gui():
    from qgis.testing.mocked import get_iface
    from xsec_sections.plugin import XsecPlugin
    iface = get_iface()
    canvas = iface.mapCanvas()
    canvas.resize(900, 700)
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:26915"))
    canvas.setLayers([state["lay"][n] for n in ("section_lines", "wells", "top_of_salt", "Miocene_A")])
    canvas.setExtent(state["lay"]["Miocene_A"].extent())
    plugin = XsecPlugin(iface)
    plugin.initGui()
    plugin.toggle(True)
    d = plugin.dock
    d.set_config(demo_config())
    assert "EPSG:26915" in d.l_crs.text(), d.l_crs.text()
    names = lambda: [it.name for it in d.cfg.items]  # noqa: E731
    n0 = names()
    # several rows at once: to the bottom, up one, to the top, remove
    from qgis.PyQt.QtCore import QItemSelectionModel
    def select(rows):
        d.table.clearSelection()
        for r in rows:
            d.table.selectionModel().select(d.table.model().index(r, 1),
                                            QItemSelectionModel.Select | QItemSelectionModel.Rows)
    select([1, 2])
    d.move_to_end(top=False)
    assert names()[-2:] == n0[1:3] and d.selected_rows() == [len(n0) - 2, len(n0) - 1], names()
    d.move_item(-1)
    assert names()[-3:-1] == n0[1:3], names()
    d.move_to_end(top=True)
    assert names()[:2] == n0[1:3] and d.selected_rows() == [0, 1]
    select([0, 3])
    d.move_item(1)
    assert d.selected_rows() == [1, 4], d.selected_rows()
    d.remove_item()
    assert len(names()) == len(n0) - 2
    # layer picker: Layers-panel selection starts ticked; selected rows count when nothing is ticked
    from xsec_sections.dock import LayerPickDialog
    rl = [state["lay"][n] for n in ("Pliocene", "Miocene_A", "Oligocene")]
    pk = LayerPickDialog(rl, "t", d, preselect=[rl[1].id()])
    assert pk.chosen() == [rl[1].id()]
    pk._set_all(Qt.Unchecked)
    pk.list.item(0).setSelected(True)
    pk.list.item(2).setSelected(True)
    assert pk.chosen() == [rl[0].id(), rl[2].id()]
    pk._tick_selected()
    assert pk.chosen() == [rl[0].id(), rl[2].id()]
    # mesh CRS cell and relief through the settings dialog
    cfg = demo_config()
    d.set_config(cfg)
    r_mesh = next(i for i, it in enumerate(cfg.items) if it.kind == "mesh")
    assert d.table.cellWidget(r_mesh, 5).text() in ("set", "26915")
    from xsec_sections.dock import ItemDialog
    r_dem = next(i for i, it in enumerate(cfg.items) if it.name == "dem")
    dlg = ItemDialog(cfg.items[r_dem], d, cfg.items)
    dlg.relief.setValue(10)
    dlg.apply()
    assert cfg.items[r_dem].relief == 10 and cfg.items[r_dem].relief_about is None
    d.refresh_table()
    plugin.update_section()
    assert plugin.result is not None and len(plugin.result.sections) == 2
    plugin.view.resize(1300, 520)
    plugin.draw_current()
    # hover: the marker goes to the right place on the map
    sec = plugin.result.sections[0]
    plugin._hovered(sec, 1000.0, -3000.0)
    c = plugin.overlay.hover.center()
    assert abs(c.x() - sec.path.xy[0][0] - 1000.0) < 1e-6
    # switch to B and VE 5
    plugin.view.pick.setCurrentText("B")
    plugin._ve_changed(5.0)
    plugin.view.pick.setCurrentText("A")
    plugin._ve_changed(3.0)
    app.processEvents()
    plugin.dock.resize(430, 1100)
    plugin.dock.widget().widget().resize(410, 1100)
    plugin.dock.grab().save(str(OUT / "gui_dock.png"))
    plugin.view.canvas.draw()
    plugin.view.grab().save(str(OUT / "gui_view.png"))
    canvas.refreshAllLayers()
    app.processEvents()
    canvas.grab().save(str(OUT / "gui_map.png"))
    # settings survive a project round trip
    from xsec_sections.plugin import PROJECT_SCOPE
    txt, ok = QgsProject.instance().readEntry(PROJECT_SCOPE, "config", "")
    assert ok and SectionConfig.from_json(txt).items[6].name == "Salt"
    # 40 caverns: bulk-select the meshes and set their CRS, z scale and colour at once
    import time
    cfg = demo_config()
    stl = next(it for it in cfg.items if it.kind == "mesh").path
    for i in range(40):
        cfg.items.append(InputItem("mesh", f"Cav {i:02d}", path=stl, role="cut", color="#08306b"))
    d.set_config(cfg)
    d.select_kind("mesh")
    meshes = d._targets("mesh")
    assert len(meshes) == 41 and len(d._targets()) == 41
    d._fill_bulk_menu()
    labels = [a.text() for a in d.bulk_menu.actions()]
    assert "Set CRS of 41 mesh(es)..." in labels, labels
    d.set_mesh_crs(meshes, "EPSG:26915")
    assert {it.crs for it in cfg.items if it.kind == "mesh"} == {"EPSG:26915"}
    assert d.selected_rows() == [i for i, it in enumerate(cfg.items) if it.kind == "mesh"]
    assert all(d.table.cellWidget(r, 5).text() == "26915" for r in d.selected_rows())
    d.bulk_set(meshes[1:], z_scale=1.0, color="#ff0000", cuts=False)
    assert {it.color for it in meshes[1:]} == {"#ff0000"}
    for it in meshes:
        it.crs = ""
    found, unknown = d.guess_mesh_crs(meshes)
    assert len(found) == 41 and not unknown and meshes[5].crs == "EPSG:26915"
    t0 = time.time()
    r1 = runner.build(cfg, only="A")
    t1 = time.time()
    r2 = runner.build(cfg, only="A")
    t2 = time.time()
    assert len(r1.sections[0].meshes) == 41 and not r1.messages, r1.messages
    print(f"      41 meshes: first build {t1 - t0:.1f} s, cached {t2 - t1:.1f} s")
    # group the caverns: one colour, one legend entry, a 'group' field in the export
    d.select_kind("mesh")
    d.group_items(d._targets("mesh"), "Caverns")
    assert d.cfg.group_names() == ["Caverns"]
    assert len({(it.color, it.fill_alpha) for it in cfg.items if it.kind == "mesh"}) == 1
    d._fill_bulk_menu()
    assert any(a.text() == "Select group" for a in d.bulk_menu.actions())
    d.table.clearSelection()
    d.select_group("Caverns")
    assert len(d.selected_rows()) == 41
    from qgis.PyQt.QtGui import QColor
    d._colour_changed(cfg.items[d.selected_rows()[3]], QColor("#00aa00"))
    app.processEvents()
    assert {it.color for it in cfg.items if it.group == "Caverns"} == {"#00aa00"}
    from matplotlib.figure import Figure
    fig = Figure(figsize=(12, 6))
    ax = fig.add_subplot(111)
    runner.plot(r1, r1.sections[0], ax, cfg)
    labels = [t.get_text() for t in ax.get_legend().get_texts()]
    assert labels.count("Caverns") == 1 and not any(l.startswith("Cav ") for l in labels), labels
    from matplotlib.colors import to_hex
    cav = [p for p in ax.patches if to_hex(p.get_edgecolor()) == "#00aa00"]
    assert len(cav) >= 2 and not [p for p in ax.patches if to_hex(p.get_edgecolor()) == "#ff0000"]
    fig.savefig(OUT / "grouped_legend.png", dpi=80, bbox_inches="tight")
    tables, _ = runner.export_tables(runner.build(cfg, only="A"), cfg)
    bod = [a for a, _ in tables["bodies"] if a.get("layer", "").startswith("Cav ")]
    assert bod and all(a["group"] == "Caverns" for a in bod)
    # the settings dialog shows and changes the group
    from xsec_sections.dock import ItemDialog
    salt = next(it for it in cfg.items if it.name == "Salt")
    dlg = ItemDialog(salt, d, cfg.items)
    assert dlg.group.findText("Caverns") >= 0
    dlg.group.setEditText("Caverns")
    dlg.apply()
    assert salt.group == "Caverns" and salt.color == "#00aa00"
    d.refresh_table()
    d.table.scrollToItem(d.table.item(5, 1))
    app.processEvents()
    d.grab().save(str(OUT / "gui_dock_groups.png"))
    plugin.unload()


for name, fn in [("demo data", t_demo), ("runner", t_runner), ("export gpkg", t_export),
                 ("processing sections", t_processing_sections),
                 ("processing slab + mesh cut", t_processing_slab_and_cut), ("gui", t_gui)]:
    if name != "demo data" and "lay" not in state:
        results.append((name, False, "skipped (no demo data)"))
        continue
    check(name, fn)

print("\noutput:", OUT)
bad = [r for r in results if not r[1]]
print(f"{len(results) - len(bad)}/{len(results)} passed")
sys.stdout.flush()
os._exit(1 if bad else 0)       # skip QGIS teardown (it can crash after GUI tests)
