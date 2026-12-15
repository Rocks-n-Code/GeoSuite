# GeoSuite

Free, open-source QGIS plugins for subsurface geology: from scanned well logs to
mapped surfaces and cross sections, without a commercial geoscience package.

```
 well logs                 picks                   surfaces                  sections
 ─────────                 ─────                   ────────                  ────────
 raster logs (TIFF)        Well Tops               Surface Grid              Xsec
 + LIC / DRA       ──►     pick formation   ──►    grid the picks    ──►     cross sections through
 LAS curves                tops on a log           into GeoTIFF              the surfaces, point clouds
                           cross section           surfaces                  and 3D meshes
                           │                       │                         │
                           ▼                       ▼                         ▼
                           tops GeoPackage         one GeoTIFF per top       figures + 3D GeoPackage
```

It is written by a working geologist for real projects: salt and storage
studies, geothermal, groundwater, teaching, and anyone else who needs tops and
surfaces but can't justify Petrel, Petra or GeoGraphix. The first data set it
was built around is Kansas (KGS raster logs, LAS files and published tops), but
nothing in it is specific to Kansas.

| Plugin | What it does | Menu | Version |
| --- | --- | --- | --- |
| **Well Tops** | Shows depth-registered raster logs and LAS curves side by side and lets you pick formation tops on them. | Vector › Well Tops | 0.2.0, experimental |
| **Surface Grid** | Grids the picks (or any points) into GeoTIFF surfaces: TIN, kriging, splines, IDW, with cross-validation. | Raster › Surface Grid, Processing Toolbox | 0.1.0, experimental |
| **Xsec Cross Sections** | Cuts cross sections through gridded surfaces, point clouds (sonar, salt shells) and meshes (STL, GOCAD, OBJ). | Raster › Xsec, Processing Toolbox | 0.1.0, experimental |

The three plugins are installed separately and don't import each other. They
work together through ordinary files that any GIS can open, so you can use one
without the others or swap in your own tools at any step.

**Step-by-step instructions for new users: [GETTING_STARTED.md](GETTING_STARTED.md).**

---

## How it works

### 1. Logs and depth registration

A scanned (raster) log is just a picture. To pick a depth on it, the plugin
needs to know which image row is which depth. That is the *depth
registration*: a small text file next to the image that ties image rows to
depths, for each section of the log printed at a different scale.

Well Tops reads the two common formats:

- **Petra `.LIC`** (also written by NeuraLog), and
- **GeoGraphix / MJ `.DRA`**.

Each registered section is a straight line from row to depth (two or more tie
points). If a log has no registration, or a bad one, the built-in
**registration editor** lets you draw it: drag tie lines onto the printed depth
lines, type their depths, and save. Problems such as reversed depths are listed
as links that zoom to the spot. Saved files are ordinary LIC/DRA files, so
Petra and GeoGraphix can read them too.

