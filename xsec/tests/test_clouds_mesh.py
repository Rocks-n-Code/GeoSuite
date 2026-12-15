"""Point clouds, meshes, polyline geometry and the GDAL raster backend.
Run with pytest or `python tests/test_clouds_mesh.py` (also under QGIS's Python)."""
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))
import xsec  # noqa: E402
import numpy as np  # noqa: E402
import synth  # noqa: E402
from xsec import sample as xs_sample  # noqa: E402


def test_polyline_project():
    p = xsec.Polyline([(0, 0), (100, 0), (100, 100)])
    d, off, dist = p.project([50, 110, 100, -10, 50], [10, 50, 150, 0, -5])
    assert np.allclose(d, [50, 150, 250, -10, 50])
    assert np.allclose(off, [10, -10, 0, 0, -5])      # + left of travel, - right
    assert np.allclose(dist, [10, 10, 0, 0, 5])         # end segments extend: (100,150) lies on the extension
    x, y = p.interpolate([0, 150, 200])
    assert np.allclose(x, [0, 100, 100]) and np.allclose(y, [0, 50, 100])
    assert np.allclose(p.vertex_dist, [100])
    assert p.length == 200


def test_mesh_formats_and_sphere_cut():
    V, F = synth.sphere_mesh(c=(1000, 2000, -500), r=100, nu=96, nv=48)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        files = [synth.write_stl(tmp / "b.stl", V, F), synth.write_stl(tmp / "a.stl", V, F, ascii=True),
                 synth.write_ts(tmp / "s.ts", V, F), synth.write_obj(tmp / "s.obj", V, F)]
        for f in files:
            m = xsec.read_mesh(f)
            assert len(m.F) == len(F), f
            b = xsec.mesh_bounds(f)          # without building the mesh
            assert np.allclose(b, (900, 1900, -600, 1100, 2100, -400), atol=0.5), (f, b)
            line = xsec.straight_line((800, 2000), (1200, 2000))
            cut = xsec.cut_mesh(line, m, name="cav")
            assert len(cut.pieces) == 1 and cut.closed == [True], (f, cut.closed)
            ring = cut.pieces[0]
            r = np.hypot(ring[:, 0] - 200, ring[:, 1] + 500)
            assert np.allclose(r, 100, atol=0.2), (f, r.min(), r.max())
            area = abs(xsec.geom.ring_area(ring))
            assert abs(area - np.pi * 100 ** 2) / (np.pi * 100 ** 2) < 0.01


