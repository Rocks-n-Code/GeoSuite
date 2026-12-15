"""Command line: sample surfaces along section lines, write GeoPackage, CSV and figures.

Examples
  # straight line between two points, all *_Lv4nearest_3.tif in a folder, sorted by elevation
  xsec --from 401000,4740000 --to 409000,4744000 --raster-dir GIS/Geotiffs --glob "*_Lv4nearest_3.tif" --out out

  # every line in a GeoPackage (named by its 'name' field), a 400 ft swath averaged from 9 paths
  xsec --lines xs_lines.gpkg --name-field name --rasters dem.tif:dem B5a.tif B5a_b.tif \
       --scale dem=3.28084 --lines-only dem --step 50 --swath 400 --swath-n 9 --ve 5 --out out

  # salt dome: top-of-salt points as a body closed at the base that cuts the horizons,
  # caprock points as a surface trace, cavern STLs cut by the section plane
  xsec --lines xs.gpkg --rasters H1.tif H2.tif --points tos.shp:body:close:cut caprock.gpkg:surface \
       --mesh cav1.stl cav2.stl --slab 50 --out out
"""
from __future__ import annotations

import argparse
import glob
import os
import sys
from pathlib import Path


def _surfaces(a):
    from .sample import Surface
    specs = []
    if a.rasters:
        for r in a.rasters:
            # path or path:name  (a Windows drive colon is at index 1, so split on the last ':' past it)
            p, name = r, None
            k = r.rfind(":")
            if k > 1:
                p, name = r[:k], r[k + 1:]
            specs.append(Surface(p, name))
    if a.raster_dir:
        files = sorted(glob.glob(os.path.join(a.raster_dir, a.glob)))
        specs += [Surface(f) for f in files]
    if not specs:
        sys.exit("give --rasters and/or --raster-dir")
    for kv in a.scale or []:
        n, v = kv.split("=")
        for s in specs:
            if s.name == n:
                s.z_scale = float(v)
    for kv in a.offset or []:
        n, v = kv.split("=")
        for s in specs:
            if s.name == n:
                s.z_offset = float(v)
    return specs


def _split_spec(spec):
    """'C:/x/a.shp:body:close' -> ('C:/x/a.shp', ['body', 'close']) (a drive colon is kept)."""
    drive = spec[:2] if len(spec) > 1 and spec[1] == ":" else ""
    parts = spec[len(drive):].split(":")
    return drive + parts[0], [f.lower() for f in parts[1:] if f]


