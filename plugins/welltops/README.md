# Well Tops (QGIS plugin)

Pick formation tops on depth-registered raster well logs and LAS curves in a
zoomable log cross section. Tops are saved to a GeoPackage (x, y, MD, KB, elevation) that
**Surface Grid** turns into GeoTIFF surfaces, which **Xsec** uses for cross
sections and 3D models.

## Quick start

1. Set a **projected** project CRS (UTM, State Plane).
2. Open the dock: toolbar button *Well Tops* (or Vector > Well Tops).
3. **Data**
   - *Tops file*: **New…** creates a tops GeoPackage in the project CRS;
     **Open…** reopens one.
   - *Well spots*: a point layer of wells. Choose its *API field* and
     *Name field*. Common names (API_NUMBER, API, UWI…) are found
     automatically.
   - *Log folders*: folders with depth-registered logs, then **Rebuild index**. Every
     subfolder is scanned too, so add a parent once (e.g. a `Raster` folder with its county
     folders, or a library folder with `<county>\image.tif + .lic`). The message after the
     scan says how many images in those folders have no calibration.
     It reads:
     - LogVision output (`summary.jsonl` or per-image `*.json.gz`);
     - images with a Petra `.LIC` or MJ/GeoGraphix `.DRA` file next to them.
       Hand-made calibrations take precedence over LogVision's;
     - LAS 2.0 files (`*.las`). The API comes from a 10/12/14-digit file-name prefix
       (KGS: `1505510016_<id>.las`), else the API/UWI header. Only headers are read
       while indexing; unchanged files are not read again on the next rebuild.
   - **Wells with logs: add / refresh** adds a layer of the wells that have
     registered logs or LAS files.
   - *Reference tops*: tops from elsewhere (e.g. the KGS `ks_tops.txt`, a company
     export, picks from another machine). They are drawn as ticks on the logs and can
     be copied as starting picks. Readable: delimited text (comma, tab, `;`, `|`),
     GeoPackage / SQLite layers, and anything else GDAL opens as a table (shapefile,
     dBASE, Excel `.xlsx`, `.ods`). **+** adds files (several at once) and asks for
     the columns: API, formation name, top depth (MD), and optionally base depth and
     source, pre-filled from the column names, with the first rows shown. A table
     with **one row per well** and no formation column (e.g. salt top and base per
     well) gives its picks a name you type; a base column adds "<name> base". For a
     GeoPackage, select one or more layers. *Only rows where* keeps rows whose
     column has one of the listed values (e.g. `confidence` in `high, medium`).
     Double-click a listed source to change its columns; **−** removes the selected
     ones. All listed sources are used together; a top from a source without a
     source column is labelled with the file (and layer) name. A source that can't
     be read is shown in red with the reason, and the others still load.
4. **Elevation (KB)**. The depth reference of each well comes from:
   - a field in any layer matched by API (e.g. the well layer's ELEVATION
     with ELEV_REF), or otherwise
   - a DEM layer, or USGS 3DEP ground elevation (online, US only),
   - plus the *KB above ground* offset.

   The source is stored with every pick. Right-click a log > KB > *Set KB…*
   to type one in.
5. **Tops**: **Add…** a name, or **From reference…** to choose names from
   the reference file. Double-click the colour swatch to change the colour,
   or the name to rename. The selected row is the *active top*.
6. **Section**: **Pick wells on map**, then click wells in order (wells with
   logs win when several are close). Right click or Esc stops. Drag the list
   to reorder. **Save** keeps the well order in the tops file.

   Or **Box → section**: drag a box on the map. The wells with logs inside it
   are projected at right angles onto the centre line of the box's long axis,
   ordered along it and spaced by their distance along it. The line and the
   projection ticks are drawn on the map, and a saved section keeps the line.
