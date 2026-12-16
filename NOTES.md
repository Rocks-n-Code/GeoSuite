# GeoSuite – project notes

## Goal (Matt, 2026-12-13)

An open-source geology and geophysics suite of QGIS plugins (in the spirit of Petrel,
Petra and GeoGraphix), given away free: geothermal, education and other fields
can't pay for O&G software. The plugins stay separate and work together:

depth-register logs (LogVision) > pick tops (Well Tops) > grid surfaces (Surface Grid)
> cross sections & 3D STL (Xsec, `C:\scipts\Xsec`).

Kansas comes first, for the Hutchinson Salt Member project. The KGS public tops
(`C:\GIS\KS\ks_tops.txt`, 2.09 M tops on 167 k wells) are the starting picks.

"GeoSuite" is a working name; the real name is Matt's call. Not a git repo yet.

## Status (2026-12-13): v0.1 of both plugins, built in one session

- `plugins/welltops`: log index (LogVision summary.jsonl / json.gz, LIC, DRA), log
  section view (QGraphicsView, image pyramids), top picking, undo, KB sources (field
  by API, DEM, USGS 3DEP via EPQS), reference tops, GeoPackage store (SCHEMA.md),
  saved sections.
- `plugins/surfacegrid`: Processing (gridpoints, gridtops, variogram) and
  `core/gridding.py` (TIN, cubic, trend, IDW, TPS, OK, UK, GeoStatsPy kb2d/sgsim).
- Tests (2026-12-13):
  - `tests/test_welltops_qgis.py`: 8/8 on 6 Finney County wells (subsea and MD
    screenshots, picks, undo/redo, save/load section, 3DEP).
  - `tests/test_surfacegrid_qgis.py`: 5/5 on 1,781 KGS Hutchinson tops (all 7
    built-in methods, gridtops with order, variogram).
- Installed into the default QGIS profile with `scripts/build.py --install`; Matt
  has not opened them in the QGIS GUI yet.
- 2026-12-13, later: the log scan walks every subfolder (county folders) under each
  folder it is given; it no longer skips a subfolder whose results are not in
  `summary.jsonl`; it skips system folders; and it reports images without
  calibration (`D:\KS\Raster` alone: 21,896 images, none calibrated there; with
  `D:\KS\LogVision` added: 10,923 of them still uncalibrated).
- 2026-12-13, later: **depth registration editor** (`regedit.py`, `core/calibedit.py`).
  Right-click a log > Edit depth registration, or the Registration… button. It shows the
  whole image with sections, ties and a depth grid from the fit; you can drag ties and
  edges, Shift-drag to slide, double-click to add a tie or section, and undo. Save
  writes LIC/DRA "Created by Well Tops" beside the source file or the image (an
  existing file is kept once as `.orig`). Saving updates the index, the strips and the
  picks (moved with the image). Edited files are listed in
  `<profile>/welltops/edited_registrations.txt` and read by every rebuild. The scan
  also takes a hand-edited LIC/DRA that is newer than the summary.jsonl covering it,
  and a LIC beats its DRA. The LIC round trip is exact on 40 Finney logs (146
  sections). Test: `tests/test_welltops_qgis.py` 9/9, with the editor saving to the
  test folder only.
- 2026-12-13 ~14:10: Matt moved the LogVision output (json.gz, lic, dra,
  summary.jsonl) into `D:\KS\Raster\<county>`, beside the images.
  `D:\KS\LogVision` is empty now. The log folder to use is `D:\KS\Raster`
  (scan 0.7 s).
- 2026-12-13, later: section window. The title bar (viewdock.TitleBar) has help,
  minimize (rolls up when docked; a floating window minimizes to the taskbar), full
  screen (F11/Esc), float/dock and close. A floating dock becomes a real window
  (`Qt.Window` + min/max/close hints) once the mouse is released, and the Dock button
  puts it back. The help window is `viewdock.HELP_HTML`. New wheel keys: Shift =
  sideways, Alt = zoom both. The overview map (`logview.MiniMap`) sits in the
  bottom-right corner: thumbnails from each strip's coarsest level, pick lines and the
  view box; click or drag to move, toggled with Overview. Wells with logs is now a
  saved `wells_with_logs` table (tops gpkg, or profile gpkg), refreshed in place by
  the button and after every rebuild. Tests 10/10.

