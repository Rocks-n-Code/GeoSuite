"""Surface Grid on a tops GeoPackage built from KGS tops (Finney County, KS).
Local data only. Run with QGIS's Python:

    "C:\\Program Files\\QGIS 3.36.2\\bin\\python-qgis.bat" tests\\test_surfacegrid_qgis.py [outdir]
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

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform,  # noqa: E402
                       QgsFeatureRequest, QgsPointXY, QgsProject, QgsRasterLayer, QgsVectorLayer)

app = QgsApplication([], True)
app.initQgis()
for p in (Path(QgsApplication.prefixPath()) / "python" / "plugins",):
    sys.path.append(str(p))
import processing  # noqa: E402
from processing.core.Processing import Processing  # noqa: E402

Processing.initialize()
from surfacegrid.provider import SurfaceGridProvider  # noqa: E402

PROVIDER = SurfaceGridProvider()
QgsApplication.processingRegistry().addProvider(PROVIDER)

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="surfacegrid_"))
OUT.mkdir(parents=True, exist_ok=True)
results = []
S = {}
TOPS = ["Stone Corral Formation", "Hutchinson Salt Member", "Hutchinson Salt Member base"]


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


def t_build():
    from welltops.core import api
    from welltops.core.reftops import RefTops
    from welltops.core.tops import Pick, TopDef, Well
    from welltops.store import TopsStore
    crs = QgsCoordinateReferenceSystem("EPSG:26914")
    gp = OUT / "finney_kgs_tops.gpkg"
    if gp.exists():
        gp.unlink()
    st = TopsStore.create(str(gp), crs.toWkt(), [TopDef(n, c, i) for i, (n, c) in enumerate(
        zip(TOPS, ["#2ca02c", "#d62728", "#1f77b4"]))])
    rt = RefTops.load("C:/GIS/KS/ks_tops.txt", str(OUT / "cache"))
    lyr = QgsVectorLayer("C:/GIS/KS/WELLS_20250722.gpkg", "w", "ogr")
    lyr.setSubsetString("\"API_NUMBER\" LIKE '15-055-%'")
    ct = QgsCoordinateTransform(lyr.crs(), crs, QgsProject.instance())
    n = 0
    seen = set()
    st.ds.StartTransaction()
    for f in lyr.getFeatures(QgsFeatureRequest()):
        a = api.api10(f["API_NUMBER"])
        if not a or a in seen:
            continue
        seen.add(a)
        refs = rt.for_well(a, TOPS)
        if not refs or f["ELEVATION"] in (None, 0):
            continue
        try:
            kb = float(f["ELEVATION"])
        except (TypeError, ValueError):
            continue
        p = ct.transform(QgsPointXY(f.geometry().asPoint()))
        w = Well(api10=a, api=str(f["API_NUMBER"]), name=str(f["LEASE_WELL_NAME"]), x=p.x(), y=p.y(), kb=kb,
                 kb_ref=str(f["ELEV_REF"]).strip(), kb_source="KGS")
        done = set()
        for name, md, src in refs:
            if name in done:
                continue
            done.add(name)
            st.save_pick(Pick(api10=a, top=name, md=md, source="reference", comment=src), w)
            n += 1
    st.ds.CommitTransaction()
    st.close()
    print(f"     {n} picks")
    assert n > 500
    S["gpkg"] = str(gp)


def t_gridpoints():
    uri = f"{S['gpkg']}|layername=tops"
    for m, idx in (("tin", 0), ("ok", 5), ("uk", 6), ("idw", 3), ("cubic", 1), ("tps", 4), ("trend", 2)):
        out = str(OUT / f"hutch_{m}.tif")
        r = processing.run("surfacegrid:gridpoints", {
            "INPUT": uri, "FIELD": "elev_ft", "FILTER": "\"top\" = 'Hutchinson Salt Member'", "METHOD": idx,
            "CELL": 500, "MASK": 1, "MASK_DIST": 2000, "NEIGHBORS": 16, "CROSSVAL": True,
            "OUTPUT": out, "OUTPUT_VAR": str(OUT / f"hutch_{m}_var.tif") if m in ("ok", "uk") else None})
        rl = QgsRasterLayer(r["OUTPUT"], m)
        assert rl.isValid()
        st = rl.dataProvider().bandStatistics(1)
        print(f"     {m:5s} {r['N_POINTS']} pts  min {st.minimumValue:.0f} max {st.maximumValue:.0f} ft")
        assert -1500 < st.minimumValue < st.maximumValue < 1500, (st.minimumValue, st.maximumValue)


def t_gridtops():
    r = processing.run("surfacegrid:gridtops", {
        "INPUT": f"{S['gpkg']}|layername=tops", "TOP_FIELD": "top", "FIELD": "elev_ft", "TOPS": "",
        "ORDER": True, "METHOD": 0, "CELL": 500, "MASK": 1, "CROSSVAL": False,
        "OUTPUT_FOLDER": str(OUT / "surfaces")})
    files = r["SURFACES"].split(";")
    print("     " + ", ".join(os.path.basename(f) for f in files))
    assert len(files) >= 2


def t_variogram():
    r = processing.run("surfacegrid:variogram", {
        "INPUT": f"{S['gpkg']}|layername=tops", "FIELD": "elev_ft",
        "FILTER": "\"top\" = 'Hutchinson Salt Member'", "MODEL": 0, "DETREND": True,
        "OUTPUT": str(OUT / "hutch_variogram.png")})
    print(f"     nugget {r['NUGGET']:.1f} sill {r['SILL']:.1f} range {r['RANGE']:.0f}")
    assert Path(r["OUTPUT"]).exists()


def t_render():
    """A quick PNG of the kriged Hutchinson top with the picks, to eyeball."""
    os.environ.setdefault("MKL_THREADING_LAYER", "TBB")
    import numpy as np
    from osgeo import gdal
    from matplotlib.figure import Figure
    ds = gdal.Open(str(OUT / "hutch_uk.tif"))
    a = ds.ReadAsArray().astype(float)
    a[a == -9999] = np.nan
    gt = ds.GetGeoTransform()
    ext = [gt[0], gt[0] + gt[1] * a.shape[1], gt[3] + gt[5] * a.shape[0], gt[3]]
    lyr = QgsVectorLayer(f"{S['gpkg']}|layername=tops", "t", "ogr")
    lyr.setSubsetString("\"top\" = 'Hutchinson Salt Member'")
    xy = np.array([(f["x"], f["y"]) for f in lyr.getFeatures()])
    fig = Figure(figsize=(8, 7))
    ax = fig.add_subplot(111)
    im = ax.imshow(a, extent=ext, cmap="viridis")
    ax.contour(a, levels=np.arange(-500, 1000, 25), extent=ext, origin="upper", colors="k", linewidths=0.4)
    ax.scatter(xy[:, 0], xy[:, 1], s=3, c="r")
    fig.colorbar(im, ax=ax, label="Top of Hutchinson Salt, elev. ft (universal kriging)")
    ax.set_aspect("equal")
    fig.savefig(str(OUT / "hutch_uk.png"), dpi=110, bbox_inches="tight")


for name, fn in [("build tops gpkg", t_build), ("grid points", t_gridpoints), ("grid tops", t_gridtops),
                 ("variogram", t_variogram), ("render", t_render)]:
    check(name, fn)
    if not results[-1][1] and name == "build tops gpkg":
        break
print(f"\n{sum(r[1] for r in results)}/{len(results)} passed; output in {OUT}")
app.exitQgis()
