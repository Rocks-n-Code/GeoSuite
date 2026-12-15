# xsec

Geologic cross sections from gridded surfaces (GeoTIFFs). It samples the surfaces
along a straight line or a user-drawn path, optionally averages a swath of
parallel paths, fills gaps by hanging them off neighbouring surfaces, and
outputs:

- figures (SVG/PNG) with filled units, solid contacts where sampled and dashed
  contacts where projected, path bends, and wells;
- a **GeoPackage** with contacts as `LineString Z` and units as vertical
  **`Polygon Z`** curtains in map coordinates, ready for 3D viewing. It also has
  the same geometry in section space (distance, elevation);
- a station CSV per section.


Also: **3D point clouds** (sonar shots, salt-diapir shells, top of caprock) cut by a
slab around the section, with body outlines or surface traces; **meshes** (STL, GOCAD
TSurf, OBJ) cut exactly by the section plane; horizons **clipped against salt bodies**.
The **QGIS plugin** on the same engine is `plugins/xsec_sections` (user guide in its
README). `python scripts/build.py xsec_sections` copies this engine into the plugin
(`xsec_engine/`, generated: edit `xsec/src/xsec`, not the copy) and builds the zip.

## Install / run

```bash
P=python   # a Python with numpy, shapely, rasterio, geopandas, matplotlib
cd xsec
PYTHONPATH=src $P -m xsec.cli --help          # no install needed
$P -m pip install -e .                        # optional; then the `xsec` command exists
$P tests/test_xsec.py                         # tests (pytest also works)
```

**conda MKL gotcha:** some conda environments have MKL 2026 with an older Intel OpenMP. With
the default threading layer, the first linear-algebra call kills Python
silently (Windows error 0xc06d007f). That covers matplotlib fills,
`np.linalg` and scipy filters. `import xsec` sets
`MKL_THREADING_LAYER=TBB`, which fixes it as long as xsec is imported
**before numpy**. In a notebook, put `import xsec` first, or run
`setx MKL_THREADING_LAYER TBB` once.

## Command line

```bash
G=path/to/gis
# straight section between two points (coordinates in --crs)
PYTHONPATH=src $P -m xsec.cli --crs EPSG:26918 --from 240000,4718000 --to 253500,4729000 --name A \
   --rasters $G/dem_10m_L_UTM_m.tif:dem --scale dem=3.28084 \
   --raster-dir $G/Geotiffs --glob "*_202412_Lv4nearest_3.tif" \
   --lines-only dem GRhigh --step 50 --swath 300 --ve 5 \
   --styles styles.json --out out

# every line in a GIS file (user-drawn polylines), named by a field
... --lines xs_lines.gpkg --name-field name ...
```

| option | meaning |
|---|---|
| `--lines` / `--layer` / `--name-field` | section paths from any OGR file. Lines are named A, B, C… by default. Lines are reprojected to `--crs`. |
| `--from x,y --to x,y` | one straight section |
| `--crs` | working CRS. The default is the first raster's CRS, so set it when that raster is a lat/lon DEM. |
| `--extend D` | extend the line ends by D |
| `--rasters a.tif b.tif:name` | surfaces top to bottom. Each name defaults to the file name up to a `_YYYYMM` tag. |
| `--raster-dir` + `--glob` | every matching file, sorted by mean elevation |
| `--scale dem=3.28084`, `--offset n=dz` | unit conversion per surface |
| `--keep-zero` | by default a raster value of 0 means "no surface" (old-notebook convention) |
| `--step` | station spacing. The default is the raster cell size. |
| `--method bilinear\|nearest` | how each raster is sampled |
| `--swath W --swath-n N --stat mean\|median` | average N parallel paths across a band W wide. The ±1σ spread is drawn as a light band. |
| `--no-project` | don't fill gaps by hanging off neighbouring surfaces |
| `--allow-crossing` | don't clip surfaces into stratigraphic order |
| `--smooth W` | Savitzky-Golay window in map units |
| `--lines-only dem GRhigh` | surfaces drawn as lines only: not projected, clipped or polygonised |
| `--min-thickness` | don't polygonise slivers thinner than this |
| `--ve`, `--zunits ft\|m`, `--dist-scale` | vertical exaggeration. Distance is converted to the elevation unit from the CRS (UTM metres with ft surfaces gives ×3.28084), so the VE is true. |
| `--styles s.json` | `{"B5a": ["blue", "#0000ff7f"], ...}`: line colour and fill colour. A unit is filled with its top surface's fill colour. |
| `--points a.shp:body:close:cut b.gpkg:surface` | point clouds: MODE body / surface / horizon / points; `close` closes a body along the base of the section, `cut` stops horizons at it (salt). `--z-field` for 2D points, `--slab` half-width, `--trace-stat` |
| `--mesh cav.stl[:cut]` | STL / .ts / .obj meshes cut by the section plane; `--mesh-crs`, `--mesh-z-scale` |
| `--wells pts.shp --well-name-field --well-max-offset --well-top-field --well-base-field` | post wells near the line as sticks |