- 2026-12-13, evening: Matt's list. All in, tests 15/15
  (`tests/test_welltops_qgis.py`, ~90 s; the LAS test copies the 493 Finney
  LAS into the test folder):
  - Registration editor: the last section's bottom edge can be dragged (it was
    only offered when another section followed); saved as LIC
    `FOOTERTOP/FOOTERBOTTOM` and read back by both readers. Problems are links
    (`EditCal.problems_at`) that select the section and zoom to the row.
  - Check status per well (`wells.status`: '', in progress, checked, skip). The
    first pick sets *in progress*. Shown as a header chip and in the well list;
    set with C or right-click > Status.
  - LAS: `core/las.py` (header/data reader, no lasio), `core/lasdisplay.py`
    (tracks; default GR 0-150), `lasdialog.py` (tracks + aliases). Aliases come from
    AlasKA (`data/alaska`, MIT) plus `<profile>/welltops/las_aliases.csv`; COND is
    forced to conductivity (AlasKA files it as resistivity). Index VERSION 3 holds
    the LAS headers; a rebuild reuses unchanged ones (`previous=`). Full KS:
    `D:\KS\Raster` + `D:\KS\LAS` takes 160 s the first time and ~1 s after;
    19,063 LAS files on ~16k wells. The file-name API wins, because ~3 % of KGS
    headers have malformed API values.
  - Zone check (`core/zone.py`): the expected MD of each Zone top comes from the
    pick, else the reference top, else IDW of 8 neighbours within 25 km; out = no
    log interval within 100 ft + 2·spread. Finney: 552 in, 120 out.
  - Wells with logs: categorized by status, shape by data, red/orange outline by
    zone (style version 2, so an old layer is restyled once).
  - Box → section (`maptools.BoxTool`, `plugin.section_from_box`): projected onto
    the long axis; the line is kept in the project and in saved sections.
  - Matt's log folders should be `D:\KS\Raster` and `D:\KS\LAS`.

- 2026-12-14: Save in the registration editor also closes it (`save_and_close`;
  `save()` still only saves). The LAS display… button and menu entry opened
  nothing: Qt passed `checked=False` into `las_display_dialog(run)`; they're now
  connected through lambdas. Reference tops is now a list (+/−) of files
  merged by `RefTops.load_many`; a row with no source gets the file name. Tab /
  Shift+Tab cycle the active top (`LogView.cycleTop`). `GETTING_STARTED.md` (install
  + first session) and `build.py --share` make `dist/GeoSuite-share-<date>.zip`
  for colleagues. Tests 16/16.

- 2026-12-14, later: WASD scrolls the section (Shift: half a screen). The view
  accepts ShortcutOverride for its single keys, so QGIS shortcuts can't take them.
  Prepared for plugins.qgis.org:
  - icon.png (128 px from the SVG); categories Vector (Well Tops) and Raster
    (Surface Grid); menus moved to Vector > Well Tops and Raster > Surface Grid;
  - `about` names the Python dependencies and the 3DEP web call;
  - Bandit Highs/Mediums fixed: sha1 `usedforsecurity=False`; SQL `UPDATE/DELETE`
    replaced by OGR filters (`TopsStore._delete_where`); 3DEP through
    `QgsBlockingNetworkRequest` (uses the QGIS proxy);
  - only Bandit Lows left (try/except/pass), no secrets, no critical flake8;
  - zips checked: one folder, LICENSE, no hidden or binary files, 122 KB and 25 KB.
  Tests: Well Tops 16/16, Surface Grid 5/5.
  Still to do before upload:
  - metadata filled 2026-12-14: github.com/Rocks-n-Code/GeoSuite (homepage,
    repository, tracker /issues), email bauer@agapito.com (changed 2026-12-16 to matthew.w.bauer.pg@gmail.com, see below), copyright Matt.
    Code pushed to main 2026-12-14 (commit 5e19b5d, over HTTPS: no SSH key here);
  - no OSGeo ID needed: plugins.qgis.org login takes GitHub/GitLab/Google;
  - qgisMaximumVersion is left empty (= 3.99). For "QGIS 4 Ready" the code needs
    Qt6 work first (scoped enums, exec_); then set it to 4.99.