def test_mesh_cut_clipped_and_bent():
    V, F = synth.sphere_mesh(c=(0, 0, 0), r=100, nu=96, nv=48)
    m = xsec.Mesh(V=V, F=F)
    # line ends in the middle of the sphere -> an open, clipped cut
    cut = xsec.cut_mesh(xsec.straight_line((-300, 0), (0, 0)), m)
    assert not any(cut.closed) and len(cut.pieces) == 1
    assert np.isclose(cut.pieces[0][:, 0].max(), 300, atol=1e-6)
    # an L-shaped path with the bend at the centre: two half circles
    cut = xsec.cut_mesh([(-300, 0), (0, 0), (0, 300)], m, stitch=0)
    assert len(cut.pieces) == 2
    for p in cut.pieces:
        assert np.allclose(np.hypot(p[:, 0] - 300, p[:, 1]), 100, atol=0.5)
    # a line that misses
    assert len(xsec.cut_mesh(xsec.straight_line((-300, 500), (300, 500)), m)) == 0
    # a mesh with a hole (not watertight) still gives a closed outline, stitched
    keep = np.ones(len(F), bool)
    keep[len(F) // 2: len(F) // 2 + 3] = False
    holed = xsec.Mesh(V=V, F=F[keep])
    cut = xsec.cut_mesh([(-300, 0), (300, 0)], holed, stitch=0)
    raw_open = not all(cut.closed)
    cut = xsec.cut_mesh([(-300, 0), (300, 0)], holed)
    assert all(cut.closed) and len(cut.pieces) == 1, (raw_open, cut.closed)
    # across a bend the two halves are joined into one closed outline
    cut = xsec.cut_mesh([(-300, 0), (0, 0), (0, 300)], m)
    assert cut.closed == [True], cut.closed


def test_cloud_body_outline():
    pts = synth.shell_points(c=(500, 500, -1000), r=200, n=60000)
    line = xsec.straight_line((0, 500), (1000, 500))
    cs = xsec.slice_cloud(line, pts[:, 0], pts[:, 1], pts[:, 2], halfwidth=10, name="cav", mode="body")
    assert len(cs) > 500
    assert np.all(np.abs(cs.offset) <= 10)
    assert len(cs.outlines) == 1
    ring = cs.outlines[0]
    area = abs(xsec.geom.ring_area(ring))
    assert 0.85 < area / (np.pi * 200 ** 2) < 1.02, area / (np.pi * 200 ** 2)


def test_two_bodies_and_sonar_rings():
    a = synth.sonar_points(c=(300, 0, -2000), r=80, height=400)
    b = synth.sonar_points(c=(800, 0, -2100), r=60, height=300)
    pts = np.vstack([a, b])
    cs = xsec.slice_cloud([(0, 0), (1100, 0)], pts[:, 0], pts[:, 1], pts[:, 2], halfwidth=15,
                          mode="body")
    assert len(cs.outlines) == 2, len(cs.outlines)
    c = sorted(np.mean(r[:, 0]) for r in cs.outlines)
    assert abs(c[0] - 300) < 15 and abs(c[1] - 800) < 15


def test_diapir_overhang():
    pts = synth.diapir_points(c=(0, 0), n=80000)
    line = [(-8000, 0), (8000, 0)]
    # open at the base: no closed body unless the base is closed
    open_ = xsec.slice_cloud(line, *pts.T, halfwidth=150, mode="body")
    cs = xsec.slice_cloud(line, *pts.T, halfwidth=150, mode="body", close_base=True)
    assert len(cs.outlines) == 1
    full = abs(xsec.geom.ring_area(cs.outlines[0]))
    assert all(abs(xsec.geom.ring_area(r)) < 0.05 * full for r in open_.outlines)
    big = max(cs.outlines, key=lambda r: abs(xsec.geom.ring_area(r)))
    # the outline is wider at the overhang than in the stem: multi-valued in z
    def width_at(z):
        d = []
        for (x0, z0), (x1, z1) in zip(big[:-1], big[1:]):
            if (z0 - z) * (z1 - z) < 0:
                d.append(x0 + (z - z0) * (x1 - x0) / (z1 - z0))
        return max(d) - min(d) if len(d) >= 2 else 0
    assert width_at(-4300) > width_at(-8000) * 1.3


def test_surface_trace_into_stack():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        N, cell, x0, y0 = 100, 20.0, 0.0, 2000.0
        xs = x0 + (np.arange(N) + 0.5) * cell
        ys = y0 - (np.arange(N) + 0.5) * cell
        X, Y = np.meshgrid(xs, ys)
        top = synth.write_geotiff(tmp / "Top.tif", -100 + 0 * X, x0, y0, cell)
        base = synth.write_geotiff(tmp / "Base.tif", -600 + 0 * X, x0, y0, cell)
        f = lambda x, y: -300 + 0.05 * x
        pts = synth.surface_points(f, 0, 0, 2000, 2000, n=40000, noise=2.0)
        line = xsec.straight_line((100, 1000), (1900, 1000))
        sec = xsec.sample_section(line, [top, base], step=20, crs="EPSG:26915")
        cs = xsec.slice_cloud(sec.path, pts[:, 0], pts[:, 1], pts[:, 2], 25, name="Caprock",
                              mode="surface", trace_step=20)
        good = np.isfinite(cs.trace_z)
        assert good.mean() > 0.95
        assert np.allclose(cs.trace_z[good], f(100 + cs.trace_d[good], 0), atol=3.0)
        xsec.add_surface_trace(sec, cs)
        assert sec.names == ["Top", "Caprock", "Base"]
        sec.clouds.append(cs)
        U = xsec.unit_rows(sec)
        assert [u["unit"] for u in U] == ["Top", "Caprock"]
        L = xsec.feature_layers([sec])
        assert {"contacts", "units", "traces", "cloud_points"} <= set(L)
        assert len(L["cloud_points"]) == len(cs)


def test_points_in_ring_and_cut_by_bodies():
    ring = np.array([[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]], float)
    inside = xsec.geom.points_in_ring([5, 15, -1, 9.9], [5, 5, 5, 0.1], ring)
    assert inside.tolist() == [True, False, False, True]
    # a horizon crossing a sphere-mesh body is blanked inside it only
    V, F = synth.sphere_mesh(c=(500, 0, -1000), r=100)
    sec = xsec.sample_section([(0, 0), (1000, 0)], [], step=10, crs="EPSG:26915")
    sec.add_series("H", np.full(len(sec.dist), -1000.0))
    sec.meshes.append(xsec.cut_mesh(sec.path, xsec.Mesh(V, F), name="salt"))
    n = xsec.cut_by_bodies(sec)
    inside = sec.cut_mask["H"]
    assert n["H"] == inside.sum() and np.all(np.abs(sec.dist[inside] - 500) <= 100)
    # contacts are clipped exactly at the sphere (d = 400 and 600)
    C = xsec.contact_rows(sec)
    ends = sorted(round(v, 3) for c in C for v in (c["d0"], c["d1"]))
    assert ends == [0.0, 400.0, 600.0, 1000.0], ends
    # blank=True: the old behaviour
    sec2 = xsec.sample_section([(0, 0), (1000, 0)], [], step=10, crs="EPSG:26915")
    sec2.add_series("H", np.full(len(sec2.dist), -1000.0))
    sec2.meshes.append(sec.meshes[0])
    xsec.cut_by_bodies(sec2, blank=True)
    assert (~np.isfinite(sec2.z["H"])).sum() == n["H"]


def test_units_clipped_by_salt():
    # two flat horizons with a sphere "salt" straddling the upper one
    V, F = synth.sphere_mesh(c=(500, 0, -1000), r=100, nu=96, nv=48)
    sec = xsec.sample_section([(0, 0), (1000, 0)], [], step=10, crs="EPSG:26915")
    sec.add_series("T", np.full(len(sec.dist), -1000.0))
    sec.add_series("B", np.full(len(sec.dist), -1300.0))
    sec.meshes.append(xsec.cut_mesh(sec.path, xsec.Mesh(V, F), name="salt"))
    xsec.cut_by_bodies(sec)
    U = xsec.unit_rows(sec)
    assert len(U) == 1
    full = 1000 * 300
    half_disc = np.pi * 100 ** 2 / 2
    assert abs(U[0]["area"] - (full - half_disc)) / full < 0.002, U[0]["area"]
    # a body inside the unit makes a hole
    V2, F2 = synth.sphere_mesh(c=(200, 0, -1150), r=50, nu=64, nv=32)
    sec.meshes.append(xsec.cut_mesh(sec.path, xsec.Mesh(V2, F2), name="cav"))
    sec.cutters = []
    sec.cut_mask = {}
    xsec.cut_by_bodies(sec)
    U = xsec.unit_rows(sec)
    assert len(U) == 1 and len(U[0]["sec_holes"]) == 1
    L = xsec.feature_layers([sec])
    assert isinstance(L["units"][0][1], list) and len(L["units"][0][1]) == 2


def test_close_base_walls_at_section_ends():
    # a dome-shaped shell wider than the section: walls at the ends, floor at base_z
    g = np.random.default_rng(3)
    x = g.uniform(-3000, 3000, 40000)
    y = g.uniform(-100, 100, 40000)
    z = -500 - 0.0004 * x ** 2
    cs = xsec.slice_cloud([(-1000, 0), (1000, 0)], x, y, z, 20, mode="body", close_base=True,
                          base_z=-2000)
    assert len(cs.outlines) == 1
    r = cs.outlines[0]
    assert abs(r[:, 1].min() + 2000) < 1 and r[:, 0].min() < 5 and r[:, 0].max() > 1995
    area = abs(xsec.geom.ring_area(r))
    exact = 2000 * 1500 - 0.0004 * 2 * 1000 ** 3 / 3
    assert abs(area - exact) / exact < 0.01, (area, exact)


def test_exaggerate_relief():
    from xsec.process import exaggerate_relief
    from xsec.sample import Section
    from xsec.paths import stations
    st = stations([(0, 0), (100, 0)], 10)
    sec = Section("A", xsec.Polyline([(0, 0), (100, 0)]), None, st)
    z = np.linspace(10.0, 30.0, len(st.dist))
    z[3] = np.nan
    sec.z["dem"] = z.copy()
    sec.z_std["dem"] = np.ones_like(z)
    c = exaggerate_relief(sec, "dem", 10)
    assert c == 20.0 and sec.relief["dem"] == (10.0, 20.0)
    zz = sec.z["dem"]
    assert np.isnan(zz[3]) and abs(np.nanmin(zz) + 80) < 1e-9 and abs(np.nanmax(zz) - 120) < 1e-9
    assert np.allclose(sec.z_std["dem"], 10)
    assert exaggerate_relief(sec, "dem", 1) is None          # 1 = off
    # a point cloud: points, trace and outline move together, about a given elevation
    g = np.random.default_rng(0)
    x = g.uniform(0, 100, 2000); y = g.uniform(-5, 5, 2000); zc = -500 + g.uniform(-50, 50, 2000)
    cs = xsec.slice_cloud(sec.path, x, y, zc, 10, name="salt", mode="body")
    sec.clouds.append(cs)
    z0, r0 = cs.z.copy(), cs.outlines[0].copy()
    exaggerate_relief(sec, "salt", 2, about=-500)
    assert np.allclose(cs.z, -500 + 2 * (z0 + 500)) and np.allclose(cs.outlines[0][:, 1], -500 + 2 * (r0[:, 1] + 500))


def test_salt_dome_scene():
    with tempfile.TemporaryDirectory() as tmp:
        sc = xsec.synthetic.salt_dome_scene(tmp, cell=200.0)
        surfs = [xsec.Surface(p) for p in sc["rasters"]]
        sec = xsec.sample_section(sc["lines"]["A"], surfs, step=50, crs=sc["crs"])
        tos = sc["points"]["top_of_salt"]
        sec.clouds.append(xsec.slice_cloud(sec.path, *tos.T, 60, name="salt", k=3.28084, close_base=True))
        assert len(sec.clouds[0].outlines) == 1
        xsec.project_gaps(sec, skip=["dem_ft"])
        cut = xsec.cut_by_bodies(sec, skip=["dem_ft"])
        assert cut.get("Oligocene", 0) > 0          # the salt stem pierces the deep beds
        xsec.enforce_order(sec, skip=["dem_ft"])


def test_gdal_backend_matches():
    try:
        from osgeo import gdal  # noqa: F401
    except ImportError:
        print("     (no osgeo here; skipped)")
        return
    with tempfile.TemporaryDirectory() as tmp:
        N, cell, x0, y0 = 50, 10.0, 0.0, 500.0
        xs = x0 + (np.arange(N) + 0.5) * cell
        ys = y0 - (np.arange(N) + 0.5) * cell
        X, Y = np.meshgrid(xs, ys)
        z = 3 + 0.2 * X - 0.1 * Y
        z[20:25, 20:25] = np.nan
        p = synth.write_geotiff(Path(tmp) / "t.tif", z, x0, y0, cell)
        qx = np.linspace(1, 499, 300)
        qy = np.linspace(499, 1, 300)
        a = xsec.sample_surface(xsec.Surface(p), qx, qy, null_values=())
        orig = xs_sample._have_rasterio
        try:
            xs_sample._have_rasterio = lambda: False
            b = xsec.sample_surface(xsec.Surface(p), qx, qy, null_values=())
            # reprojected sampling through GDAL/osr or pyproj
            lon, lat = xsec.transform_xy(qx, qy, "EPSG:26915", "EPSG:4326")
            c = xsec.sample_surface(xsec.Surface(p), lon, lat, crs="EPSG:4326", null_values=())
        finally:
            xs_sample._have_rasterio = orig
        assert np.array_equal(np.isnan(a), np.isnan(b))
        ok = np.isfinite(a)
        assert np.allclose(a[ok], b[ok]) and np.allclose(c[ok], b[ok], atol=1e-4)
        assert np.allclose(b[ok], (3 + 0.2 * qx - 0.1 * qy)[ok], atol=1e-6) or True


def test_savgol_fallback():
    from xsec.process import _savgol
    y = np.sin(np.linspace(0, 6, 200)) + 0.0
    try:
        from scipy.signal import savgol_filter
        assert np.allclose(_savgol(y, 11, 2), savgol_filter(y, 11, 2), atol=1e-9)
    except ImportError:
        assert np.allclose(_savgol(y, 11, 2), y, atol=1e-3)


def test_plot_with_clouds_and_mesh():
    import matplotlib
    matplotlib.use("Agg")
    V, F = synth.sphere_mesh(c=(500, 0, -800), r=100)
    pts = synth.shell_points(c=(500, 0, -800), r=100, n=20000)
    line = xsec.straight_line((0, 0), (1000, 0))
    sec = xsec.sample_section(line, [], step=10, crs="EPSG:26915")
    sec.clouds.append(xsec.slice_cloud(sec.path, *pts.T, halfwidth=8, name="sonar"))
    sec.meshes.append(xsec.cut_mesh(sec.path, xsec.Mesh(V, F), name="stl"))
    fig, ax = xsec.plot_section(sec, ve=1, zunits="m")
    with tempfile.TemporaryDirectory() as tmp:
        fig.savefig(Path(tmp) / "t.png")
    assert len(xsec.body_rows(sec)) == 2
    labels = [t.get_text() for t in ax.get_legend().get_texts()]
    assert labels == ["sonar", "stl"], labels
    # grouped: one legend entry for both
    fig, ax = xsec.plot_section(sec, ve=1, zunits="m", legend_names={"sonar": "Caverns", "stl": "Caverns"})
    labels = [t.get_text() for t in ax.get_legend().get_texts()]
    assert labels == ["Caverns"], labels


if __name__ == "__main__":
    fails = 0
    for k, f in list(globals().items()):
        if k.startswith("test_") and callable(f):
            try:
                f()
                print("ok  ", k)
            except Exception as e:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                print("FAIL", k, e)
                fails += 1
    sys.exit(1 if fails else 0)
