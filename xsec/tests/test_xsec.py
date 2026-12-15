"""Tests on synthetic planar surfaces. Run with pytest, or `python tests/test_xsec.py`."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import xsec  # noqa: E402  (sets MKL_THREADING_LAYER before numpy)
import numpy as np  # noqa: E402
from shapely import LineString  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import synth  # noqa: E402

CRS = "EPSG:26918"
X0, Y0, CELL, N = 500000.0, 4700000.0, 10.0, 200   # 2 km square


def plane(a, bx, by):
    """z = a + bx*(x-X0) + by*(y-Y0) at pixel centres."""
    xs = X0 + (np.arange(N) + 0.5) * CELL
    ys = Y0 - (np.arange(N) + 0.5) * CELL
    X, Y = np.meshgrid(xs, ys)
    return a + bx * (X - X0) + by * (Y - Y0)


def write(path, z):
    return synth.write_geotiff(path, z, X0, Y0, CELL, crs=CRS)


def make(tmp):
    tmp = Path(tmp)
    top = write(tmp / "Top_202401_a.tif", plane(-100, 0.01, 0.0))
    z = plane(-200, 0.01, 0.0)
    z[:, 80:120] = 0.0                                   # hole written as 0 (old-notebook style)
    mid = write(tmp / "Mid_202401_a.tif", z)
    base = write(tmp / "Base_202401_a.tif", plane(-250, 0.0, 0.0))
    dem = write(tmp / "dem_m.tif", plane(100, 0.0, 0.0))  # metres
    return top, mid, base, dem


def test_names():
    assert xsec.surface_name("B5a_b_202412_Lv4nearest_3.tif") == "B5a_b"
    assert xsec.surface_name("C:/x/dem_10m_L_UTM_m.tif") == "dem_10m_L_UTM_m"


def test_sample_project_units_gpkg():
    with tempfile.TemporaryDirectory() as tmp:
        top, mid, base, dem = make(tmp)
        y = Y0 - 1000
        line = xsec.straight_line((X0 + 100, y), (X0 + 1900, y))
        sec = xsec.sample_section(line, [xsec.Surface(dem, "dem", z_scale=3.28084), top, mid, base],
                                  step=20, method="bilinear")
        assert sec.names == ["dem", "Top", "Mid", "Base"]
        d = sec.dist
        assert np.allclose(sec.z["Top"], -100 + 0.01 * (100 + d), atol=1e-3)
        assert np.allclose(sec.z["dem"], 328.084, atol=1e-3)
        gap = ~np.isfinite(sec.z["Mid"])
        assert gap.any() and not gap.all()

        xsec.project_gaps(sec, skip=["dem"])
        assert np.isfinite(sec.z["Mid"]).all()
        assert sec.filled["Mid"].sum() == gap.sum()
        # Mid is parallel to Top 100 below, so the projection is exact
        assert np.allclose(sec.z["Mid"], sec.z["Top"] - 100, atol=1e-3)

        U = xsec.units(sec, exclude=["dem"])
        assert list(U.unit) == ["Top", "Mid"]
        assert np.isclose(U.iloc[0].thick_mean, 100, atol=1e-3)
        assert U.iloc[0].map_geom.has_z
        C = xsec.contacts(sec)
        kinds = set(C[C.surface == "Mid"].kind)
        assert kinds == {"sampled", "projected"}

        p = xsec.to_geopackage([sec], Path(tmp) / "x.gpkg", unit_kw=dict(exclude=["dem"]))
        try:
            import pyogrio
            layers = dict(pyogrio.list_layers(p))
            want = ("Polygon Z", "LineString Z")
        except ImportError:                       # QGIS's Python: GDAL's own bindings
            from osgeo import ogr
            ds = ogr.Open(str(p))
            layers = {ds.GetLayer(i).GetName(): ogr.GeometryTypeToName(ds.GetLayer(i).GetGeomType())
                      for i in range(ds.GetLayerCount())}
            ds = None
            want = ("3D Polygon", "3D Line String")
        assert (layers["units"], layers["contacts"]) == want, layers


def test_swath_mean_and_order():
    with tempfile.TemporaryDirectory() as tmp:
        top, mid, base, dem = make(tmp)
        line = xsec.straight_line((X0 + 1000, Y0 - 200), (X0 + 1000, Y0 - 1800))   # N-S
        sec = xsec.sample_section(line, [base, top], step=50, swath=400, swath_n=5, order="z")
        assert sec.names == ["Top", "Base"]
        # Top dips E-W only: the swath straddles x=1000 symmetrically -> mean = centre value
        assert np.allclose(sec.z["Top"], -100 + 0.01 * 1000, atol=1e-3)
        assert np.all(sec.z_std["Top"] > 0) and np.all(sec.z_n["Top"] == 5)


def test_bent_path_and_crossing():
    with tempfile.TemporaryDirectory() as tmp:
        top, mid, base, dem = make(tmp)
        line = LineString([(X0 + 200, Y0 - 200), (X0 + 1000, Y0 - 1000), (X0 + 1800, Y0 - 200)])
        sec = xsec.sample_section(line, [top, base], step=25)
        assert len(sec.st.vertex_dist) == 1
        assert np.isclose(sec.st.vertex_dist[0], np.hypot(800, 800))
        sec.z["Base"][:5] = sec.z["Top"][:5] + 10          # force a crossing
        xsec.enforce_order(sec)
        assert np.all(sec.z["Base"] <= sec.z["Top"] + 1e-9)


def test_extend():
    l = xsec.extend_line(LineString([(0, 0), (10, 0)]), 5)
    assert list(l.coords) == [(-5.0, 0.0), (15.0, 0.0)]


def test_plot_runs():
    import matplotlib
    matplotlib.use("Agg")
    with tempfile.TemporaryDirectory() as tmp:
        top, mid, base, dem = make(tmp)
        line = xsec.straight_line((X0 + 100, Y0 - 1000), (X0 + 1900, Y0 - 1000))
        sec = xsec.sample_section(line, [top, mid, base], step=20, swath=100)
        xsec.project_gaps(sec)
        fig, ax = xsec.plot_section(sec, ve=2)
        fig.savefig(Path(tmp) / "a.png")


if __name__ == "__main__":
    fails = 0
    for k, f in list(globals().items()):
        if k.startswith("test_") and callable(f):
            try:
                f()
                print("ok  ", k)
            except Exception as e:  # noqa: BLE001
                fails += 1
                import traceback
                traceback.print_exc()
                print("FAIL", k, e)
    sys.exit(1 if fails else 0)