- 2026-12-14, evening:
  - **Xsec joined the suite** (Matt): engine `xsec/src/xsec` (+ `xsec/pyproject.toml`,
    `xsec/README.md`, tests in `xsec/tests`), plugin `plugins/xsec_sections`.
    `scripts/build.py` copies the engine into `xsec_engine/` before zipping (replaces
    Xsec's build_plugin.py). Client example lines were *not* copied;
    they stay in `C:\scipts\Xsec\examples`. Xsec's history and ideas: `C:\scipts\Xsec\NOTES.md`.
    Prepared like the others: Raster menu, category Raster, icon.png, metadata links.
    Fixed two flake8 F821 (critical on plugins.qgis.org): figure export of several
    sections called `qio` without importing it (NameError); `LineString` annotation.
    Tests: engine 6 + 15, plugin 6/6.
  - **Reference tops from any table** (Matt had picks from another machine:
    a Hutchinson salt picks CSV, one row per well with
    top_md/base_md; `ks_hutchinson_salt_tops.gpkg`, 6 layers). `core/reftops.py`:
    a *source* = path + `?layer=&api=&name=&md=&base=&source=&fixed=&where=&in=`;
    text, GeoPackage (sqlite3) and OGR tables; one-row-per-well with a fixed pick
    name; row filter. `refdialog.py`: the column dialog (on + and double-click).
    A source that fails is shown red, the others still load. Settings keep the
    `|`-joined list (sources are URL-quoted, so no `|` inside).
    Checked on Matt's files: CSV 12,745 wells (4,912 with confidence high/medium);
    public_tops_hutchinson 15,874 wells; KGS ks_tops.txt unchanged (2.09 M picks).
  - Root README rewritten: how it works, end to end (Matt: "more explanatory").
    LogVision isn't named there (Matt may not open-source it); Well Tops still reads
    its JSON output.

Real-data numbers (KS):

- The index of `D:\KS\LogVision` builds in 0.3 s from summary.jsonl: 10,973 logs
  on 4,903 wells.
- KGS tops: the first read takes 29 s, then 4.5 s from the cache.
- A log strip (9,780 rows) loads in 0.5 s.
- Finney Hutchinson top, universal kriging: nugget 310, sill 1,987 ft², range
  19 km (detrended).

## Not tested / known gaps

- Clicking and dragging in the live GUI: the tests drive the controller API. The
  async strip loading (QgsTask) is only exercised in the GUI; tests run `sync=True`.
- GeoStatsPy paths are untested: it isn't installed in QGIS or geo3d (it needs
  numba, statsmodels and tqdm).
- LAS: wrapped (WRAP YES) files are read but untested on real data; depth
  units other than ft/m are taken as ft.
- The box tool and the map projection ticks were tested through the API, not
  by dragging on a live canvas.
- Wells are vertical (TVD = MD); no deviation surveys.
- 3DEP lookups run in the UI thread (fine for a few wells).

## Next ideas

- QC: flag outlier picks (LOO residual against neighbours); the Finney KGS
  Hutchinson tops have a few bull's-eyes.
- Snap picks to the nearest log curve inflection; ghost the active top's
  interpolated depth from the current surface.
- Flatten on a picked top (not only on a raster).
- LAS: depth-shift a LAS to the raster; curve-based pick snapping.
- Isochore/isopach output; grids that honour faults.
- Show picks and wells in Xsec sections; feed the surfaces into Xsec STL export.
- Publish: see the 2026-12-14 checklist above (push the code to the repo, then upload
  dist/*.zip at plugins.qgis.org/plugins/add/ signed in with GitHub).

## 2026-12-16: personal contact, no company promotion (Petra contract)
- Plugin contact email is now matthew.w.bauer.pg@gmail.com. Agapito's S&P Petra agreement (MSA §4.B.4) lets
  S&P terminate if the Subscriber (Agapito) distributes a competing product, so GeoSuite stays a personal
  project with no company branding.
- The Agapito / E3 promotion (help, panel footer, Processing help) is kept in `git stash` ("on hold
  2026-12-16"). Restore it, and switch the email back if wanted, after Agapito stops renewing Petra.
- Well Tops and Xsec close each other when opened (prompt, "geosuite/switch" setting). Well Tops
  remembers its tops file per project file in the QGIS settings too.
