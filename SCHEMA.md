# Tops GeoPackage schema (version 1)

The contract between the suite's plugins: **Well Tops** writes it, **Surface
Grid** reads it, and any GIS, script or other software can read it too.
Depths and elevations are in **feet**. Wells are treated as vertical for now
(TVD = MD).

## `tops` (Point Z): one row per well and top

| Field | Type | Meaning |
| --- | --- | --- |
| `api10` | text | 10-digit API (state, county, well), no dashes; the well key |
| `api` | text | API as given by the well layer |
| `well_name` | text | |
| `top` | text | top name (matches `top_defs.name`) |
| `md_ft` | real | measured depth below the depth reference (KB) |
| `tvd_ft` | real | true vertical depth (= MD until deviation is supported) |
| `kb_ft` | real | elevation of the depth reference above sea level |
| `kb_ref` | text | what that elevation is: KB, DF, GL, GL+10 … |
| `kb_source` | text | where it came from: `layer:<name>.<field>`, `DEM:<name>`, `USGS 3DEP`, `manual` |
| `elev_ft` | real | elevation of the top = `kb_ft − tvd_ft` (subsea values are negative) |
| `x`, `y` | real | well location in the GeoPackage CRS |
| `lon`, `lat` | real | WGS84 |
| `source` | text | `pick` (interpreted), `reference` (copied from published tops) |
| `interpreter` | text | |
| `picked_at` | text | ISO time |
| `quality` | int | 0 unset, 1 poor, 2 fair, 3 good |
| `comment` | text | |
| `log_image`, `log_section` | text, int | the raster log and calibrated section it was picked on |

Geometry: the well location with **z = `elev_ft`** (feet, whatever the CRS
units). A unique index on (`api10`, `top`).

## `top_defs` (table)

`name`, `color` (#rrggbb), `ord` (stratigraphic order, shallow first), `kind`
(top, base, unconformity, fault, other), `description`, `width` (line width in
the section).

## `wells` (Point)

Wells used in sections: `api10`, `api`, `name`, `x`, `y`, `lon`, `lat`, `kb_ft`,
`kb_ref`, `kb_source`, `td_ft`, `log_image`, `log_section`, `las_path` (LAS file
chosen for the well, empty = automatic), `status` (empty = not checked,
`in progress`, `checked`, `skip`), `status_by`, `status_at` (ISO time). The
fields are added to an older file when it is opened.

## `xsections` (LineString)

Saved log cross sections: `name`, `apis` (comma list of api10 in order),
`datum` (subsea, md, flatten), `created`, `projected` (1 when the wells are
projected onto a line; the geometry is then that line, start to end).

## `welltops_meta` (table)

`key`/`value`: `schema` = 1, `z_units` = ft, `depth_units` = ft,
`depth_reference` = kb.

## wells_with_logs (optional, written by Well Tops)

Points of well spots that have registered logs. The table is rebuilt in place
by "Wells with logs: add / refresh" and after every index rebuild. Fields:
`api`, `api10`, `name`, `n_logs`, `best_scale`, `interval`, `top_md`,
`bottom_md`, `logs` (image names), `best_log` (path), `updated` (ISO
time), `data` (raster, las, both), `n_las`, `las_curves` (families),
`status`, `status_by` (copied from `wells`), `zone` (in, partial, out,
unknown), `zone_tops` (the tops checked) and `zone_note`. It holds nothing that can't be rebuilt from the log index.