7. **Zone** column of the tops table: tick the tops the logs should reach
   (none ticked = the active top). A log is flagged *out of zone* when none of
   its depth ranges comes within 100 ft (plus twice the estimate's spread) of
   where the top is expected: the well's own pick, else its reference top, else
   an inverse-distance estimate from picks and reference tops of the nearest
   wells within 25 km (at least 3), converted to MD with the well's KB.

## The log section

- **Datum**: *Subsea Z* (default; elevation = KB − MD), *Measured depth*, or
  *Flatten on surface* (a raster of an existing surface; logs hang relative
  to it).
- **Spacing**: equal, or by the distance between wells. **Width** sets the
  log column width.
- Correlation lines are **solid** between wells that both have a pick and
  **dashed** through wells without one. Dashed lines are interpolated
  between picks, and carried flat past the ends.

| Action | Does |
| --- | --- |
| Click a log | pick the active top (moves an existing pick) |
| Drag a pick | move it |
| Drag elsewhere, middle button | pan |
| W / A / S / D | scroll up / left / down / right (Shift: half a screen) |
| Wheel | scroll |
| Shift + wheel | scroll sideways |
| Ctrl + wheel | zoom depth |
| Ctrl + Shift + wheel | zoom width |
| Alt + wheel | zoom both ways |
| Overview (bottom right) | click to jump, drag the red box to move; *Overview* in the toolbar hides it |
| F11 / Esc | full screen on / off |
| Right click | pick menu (delete, quality, comment), choose another log or section, LAS file, status, KB, remove well |
| C | mark the well under the cursor checked / not checked |
| 1–9 | choose the active top |
| Tab / Shift+Tab | next / previous top |
| Del | delete the pick under the cursor |
| F | fit |
| Ctrl+Z / Ctrl+Y | undo / redo |

Every change is written to the GeoPackage at once. The `tops` layer is added
to the project, coloured by top.

The section window's title bar has **help, minimize, full screen, float/dock
and close** buttons. Docked, minimize rolls it up to the title bar. Floating,
it is an ordinary window with the system minimize, maximize and close
buttons; **Dock** in its toolbar puts it back. The **?** button opens the full
help.

### LAS curves

**Logs** in the section toolbar shows *Raster + LAS* (LAS tracks on the left of
the image), *Raster* or *LAS*. A well with only LAS files gets a column too.
Picking works on either part. The default display is **GR, 0–150 API**.
**LAS display…** sets the tracks: curve (a family such as GR, RESD, RHOB,
NPHI, DT, or a mnemonic), scale, log scale, colour, width and shading, with
presets. A curve whose values hardly use its scale (e.g. 1950s GR in µg
Ra-eq/ton, 0–15) is auto-scaled and the column header says so.

Mnemonics are matched to families with the dictionaries of
[AlasKA](https://github.com/FRI-Energy-Analytics/alaska) (FRI Energy Analytics,
MIT licence; `data/alaska`). The *Aliases* tab lists the section's curves and
their family; change one, or add your own, and it is saved to
`<profile>/welltops/las_aliases.csv` (mnemonic,family), which wins over the
dictionaries.

### Check status

Every well has a status: *not checked*, *in progress* (set by its first
pick), *checked* or *skip*. Set it with **C** or the right-click *Status* menu.
It is shown as a chip in the column header and in the well list, and saved in
the `wells` table with who set it and when.

### Wells with logs

**Wells with logs: add / refresh** makes a layer of the well spots that have
registered logs or LAS files. It holds the API, name, number of logs, best
scale, MD range, log names, the best log's path, the LAS count and curve
families, the status, the zone check and when it was made. It is drawn
**coloured by status** (blue not checked, orange in progress, green checked,
grey skip), **shaped by data** (circle raster, square LAS, diamond both) and
**outlined red** when the logs are likely out of zone for the Zone tops
(orange: some of them). Status changes update it at once. It is saved as the
`wells_with_logs` table of the tops GeoPackage, or of
`<profile>/welltops/wells_with_logs.gpkg` if no tops file is open. The button
rewrites it in place, so its style stays, and every index rebuild refreshes it.

## Depth registration editor

Right-click a log and choose **Edit depth registration…**, or use the
**Registration…** button in the section toolbar. *Open registration file*
in the same menu opens the LIC / DRA in your text editor instead.

The editor shows the whole image. Each registered section is drawn as a box,
the tie points (depth ↔ image row) as red lines, and a green depth grid
computed from the ties lies over the log: it should sit on the log's printed
depth lines.

| Action | Does |
| --- | --- |
| Drag a tie line | move it to another image row (its depth stays) |
| Double-click a tie | edit its depth |
| Double-click in a section | add a tie point (depth suggested from the fit) |
| Double-click outside the sections | start a new section |
| Drag a section edge | move its top, bottom, left or right edge (the last section's bottom too: saved as FOOTERTOP) |
| Shift + drag in a section | slide the whole depth grid |
| Wheel / Ctrl + wheel / Shift + wheel | scroll / zoom / zoom depth only |
| Del, Ctrl+Z, Ctrl+Y, Ctrl+S, F | delete tie, undo, redo, save, fit |

Problems (reversed tie depths, a tie outside its section) are listed under
the panel as links: click one to select the section and zoom to the row.

The panel lists sections and tie points; you can type values in them. Three
or more ties give a misfit for each one, and an RMS. **Shift depths** adds a
constant to every tie of the section. A section with a single tie uses the
scale (in/100 ft) and the image DPI.

**Save** (or Ctrl+S) closes the editor and writes Petra `.LIC` and/or GeoGraphix `.DRA`, marked "Created by Well
Tops". They go beside the file the registration came from, or beside the image.
A file already there is kept once as `<name>.orig` before it is replaced. The
log index and the section update at once, and the edit is kept on every
rebuild. With *Move picks with the image* (the default), picks on that log
keep their place on the image, so their depths change with the registration.

## Notes

- Wells are treated as vertical (TVD = MD).
- Large one-strip TIFFs are decoded once per log section and kept in memory
  (up to 1.5 GB in total, oldest dropped first).
- LAS curves are read when shown and kept in memory (up to 400 MB).
- The log index and the reference-tops index are cached in the QGIS profile
  folder (`welltops/`).
- Third-party data: `data/alaska` (AlasKA mnemonic dictionaries), MIT licence,
  Copyright (c) 2020 FRI Energy Analytics; see `data/alaska/LICENSE`.
- Well Tops: Copyright (C) 2026 Matthew W. Bauer. GPL v2 or later (see `LICENSE`).

GPL v2 or later.