**LAS 2.0** files need no registration: the depths are in the file. Curve names
are matched to families (gamma ray, resistivity, density...) with the
[AlasKA](https://github.com/FRI-Energy-Analytics/alaska) mnemonic dictionaries
plus any aliases you add. Gamma ray is shown by default, and you can set up
your own tracks.

### 2. Finding the logs for a well

You point Well Tops at one or more **log folders**. It scans them once,
subfolders included, and builds an **index**: every image with a registration
and every LAS file, keyed by the well's **API number**. The index is cached, so
later rebuilds only read new or changed files.

Wells are matched on the first 10 digits of the API (state, county, well), so
`15-159-00002`, `1515900002` and `15159000020000` are the same well. The API
comes from the file name when it starts with one (KGS names files like
`1505510016_355660.tif`) or from the registration or LAS header.

Your **well spots** layer (any point layer with an API field) gives each well
its map position and name.

### 3. Depth, elevation and the section

Logs are measured in depth below the kelly bushing (KB). To line up wells, Well
Tops converts every depth to **elevation = KB − MD**. The KB comes from, in order:

1. a field in any layer matched by API (e.g. the KGS wells layer's elevation
   and its KB/DF/GL reference),
2. a DEM, or USGS 3DEP ground elevation (online, US only), plus a typed
   *KB above ground* offset,
3. a value you type for that well.

The source used is stored with every pick, so you can always tell which KBs
were guessed.

You build a **section** by clicking wells on the map, or by dragging a box:
the wells inside are projected at right angles onto the box's long axis and
spaced by distance along it. The section can hang on subsea elevation,
measured depth, or be flattened on an existing surface.

Wells are treated as vertical; deviation surveys aren't used yet.

### 4. Picking tops

You define the tops you are working on (name and colour), choose one, and
click on a log. The pick is written straight away to your **tops
GeoPackage**, with its x, y, MD, KB, elevation, interpreter and the
registration it was picked on. Correlation lines join the picks across the
section: solid between picked wells, dashed through wells still to do.

Help while picking:

- **Reference tops**: tops from other sources are drawn as small ticks on the
  logs: the KGS public tops, a company export, or picks made on another
  machine. Text (CSV/TXT), GeoPackage layers, shapefiles and Excel sheets all
  work. When you add one you choose which columns hold the API, the name and
  the depth. Tables with one row per pick and tables with one row per well
  (a top and base depth, no formation column) are both supported, and a filter
  such as "confidence is high or medium" keeps only the rows you trust.
- **Zone check**: a log is flagged when it doesn't reach the depth where the
  tops you're working on should be. That depth comes from the well's own picks,
  else reference tops, else an estimate from nearby wells.
- **Check status**: mark wells *in progress*, *checked* or *skip*. The
  status is saved, and the **Wells with logs** map layer is coloured by it,
  so you can see what's left.

The layout of the tops GeoPackage is in [SCHEMA.md](SCHEMA.md). It opens in
any GIS, and it is the file to back up and share.

### 5. Surfaces (Surface Grid)

Surface Grid is a set of Processing algorithms. **Grid tops to surfaces** reads
the tops GeoPackage (or any point layer with a name and a value field) and
writes one GeoTIFF per top, all on the same grid:

- methods: TIN (honours every pick), cubic, linear trend, IDW, thin-plate
  spline, ordinary and universal kriging, and GeoStatsPy kriging or simulation
  if you have it installed;
- *Keep stratigraphic order* stops a deeper surface from crossing the one
  above it;
- every surface gets a leave-one-out cross-validation (mean error, RMS) in the
  log, so you can compare methods;
- **Variogram of points** plots the variogram to help choose kriging
  settings.

### 6. Cross sections (Xsec)

Xsec draws a section along a straight or bent line and samples what lies
under it:

- **surfaces** (GeoTIFFs, e.g. from Surface Grid): sampled along the line or
  averaged over a swath. Gaps are filled by hanging the surface off its
  neighbour, and surfaces are kept in stratigraphic order, so the units fill
  cleanly;
- **point clouds** (sonar shots, salt-dome shells, top of caprock): the points
  within a slab around the line are projected onto it and outlined;
- **meshes** (STL, GOCAD TSurf, OBJ): cut exactly by the section plane, e.g.
  cavern shapes from sonar or a 3D salt model;
- **wells** near the line, posted as sticks.

The section updates live in a dock as you change inputs. It is exported as
SVG/PNG/PDF figures and as a GeoPackage of 3D "curtains" (LineString Z /
Polygon Z) for the QGIS 3D view, plus flat section-space layers for CAD.
Everything is also available as Processing algorithms for batch runs. The
cross-section engine is a plain Python package too (`xsec/`), with a
command line.

### Files that connect the plugins

| File | Written by | Read by |
| --- | --- | --- |
| `.LIC` / `.DRA` next to each log image | NeuraLog, Petra, GeoGraphix, Well Tops' editor | Well Tops |
| `.las` | logging companies, state surveys | Well Tops |
| Reference tops (CSV/TXT, GeoPackage, shapefile, Excel) | state surveys, other software, other machines | Well Tops |
| Tops GeoPackage ([SCHEMA.md](SCHEMA.md)) | Well Tops | Surface Grid, any GIS |
| Surface GeoTIFFs (elevation, ft) | Surface Grid, or any gridding software | Xsec, Well Tops (flatten), any GIS |
| Section GeoPackage and figures | Xsec | QGIS 3D view, CAD, reports |

---

## Installing

**From QGIS (once published):** *Plugins › Manage and Install Plugins*, tick
*Show also experimental plugins* in Settings, then search for **Well Tops**,
**Surface Grid** or **Xsec**.

**From a zip:** *Plugins › Manage and Install Plugins › Install from ZIP* and
choose `welltops-<version>.zip`, `surfacegrid-<version>.zip` or
`xsec_sections-<version>.zip`. Don't unzip them first. Details, updating and
troubleshooting: [GETTING_STARTED.md](GETTING_STARTED.md).

**Requirements:** QGIS 3.28 or newer. Tested on QGIS 3.36, Windows 11. The
plugins use numpy, scipy, Pillow and matplotlib, which the Windows and macOS
QGIS installers include. On Linux, install `python3-scipy`, `python3-pil`,
`python3-matplotlib` and `python3-shapely` if your QGIS lacks them. The only
network access is the optional USGS 3DEP elevation lookup in Well Tops.

## Conventions and limits

- Use a **projected** CRS (UTM, State Plane). Distances and grids are in map
  units.
- Depths and elevations are in **feet**.
- Wells are matched on the **10-digit API**.
- Wells are treated as **vertical** (TVD = MD).
- Everything is experimental. Keep a backup of your tops GeoPackage.

## For developers

```
plugins/welltops        Well Tops plugin (core/ is plain Python: registration, LAS, index, tops readers)
plugins/surfacegrid     Surface Grid plugin (core/gridding.py, core/geotiff.py)
plugins/xsec_sections   Xsec plugin; xsec_engine/ is a generated copy of xsec/src/xsec
xsec/                   the cross-section engine as a Python package + command line (see xsec/README.md)
scripts/build.py        builds the plugin zips into dist/, optionally installs them
tests/                  Well Tops and Surface Grid tests (QGIS Python)
xsec/tests/             engine tests (any Python) and the Xsec plugin test (QGIS Python)
SCHEMA.md               the tops GeoPackage layout
```

Build and install into your default QGIS profile:

```
python scripts/build.py --install          # all plugins; then enable them in the Plugin Manager
python scripts/build.py xsec_sections      # one plugin
python scripts/build.py --share            # dist/GeoSuite-share-<date>.zip for a colleague
```

Edit the Xsec engine in `xsec/src/xsec`. The build copies it into the plugin.

Tests run with QGIS's Python (`python-qgis.bat` on Windows). The Well Tops and
Surface Grid tests use a local Kansas data set (paths at the top of each file).
The Xsec tests make their own synthetic data.

```
set QT_QPA_PLATFORM=windows
"C:\Program Files\QGIS 3.36.2\bin\python-qgis.bat" tests\test_welltops_qgis.py   <outdir>
"C:\Program Files\QGIS 3.36.2\bin\python-qgis.bat" tests\test_surfacegrid_qgis.py <outdir>
"C:\Program Files\QGIS 3.36.2\bin\python-qgis.bat" xsec\tests\test_plugin_qgis.py <outdir>
python xsec\tests\test_xsec.py
python xsec\tests\test_clouds_mesh.py
```

Bugs and ideas: [GitHub issues](https://github.com/Rocks-n-Code/GeoSuite/issues).

## Licence

Copyright (C) 2026 Matthew W. Bauer. GNU GPL v2 or later (see [LICENSE](LICENSE)).

LAS mnemonic dictionaries from [AlasKA](https://github.com/FRI-Energy-Analytics/alaska),
MIT licence, Copyright (c) 2020 FRI Energy Analytics (in `plugins/welltops/data/alaska`).
