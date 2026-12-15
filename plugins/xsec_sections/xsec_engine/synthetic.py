"""Synthetic test and demo data (numpy only; GeoTIFFs via GDAL or rasterio).

Shapes with known answers:
- sphere_mesh: a UV sphere (watertight) -> a section through the centre is a
  circle of radius R.
- shell_points: points on a sphere / ellipsoid shell (a sonar-like cavern).
- diapir_points: a mushroom-shaped salt diapir (stem + overhanging cap).
- surface_points: scattered points of z = f(x, y) (a top of caprock).
"""
from __future__ import annotations

import struct

import numpy as np


def sphere_mesh(c=(0.0, 0.0, 0.0), r=100.0, nu=48, nv=24, scale=(1.0, 1.0, 1.0)):
    """V, F of a closed UV sphere (or ellipsoid with `scale`)."""
    cx, cy, cz = c
    V = [(cx, cy, cz + r * scale[2])]
    for i in range(1, nv):
        th = np.pi * i / nv
        for j in range(nu):
            ph = 2 * np.pi * j / nu
            V.append((cx + r * scale[0] * np.sin(th) * np.cos(ph),
                      cy + r * scale[1] * np.sin(th) * np.sin(ph),
                      cz + r * scale[2] * np.cos(th)))
    V.append((cx, cy, cz - r * scale[2]))
    V = np.array(V)
    F = []
    for j in range(nu):
        F.append((0, 1 + j, 1 + (j + 1) % nu))
    for i in range(nv - 2):
        a0, b0 = 1 + i * nu, 1 + (i + 1) * nu
        for j in range(nu):
            j1 = (j + 1) % nu
            F.append((a0 + j, b0 + j, b0 + j1))
            F.append((a0 + j, b0 + j1, a0 + j1))
    last = len(V) - 1
    a0 = 1 + (nv - 2) * nu
    for j in range(nu):
        F.append((a0 + j, last, a0 + (j + 1) % nu))
    return V, np.array(F)


