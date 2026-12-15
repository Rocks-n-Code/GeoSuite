# GeoSuite for QGIS: installing and getting started

GeoSuite is a set of free QGIS plugins for subsurface work:

```
depth-registered logs  ->  pick tops  ->  grid surfaces  ->  cross sections
  (LIC / DRA / LAS)       (Well Tops)    (Surface Grid)      (Xsec)
```

How the pieces fit together is explained in [README.md](README.md).

- **Well Tops**: shows raster well logs (TIFF/PNG/JPG with a depth
  registration) and LAS curves side by side in a log cross section. You click
  on the logs to pick formation tops. Picks are saved to a GeoPackage.
- **Surface Grid**: turns the picks into GeoTIFF surfaces (TIN, kriging,
  splines, IDW…) with cross-validation.
- **Xsec Cross Sections**: cross sections through the surfaces, point clouds
  (sonar, salt shells) and meshes (STL, GOCAD, OBJ), as figures and 3D layers.

All three are experimental (Well Tops 0.2.0, Surface Grid 0.1.0, Xsec 0.1.0).
Keep a backup of your tops GeoPackage, and report problems on
[GitHub](https://github.com/Rocks-n-Code/GeoSuite/issues).

---

## 1. What you need

| | |
| --- | --- |
| QGIS | 3.28 or newer. Tested on QGIS 3.36 on Windows 11. The standard Windows installer (OSGeo4W or the standalone one) already has everything the plugins need: numpy, scipy, Pillow, GDAL. On macOS or Linux, make sure QGIS's Python has `scipy` and `Pillow`. |
| A projected CRS | e.g. UTM or State Plane. Picking and gridding work in map units. |
| Well spots | A point layer of wells with an API / UWI field (10, 12 or 14 digits, dashes allowed). Kansas: the KGS wells layer. |
| Logs (one or both) | **Raster logs** with a depth registration file next to each image: Petra `.LIC` (NeuraLog, Petra) or GeoGraphix / MJ `.DRA`. LogVision output (`summary.jsonl`, `*.json.gz`) also works. **LAS 2.0 files**: the API comes from a file name that starts with the API (`1505510016_xxx.las`, as KGS names them) or from the API/UWI line in the header. |
| KB elevation | A field matched by API (e.g. the KGS wells layer's `ELEVATION` + `ELEV_REF`), a DEM, or USGS 3DEP online (US only). |
| Reference tops (optional) | Tops from elsewhere, shown as ticks on the logs: the KGS tops download (`ks_tops.txt`), a CSV/TXT export, GeoPackage layers, a shapefile or an Excel sheet. One row per pick (with a formation column) or one row per well (top and base depth columns). You choose the columns when you add it. You can add several. |

---

## 2. Install

You will get three zip files: `welltops-0.2.0.zip`, `surfacegrid-0.1.0.zip` and
`xsec_sections-0.1.0.zip`. **Do not unzip them.** Install only the ones you need.

1. Start QGIS.
2. **Plugins > Manage and Install Plugins… > Install from ZIP**.
3. Click **…**, choose `welltops-0.2.0.zip`, then **Install Plugin**. Accept
   the warning about plugins from untrusted sources.
4. Do the same for `surfacegrid-0.1.0.zip` and `xsec_sections-0.1.0.zip`.
5. Check them under the **Installed** tab. They are marked experimental. If
   you can't find them, tick *Show also experimental plugins* in **Settings**
   of the same window.
6. You should now see:
   - a **Well Tops** button on the Plugins toolbar, and **Vector > Well Tops**;
   - **Surface Grid** in the Processing Toolbox (**Processing > Toolbox**) and in **Raster > Surface Grid**;
   - an **Xsec** button on the Plugins toolbar, **Raster > Xsec**, and *Xsec cross sections* in the Processing Toolbox.

**Update:** install the newer zip the same way; it replaces the old version.
Restart QGIS afterwards. Your tops GeoPackages, settings and aliases are kept.

**Uninstall:** Manage and Install Plugins > Installed > select > *Uninstall
Plugin*.

Manual install (if Install from ZIP is blocked): unzip into
`%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\` so that you get
`...\plugins\welltops\metadata.txt`, then restart QGIS and enable it in
Manage and Install Plugins > Installed.

---

## 3. First session, step by step

### 3.1 Project and data

1. New QGIS project. Set a **projected** CRS (bottom-right corner of the QGIS
   window), e.g. NAD83 / UTM 14N (EPSG:26914) for western Kansas.
2. Add your **well spots** layer. A filter on it (e.g. one county) makes the
   steps below faster.
3. Click **Well Tops** on the toolbar. The control panel opens.

### 3.2 The Well Tops panel (top to bottom)

1. **Tops file**:
   - **New…** creates a tops GeoPackage, e.g. `my_tops.gpkg`. Everything you
     pick is saved there immediately; there is no Save button for picks.
   - **Open…** reopens an existing one.
2. **Well spots**: choose the layer, then the **API field** and **Name field**.
   Common names (API_NUMBER, API, UWI, LEASE_WELL_NAME…) are chosen
   automatically.
3. **Log folders**:
   - **+** adds a folder. Every subfolder is scanned too, so a parent folder
     with county subfolders only needs adding once. Add the LAS folder the
     same way.
   - **Rebuild index** scans the folders. A big library takes a few minutes
     the first time (about 3 minutes for 22,000 images + 19,000 LAS files);
     later rebuilds take seconds.
   - The line under the list says how many logs and LAS files were found, and
     how many images have no registration file.
4. **Wells with logs: add / refresh** adds a map layer showing which wells
   have logs:
   - **colour** = check status: blue not checked, orange in progress, green
     checked, grey skip;
   - **shape** = data: circle raster, square LAS, diamond both;
   - **red outline** = the logs probably don't reach the tops you are working
     on (see *Zone* below).
5. **Reference tops**: **+** to add one or more tops files. Their tops are
   drawn as small ticks on the logs and help you find the zone.
   - A window asks which columns hold the **API**, the **formation name** and
     the **top depth (MD)**, and optionally a **base depth** and a **source**.
     They are pre-filled from the column names and the first rows are shown.
   - **One row per well** (e.g. a salt top and base per well, no formation
     column): leave *Formation name column* at — and type the *Pick name*.
     A base column adds a second pick, "<name> base".
   - **GeoPackage**: select one or more layers; they get the same columns.
   - **Only rows where**: keep only some rows, e.g. column `confidence`,
     values `high, medium`. The values found in the file are listed under it.
   - **Double-click** a listed file to change its columns; **−** removes it.
6. **Interpreter**: your initials. They are stored with every pick.
7. **Elevation (KB)**: choose the layer and field with KB elevations (or a
   DEM, or 3DEP), and the reference field if there is one (KB / DF / GL).
   *KB above ground* is added when only ground elevation is known.
8. **Tops**:
   - **Add…** a top, or **From reference…** to choose names from the
     reference file(s).
   - Double-click the colour to change it, or the name to rename it.
   - The selected row is the **active top**: the one you pick.
   - The **Zone** column: tick the tops you are working on (see 4.4).

### 3.3 Make a section

Use either:

- **Pick wells on map**: click wells in order on the map. Right click or Esc
  stops. Drag names in the list to reorder; **Reverse** and **Remove** are
  below it.
- **Box → section**: drag a box on the map. All wells with logs inside it
  are projected at right angles onto the centre line of the box's long axis
  and spaced by distance along it. The line is drawn on the map.

**Save** (Section group) stores the well list under a name in the tops file;
**Load** brings it back.

The **section window** opens. You can dock it, float it, or make it full
screen (F11).

---

## 4. Picking tops

### 4.1 Keys and mouse

| Action | Does |
| --- | --- |
| Click on a log | pick the active top there (moves the well's pick if it has one) |
| Drag a pick | move it |
| **Tab / Shift+Tab** | next / previous top |
| 1–9 | choose a top by its row in the Tops list |
| Del (over a pick) | delete it |
| Ctrl+Z / Ctrl+Y | undo / redo |
| **C** (over a well) | mark the well *checked* / not checked |
| **W / A / S / D** | scroll up / left / down / right (hold Shift for half a screen) |
| Wheel / Shift + wheel | scroll up-down / sideways |
| Ctrl + wheel | zoom depth (vertical exaggeration) |
| Ctrl + Shift + wheel | zoom width |
| Alt + wheel | zoom both ways |
| Drag off a pick, or middle button | pan |
| F / *Fit* | whole section; *Zoom to top* zooms to the active top |
| Overview box (bottom right) | click or drag to move around |
| Right click a log | delete / quality / comment on a pick, well status, choose another log or LAS file, edit the depth registration, set the KB, open the files, remove the well |
| **?** (title bar) | the full help |

The toolbar of the section window:
- **Datum**: subsea elevation (default), measured depth, or flattened on a
  surface raster.
- **Spacing**: equal or by distance.
- **Width**: log column width.
- **Logs**: Raster + LAS, Raster only, or LAS only.

Correlation lines are **solid** between wells that both have a pick and
**dashed** through wells without one (interpolated).

### 4.2 LAS curves

- LAS tracks are drawn left of the raster image. Wells with only LAS files
  get a column too, and you pick on them the same way.
- The default display is **GR 0–150**. **LAS display…** (section toolbar)
  sets the tracks: curve family (GR, SP, CAL, RESD, RESM, RESS, RHOB, NPHI,
  DPHI, DT, PE…) or an exact mnemonic, scale, log scale, colour, width,
  shading. There are presets for common curves.
- Curve names are matched to families with the AlasKA dictionaries. If a
  curve isn't recognised, use the **Aliases** tab: give it a family and it is
  remembered (saved in your QGIS profile, `welltops/las_aliases.csv`).
- A curve whose values barely use its scale (e.g. 1950s GR in µg Ra-eq/ton)
  is auto-scaled, and the column header says so.

### 4.3 Tracking which wells are done

Each well has a status: *not checked*, *in progress* (set automatically by
its first pick), *checked*, or *skip* (bad log, out of zone). Use **C** or
right-click > Status. It shows as a small chip in the column header, a mark in
the well list, and the colour in the Wells with logs layer.

### 4.4 Zone check

Tick tops in the **Zone** column. If none are ticked, the active top is used.

For every well, Well Tops works out where each of those tops should be:
1. the well's own pick;
2. otherwise its reference top;
3. otherwise an estimate from the nearest wells (within 25 km).

A well whose logs don't come within 100 ft of that depth is flagged **out of
zone** (red text in the column header, red outline on the map). Dotted lines
in the logs show the expected depths not picked yet.

### 4.5 Fixing a depth registration

Right-click a log > **Edit depth registration…** (or *Registration…* in the
section toolbar). The whole image is shown with its sections (blue boxes),
tie points (red lines) and a green depth grid computed from the ties. The
grid should sit on the log's printed depth lines.

- Drag a tie line to another row. Double-click it to change its depth.
- Double-click inside a section to add a tie.
- Drag section edges, the bottom one included.
- Shift-drag slides the whole grid.
- Problems are listed under the panel; click one to zoom to it.
- **Save** (Ctrl+S) writes `.LIC` and/or `.DRA` next to the original and
  closes the editor. The original is kept once as `*.orig`. Picks on that
  log move with the image (you can switch this off).

---

## 5. Grid the tops (Surface Grid)

**Processing Toolbox > Surface Grid > Grid tops to surfaces**:

1. Input: your tops GeoPackage (the `tops` layer).
2. Tops to grid, the method (TIN is the default; ordinary or universal kriging
   for smooth surfaces) and the cell size.
3. *Keep stratigraphic order* stops deeper surfaces from crossing shallower
   ones.
4. Output: one GeoTIFF per top, elevation in feet. The log shows a
   leave-one-out cross-validation (mean error, RMS) for every surface.

**Variogram of points** helps choose the kriging settings.

---

## 6. Cross sections (Xsec)

1. Click **Xsec** on the toolbar (or *Raster > Xsec*). A control panel and a
   section view open.
2. **Section line**: *Draw on map* (click points, right click to finish) or
   *From layer* (a line layer, with a name field).
3. **Inputs**: **+ Rasters** for surfaces (e.g. the Surface Grid GeoTIFFs and a
   DEM), **+ Point layers** for sonar or salt-shell points, **+ Mesh files**
   for STL / GOCAD / OBJ. Use *Sort rasters by elevation*, or the arrows, to
   put the surfaces in order, top first.
4. **Update section**. Hover over the section to see the position on the map.
5. **Export figure…** (SVG/PNG/PDF) or **Export GeoPackage…** (3D layers).

Try it first with *Processing Toolbox > Xsec cross sections > Create salt-dome
demo data*. The full guide is in the plugin's help (*Raster > Xsec > Xsec help*).

---

## 7. Where things are saved

| What | Where |
| --- | --- |
| Picks, well statuses, KBs, saved sections, the Wells with logs layer | your tops GeoPackage. This is the file to back up and share. Its layout is in SCHEMA.md. |
| Panel settings (folders, layers, fields) | the QGIS project (save the project) |
| Log index, reference-tops cache, LAS aliases, list of edited registrations | `%APPDATA%\QGIS\QGIS3\profiles\default\welltops\` (safe to delete; rebuilt as needed) |
| Edited registrations | `.LIC` / `.DRA` next to the image (or next to the file it came from) |

The tops GeoPackage opens in any GIS. The `tops` layer has x, y, MD, KB and
elevation for every pick.

---

## 8. Troubleshooting

- **"no registered logs" when clicking a well**: the well has neither a
  registered image nor a LAS file in the index. Check the API field, add the
  folder, and press *Rebuild index*.
- **Logs don't line up / wrong depths**: check the KB (right-click > KB) and
  the depth registration (right-click > Edit depth registration).
- **A LAS curve isn't shown**: open LAS display… > Aliases and give its
  mnemonic a family, or name the mnemonic directly in the Tracks tab.
- **The section window disappeared**: click *Well Tops* on the toolbar, or
  Vector > Well Tops.
- **Slow first start**: the first log index and the first read of a large
  reference tops file (~30 s for the KGS file) are cached afterwards.
- Error details: **View > Panels > Log Messages**, tab *Well Tops*.

## 9. Limitations

- Wells are treated as vertical (TVD = MD); deviation surveys aren't used yet.
- Depths in feet.
- Experimental. Keep a copy of your tops GeoPackage.

## 10. Licence and credits

Copyright (C) 2026 Matthew W. Bauer. GPL v2 or later. LAS curve aliases from
[AlasKA](https://github.com/FRI-Energy-Analytics/alaska) (MIT licence,
Copyright (c) 2020 FRI Energy Analytics), included in `welltops/data/alaska`.
