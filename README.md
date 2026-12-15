# GeoSuite (working name)

Open geology and geophysics tools for QGIS: a free path from raster logs to
3D models, for geothermal, education, water, storage and everyone else who
can't pay for Petrel, Petra or GeoGraphix.

```
depth-register logs  ->  pick tops  ->  grid surfaces  ->  cross sections & 3D STL
   (LogVision)          (Well Tops)    (Surface Grid)        (Xsec)
```

The plugins are separate and work together through files:

- Calibrations: Petra `.LIC`, MJ/GeoGraphix `.DRA`, LogVision JSON.
- Tops: the GeoPackage in [SCHEMA.md](SCHEMA.md).
- Surfaces: GeoTIFFs in feet.

| Plugin | Folder | Status |
| --- | --- | --- |
| Well Tops | `plugins/welltops` | 0.2, experimental (raster + LAS) |
| Surface Grid | `plugins/surfacegrid` | 0.1, experimental (Processing: *Surface Grid*) |
| Xsec Cross Sections | `C:\scipts\Xsec` | 0.1, experimental |
| LogVision (registration) | `C:\scipts\LogVision` | command line; a QGIS front end is planned |

**New users: read [GETTING_STARTED.md](GETTING_STARTED.md)** (install from the
zips and a first session, step by step).

Build and install:

```
python scripts/build.py --install      # then enable in Plugins > Manage and Install Plugins
python scripts/build.py --share        # dist/GeoSuite-share-<date>.zip to give to a colleague
```

Tests (local Kansas data, QGIS Python):

```
set QT_QPA_PLATFORM=windows
"C:\Program Files\QGIS 3.36.2\bin\python-qgis.bat" tests\test_welltops_qgis.py  <outdir>
"C:\Program Files\QGIS 3.36.2\bin\python-qgis.bat" tests\test_surfacegrid_qgis.py <outdir>
```

Copyright (C) 2026 Matthew W. Bauer. GPL v2 or later.