def _clouds(a, crs):
    """[(name, (x, y, z), mode, close, cut)] from --points specs."""
    import geopandas as gpd
    import numpy as np
    out = []
    for spec in a.points or []:
        path, flags = _split_spec(spec)
        mode = next((f for f in flags if f in ("body", "surface", "horizon", "points")), "body")
        g = gpd.read_file(path)
        if g.crs is not None:
            g = g.to_crs(crs)
        g = g[~g.geometry.is_empty & g.geometry.notna()]
        x, y = g.geometry.x.to_numpy(), g.geometry.y.to_numpy()
        if a.z_field:
            z = g[a.z_field].to_numpy(float)
        elif g.geometry.has_z.all():
            z = np.array([p.z for p in g.geometry])
        else:
            sys.exit(f"{path}: points have no Z; give --z-field")
        out.append((Path(path).stem, (x, y, z), mode, "close" in flags, "cut" in flags))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="xsec", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_argument_group("section paths (one of)")
    g.add_argument("--lines", help="OGR file of section lines (gpkg, shp...)")
    g.add_argument("--layer")
    g.add_argument("--name-field", help="field naming each line (default A, B, C...)")
    g.add_argument("--from", dest="p0", help="x,y start of a straight section")
    g.add_argument("--to", dest="p1", help="x,y end of a straight section")
    g.add_argument("--name", default="A", help="name for a --from/--to section")
    g.add_argument("--crs", help="CRS of --from/--to or to reproject --lines to "
                                 "(default: the first raster's CRS)")
    g.add_argument("--extend", type=float, default=0.0, help="extend each line at both ends by this distance")

    g = ap.add_argument_group("surfaces")
    g.add_argument("--rasters", nargs="+", help="GeoTIFFs, top to bottom; 'path:name' to name one")
    g.add_argument("--raster-dir")
    g.add_argument("--glob", default="*.tif")
    g.add_argument("--order", choices=["given", "z"], default=None,
                   help="surface order; default: given for --rasters, z (mean elevation) for --raster-dir")
    g.add_argument("--scale", nargs="+", metavar="NAME=F", help="multiply a surface's values, e.g. dem=3.28084")
    g.add_argument("--offset", nargs="+", metavar="NAME=DZ", help="add to a surface's values")
    g.add_argument("--keep-zero", action="store_true", help="don't treat raster value 0 as no data")

    g = ap.add_argument_group("point clouds and meshes")
    g.add_argument("--points", nargs="+", metavar="PATH[:MODE[:close][:cut]]",
                   help="point layers (Point Z, or 2D with --z-field). MODE: body (default; points + "
                        "outline), surface (points + trace), horizon (trace joins the horizon stack), "
                        "points. 'close': close the body along the base of the section; 'cut': "
                        "horizons stop at the body (salt)")
    g.add_argument("--z-field", help="elevation field of 2D point layers")
    g.add_argument("--slab", type=float, default=0.0,
                   help="half-width of the slab of points projected onto the section (default 1 %% of length)")
    g.add_argument("--trace-stat", choices=["median", "mean", "max", "min"], default="median")
    g.add_argument("--mesh", nargs="+", metavar="PATH[:cut]",
                   help="STL / GOCAD .ts / OBJ meshes in --crs, cut by the section plane")
    g.add_argument("--mesh-crs", help="CRS of the mesh coordinates if not --crs (e.g. EPSG:32615)")
    g.add_argument("--mesh-z-scale", type=float, default=1.0)

    g = ap.add_argument_group("sampling")
    g.add_argument("--step", type=float, help="station spacing (default: raster cell size)")
    g.add_argument("--method", choices=["bilinear", "nearest"], default="bilinear")
    g.add_argument("--swath", type=float, default=0.0, help="width of a band averaged across the path")
    g.add_argument("--swath-n", type=int, default=9, help="parallel paths across the swath")
    g.add_argument("--stat", choices=["mean", "median"], default="mean")

    g = ap.add_argument_group("clean-up")
    g.add_argument("--no-project", action="store_true", help="don't fill gaps by hanging off neighbours")
    g.add_argument("--allow-crossing", action="store_true", help="don't clip surfaces to stratigraphic order")
    g.add_argument("--smooth", type=float, default=0.0, help="Savitzky-Golay window in map units")
    g.add_argument("--lines-only", nargs="+", default=[], metavar="NAME",
                   help="surfaces that are lines only: not filled, not projected, not clipped (e.g. dem)")
    g.add_argument("--min-thickness", type=float, default=0.0, help="thinner units are not polygonised")

    g = ap.add_argument_group("output")
    g.add_argument("--out", default="xsec_out", help="output folder")
    g.add_argument("--gpkg", default="xsec.gpkg", help="GeoPackage file name in --out")
    g.add_argument("--fig", nargs="*", default=["svg", "png"], help="figure formats ('' for none)")
    g.add_argument("--ve", type=float, default=1.0, help="vertical exaggeration (0 = auto)")
    g.add_argument("--styles", help="JSON {surface: [line colour, fill colour]}")
    g.add_argument("--wells", help="point file of wells to post on the sections")
    g.add_argument("--well-name-field")
    g.add_argument("--well-max-offset", type=float)
    g.add_argument("--well-top-field")
    g.add_argument("--well-base-field")
    g.add_argument("--figsize", help="w,h inches (default: from section length, relief and VE)")
    g.add_argument("--zunits", choices=["ft", "m"], default="ft", help="elevation unit of the surfaces")
    g.add_argument("--dist-scale", type=float,
                   help="map distance -> zunits factor (default from the CRS: metres with ft surfaces = 3.28084)")
    a = ap.parse_args(argv)

    from . import (add_surface_trace, cut_by_bodies, cut_mesh, dist_factor, enforce_order,
                   extend_line, load_styles, plot_section, project_gaps, read_lines, read_mesh,
                   sample_section, slice_cloud, smooth, straight_line, to_csv, to_geopackage,
                   transform_mesh)
    from .clouds import outline_rings
    from .plot import section_limits
    from .sample import raster_crs

    surfaces = _surfaces(a) if (a.rasters or a.raster_dir) else []
    if not surfaces and not (a.points or a.mesh):
        sys.exit("give --rasters / --raster-dir, --points or --mesh")
    order = a.order or ("z" if a.raster_dir else "given")
    crs = a.crs or (raster_crs(surfaces[0].path) if surfaces else None)
    if crs is None:
        sys.exit("give --crs when there are no rasters")
    clouds = _clouds(a, crs)
    meshes = []
    for spec in a.mesh or []:
        p, flags = _split_spec(spec)
        m = read_mesh(p)
        m = transform_mesh(m, a.mesh_crs, crs if a.mesh_crs else None, z_scale=a.mesh_z_scale)
        meshes.append((Path(p).stem, m, "cut" in flags))

    if a.lines:
        lines = [(n, l) for n, l, _ in read_lines(a.lines, a.layer, a.name_field, to_crs=crs)]
    elif a.p0 and a.p1:
        lines = [(a.name, straight_line([float(v) for v in a.p0.split(",")],
                                        [float(v) for v in a.p1.split(",")]))]
    else:
        sys.exit("give --lines or --from/--to")

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    styles = load_styles(a.styles) if a.styles else None
    wells = None
    if a.wells:
        import geopandas as gpd
        wells = gpd.read_file(a.wells)

    secs = []
    for name, line in lines:
        if a.extend:
            line = extend_line(line, a.extend)
        step = a.step or (None if surfaces else line.length / 500.0)
        sec = sample_section(line, surfaces, name=name, crs=crs, step=step, swath=a.swath,
                             swath_n=a.swath_n, stat=a.stat, method=a.method,
                             null_values=() if a.keep_zero else (0.0,), order=order)
        k = a.dist_scale or dist_factor(crs, a.zunits)
        slab = a.slab or 0.01 * sec.path.length
        late = []
        for cname, (x, y, z), mode, close, cuts in clouds:
            m = "surface" if mode == "horizon" else ("points" if (mode == "body" and close) else mode)
            cs = slice_cloud(sec.path, x, y, z, slab, name=cname, mode=m, k=k,
                             trace_step=max(float(sec.dist[1] - sec.dist[0]) if len(sec.dist) > 1 else slab,
                                            slab / 2), trace_stat=a.trace_stat)
            if mode == "horizon" and cs.trace_d is not None:
                add_surface_trace(sec, cs)
                cs.trace_d = cs.trace_z = None
            if mode == "body" and close:
                late.append(cs)
            sec.clouds.append(cs)
        for mname, m, _ in meshes:
            sec.meshes.append(cut_mesh(sec.path, m, name=mname))
        if late:
            base = section_limits(sec)[0]
            for cs in late:
                cs.mode = "body"
                cs.outlines, cs.holes = outline_rings(cs.d, cs.z, k=k, close_base=True, base_z=base,
                                                      d_range=(0.0, sec.path.length))
        if not a.no_project:
            project_gaps(sec, skip=a.lines_only)
        cutters = [c[0] for c in clouds if c[4]] + [m[0] for m in meshes if m[2]]
        if cutters:
            cut_by_bodies(sec, bodies=cutters, skip=a.lines_only)
        if a.smooth:
            smooth(sec, a.smooth)
        if not a.allow_crossing:
            enforce_order(sec, skip=a.lines_only)
        secs.append(sec)
        to_csv(sec, out / f"{name}_stations.csv")
        if a.fig and any(a.fig):
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            fig, _ = plot_section(sec, styles=styles, ve=a.ve, lines_only=a.lines_only,
                                  unit_kw=dict(min_thickness=a.min_thickness),
                                  wells=wells, well_name_field=a.well_name_field,
                                  well_max_offset=a.well_max_offset,
                                  well_top_field=a.well_top_field, well_base_field=a.well_base_field,
                                  zunits=a.zunits, dist_scale=a.dist_scale,
                                  figsize=tuple(float(v) for v in a.figsize.split(",")) if a.figsize else None)
            for ext in a.fig:
                if ext:
                    fig.savefig(out / f"{name}.{ext}", dpi=200, bbox_inches="tight")
            plt.close(fig)
        nproj = {n: int(m.sum()) for n, m in sec.filled.items() if m.any()}
        print(f"{name}: {line.length:.0f} long, {len(sec.dist)} stations, {len(sec.names)} surfaces"
              + (f", projected stations {nproj}" if nproj else ""), flush=True)

    gp = to_geopackage(secs, out / a.gpkg,
                       unit_kw=dict(min_thickness=a.min_thickness, exclude=tuple(a.lines_only)))
    print(f"wrote {gp}")


if __name__ == "__main__":
    main()