## Python

```python
import xsec                      # first, before numpy (see gotcha)
from shapely import LineString

line = LineString([(242000, 4728500), (246000, 4722000), (250000, 4721500)])
surfs = [xsec.Surface("dem_10m_L_UTM_m.tif", "dem", z_scale=3.28084),
         "Onondaga_202412_Lv4nearest_3.tif", "Bertile_202412_Lv4nearest_3.tif"]
sec = xsec.sample_section(line, surfs, name="B", crs="EPSG:26918", step=30, swath=150, order="z")
xsec.project_gaps(sec, skip=["dem"])
xsec.enforce_order(sec, skip=["dem"])
xsec.to_geopackage([sec], "xsec.gpkg", unit_kw=dict(exclude=["dem"]))
fig, ax = xsec.plot_section(sec, ve=10, lines_only=["dem"],
                            styles=xsec.load_styles("styles.json"))
sec.to_frame()                   # stations x surfaces table
```

## GeoPackage layers

| layer | geometry | notes |
|---|---|---|
| `lines` | LineString | section path, with length, swath and step |
| `labels` | Point | A / A' at the line ends |
| `contacts` | **LineString Z** | one row per continuous run per surface. `kind` is sampled or projected; also d0/d1 and z stats. |
| `units` | **Polygon Z** | vertical curtain between a top and the next surface. The top edge runs forward and the base edge back. Fields: `unit`/`top`, `base`, `part`, `thick_mean`, `thick_max`, `area` (section-plane area), `pct_projected`. |
| `section_contacts`, `section_units` | 2D, no CRS | x = distance along the section (map units), y = elevation. For CAD or re-plotting. |

The unit curtains are vertical, so they have no area in plan view and 2D
validity checks call them invalid. View them in 3D: QGIS 3D map view,
ArcGIS Pro scene, or Leapfrog.

## How it works

1. **Stations** are placed every `step` along the path, with the end point
   always included. The path tangent is averaged at bends so swath samples don't
   fold over. Bend positions are kept and drawn as dotted verticals.
2. **Sampling.** Each raster is windowed-read around the samples, reprojected
   if its CRS differs, and nodata and 0 values are masked *before*
   interpolating so holes don't bleed. Then bilinear or nearest sampling is
   applied. For a swath, each station is the mean (or median) of `swath_n`
   samples spread across the band, with the std and sample count kept.
3. **Gap projection** (`project_gaps`): where a surface is missing but the
   nearest surface above it exists, it is drawn at that surface minus their
   mean separation. A second pass does the same off the surface below.
   Projected stations are flagged, drawn dashed, and given `kind=projected`.
4. **Order** (`enforce_order`): each surface is clipped so it never rises above
   the one over it. Pinch-outs become zero thickness and so drop out of the
   polygons.
5. **Contacts and units** are built from continuous finite runs.