def write_stl(path, V, F, ascii=False):
    tri = V[F]
    if ascii:
        with open(path, "w") as f:
            f.write("solid s\n")
            for t in tri:
                f.write(" facet normal 0 0 0\n  outer loop\n")
                for v in t:
                    f.write(f"   vertex {v[0]:.6f} {v[1]:.6f} {v[2]:.6f}\n")
                f.write("  endloop\n endfacet\n")
            f.write("endsolid s\n")
        return path
    with open(path, "wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(tri)))
        rec = np.zeros(len(tri), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
        rec["v"] = tri
        f.write(rec.tobytes())
    return path


def write_ts(path, V, F):
    with open(path, "w") as f:
        f.write("GOCAD TSurf 1\nHEADER {\nname:test\n}\nTFACE\n")
        for i, v in enumerate(V, 1):
            f.write(f"VRTX {i} {v[0]} {v[1]} {v[2]}\n")
        for a, b, c in F:
            f.write(f"TRGL {a + 1} {b + 1} {c + 1}\n")
        f.write("END\n")
    return path


def write_obj(path, V, F):
    with open(path, "w") as f:
        for v in V:
            f.write(f"v {v[0]} {v[1]} {v[2]}\n")
        for a, b, c in F:
            f.write(f"f {a + 1} {b + 1} {c + 1}\n")
    return path


def shell_points(c=(0.0, 0.0, 0.0), r=100.0, n=20000, scale=(1.0, 1.0, 1.0), seed=0):
    """Random points on an ellipsoid shell."""
    g = np.random.default_rng(seed)
    v = g.normal(size=(n, 3))
    v /= np.linalg.norm(v, axis=1)[:, None]
    return np.asarray(c) + v * r * np.asarray(scale)


def sonar_points(c=(0.0, 0.0, 0.0), r=100.0, height=400.0, dz=10.0, dazi=5.0):
    """Sonar-like cavern shots: horizontal rings every dz, a shot every dazi
    degrees, radius r * a bulge profile (a cylinder with rounded ends)."""
    pts = []
    zs = np.arange(-height / 2, height / 2 + 1e-9, dz)
    for z in zs:
        rr = r * np.sqrt(max(1 - (2 * z / height) ** 8, 0.0))
        for a in np.radians(np.arange(0, 360, dazi)):
            pts.append((c[0] + rr * np.cos(a), c[1] + rr * np.sin(a), c[2] + z))
    return np.array(pts)


def diapir_points(c=(0.0, 0.0), top=-2000.0, base=-12000.0, stem_r=3000.0, cap_r=5000.0,
                  overhang_z=-4500.0, n=60000, seed=1):
    """Points on a mushroom diapir, sampled roughly evenly by area: a crest
    dome down to `overhang_z` at radius cap_r, the underside of the overhang
    back in to the stem, then a vertical stem to `base`. Open at the base,
    multi-valued in z (like a top-of-salt shell)."""
    g = np.random.default_rng(seed)
    dome_a = np.pi * cap_r ** 2 * 1.3
    under_a = np.pi * (cap_r ** 2 - stem_r ** 2)
    stem_a = 2 * np.pi * stem_r * (overhang_z - base)
    w = np.array([dome_a, under_a, stem_a]) / (dome_a + under_a + stem_a)
    part = g.choice(3, size=n, p=w)
    ang = g.uniform(0, 2 * np.pi, n)
    r = np.empty(n)
    z = np.empty(n)
    m = part == 0
    r[m] = cap_r * np.sqrt(g.uniform(0, 1, m.sum()))
    z[m] = top - (top - overhang_z) * (r[m] / cap_r) ** 3
    m = part == 1
    r[m] = np.sqrt(g.uniform(stem_r ** 2, cap_r ** 2, m.sum()))
    z[m] = overhang_z - 300 * (cap_r - r[m]) / (cap_r - stem_r)
    m = part == 2
    z[m] = g.uniform(base, overhang_z - 300, m.sum())
    r[m] = stem_r
    return np.column_stack([c[0] + r * np.cos(ang), c[1] + r * np.sin(ang), z])


def surface_points(f, x0, y0, x1, y1, n=20000, noise=0.0, seed=2):
    g = np.random.default_rng(seed)
    x = g.uniform(x0, x1, n)
    y = g.uniform(y0, y1, n)
    return np.column_stack([x, y, f(x, y) + g.normal(scale=noise, size=n) if noise else f(x, y)])


def write_geotiff(path, z, x0, y0, cell, crs="EPSG:26915", nodata=-9999.0):
    """North-up GeoTIFF from a 2D array (row 0 = north edge y0)."""
    z = np.where(np.isfinite(z), z, nodata).astype("float32")
    try:
        from osgeo import gdal, osr
        gdal.UseExceptions()
        ds = gdal.GetDriverByName("GTiff").Create(str(path), z.shape[1], z.shape[0], 1,
                                                  gdal.GDT_Float32, ["COMPRESS=DEFLATE"])
        ds.SetGeoTransform((x0, cell, 0, y0, 0, -cell))
        sr = osr.SpatialReference()
        sr.SetFromUserInput(crs)
        ds.SetProjection(sr.ExportToWkt())
        b = ds.GetRasterBand(1)
        b.SetNoDataValue(nodata)
        b.WriteArray(z)
        ds = None
    except ImportError:
        import rasterio
        from rasterio.transform import from_origin
        with rasterio.open(path, "w", driver="GTiff", width=z.shape[1], height=z.shape[0],
                           count=1, dtype="float32", crs=crs,
                           transform=from_origin(x0, y0, cell, cell), nodata=nodata) as d:
            d.write(z, 1)
    return str(path)


# ---------------------------------------------------------------------------
# A synthetic salt-dome scene for demos and tests (UTM 15N metres, z in feet)

SCENE_CRS = "EPSG:26915"


def salt_dome_scene(folder, cell=100.0, seed=7):
    """Write a small salt-dome project into `folder` and return its parts.

    Map units are metres (EPSG:26915), elevations feet (the plugin's VE uses
    3.28084 ft per m). Written: GeoTIFF horizons (dome-uplifted, pierced by the
    salt where they meet it) and a DEM; an STL cavern. Returned (for the
    caller to write as vector layers): point clouds (top of salt shell, top of
    caprock, sonar shots of one cavern), section lines and wells.
    """
    from pathlib import Path
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    g = np.random.default_rng(seed)
    cx, cy = 410000.0, 3310000.0
    x0, y0, n = 400000.0, 3320000.0, int(20000 / cell)
    xs = x0 + (np.arange(n) + 0.5) * cell
    ys = y0 - (np.arange(n) + 0.5) * cell
    X, Y = np.meshgrid(xs, ys)
    R = np.hypot(X - cx, Y - cy)
    top, ov, base, stem_r, cap_r = -1500.0, -4000.0, -16000.0, 1500.0, 2500.0

    def salt_radius(z):
        """Radius of the salt at elevation z (dome above the overhang, stem below)."""
        z = np.asarray(z, float)
        frac = np.clip((top - z) / (top - ov), 0, None)
        r = np.where(z > ov, cap_r * np.cbrt(np.clip(frac, 0, 1)), stem_r)
        return np.where(z >= top, 0.0, r)

    rasters = []
    dem = 25 + 15 * np.exp(-(R / 3000.0) ** 2) + g.normal(0, 1.0, R.shape)
    rasters.append(write_geotiff(folder / "dem_ft.tif", dem, x0, y0, cell, crs=SCENE_CRS))
    horizons = [("Pliocene", -900.0, 500.0), ("Miocene_A", -2600.0, 1400.0),
                ("Miocene_B", -5200.0, 2200.0), ("Oligocene", -8600.0, 3000.0),
                ("Eocene", -12500.0, 3400.0)]
    for name, z0, up in horizons:
        z = z0 + up * np.exp(-(R / 5500.0) ** 2) + 0.004 * (X - cx) + g.normal(0, 3.0, R.shape)
        z = np.where(R < salt_radius(z), np.nan, z)          # pierced by the salt
        rasters.append(write_geotiff(folder / f"{name}_202601.tif", z, x0, y0, cell, crs=SCENE_CRS))

    # top of salt: a shell (dome, overhang underside, stem), open at the base
    tos = diapir_points(c=(cx, cy), top=top, base=base, stem_r=stem_r, cap_r=cap_r,
                        overhang_z=ov, n=120000, seed=seed)
    # caprock: a surface 150-400 ft above the crest of the salt
    m = (tos[:, 2] > -2600) & (np.hypot(tos[:, 0] - cx, tos[:, 1] - cy) < 1900)
    cap = tos[m].copy()
    cap[:, 2] += 250 + 120 * np.cos(np.hypot(cap[:, 0] - cx, cap[:, 1] - cy) / 400.0)
    # two caverns in the stem: sonar shots (points) and an STL mesh
    son = sonar_points(c=(cx - 650.0, cy, -6400.0), r=55.0, height=1300.0, dz=20.0, dazi=7.5)
    V, F = sphere_mesh(c=(cx + 650.0, cy, -6900.0), r=1.0, nu=64, nv=32, scale=(65.0, 65.0, 800.0))
    stl = write_stl(folder / "cavern_2.stl", V, F)
    lines = {"A": [(401500.0, cy), (418500.0, cy)],
             "B": [(403000.0, 3303000.0), (cx - 200.0, cy - 300.0), (417000.0, 3317500.0)]}
    wells = [dict(name="Cavern-1", x=cx - 650.0, y=cy, top=30.0, base=-7100.0),
             dict(name="Cavern-2", x=cx + 650.0, y=cy, top=30.0, base=-7700.0),
             dict(name="Dry hole", x=405500.0, y=cy + 60.0, top=25.0, base=-11000.0)]
    return dict(crs=SCENE_CRS, zunits="ft", rasters=rasters, stl=str(stl),
                points={"top_of_salt": tos, "caprock_top": cap, "cavern_1_sonar": son},
                lines=lines, wells=wells)
