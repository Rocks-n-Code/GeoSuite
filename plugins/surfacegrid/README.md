# Surface Grid (QGIS plugin)

Processing algorithms (Processing Toolbox > *Surface Grid*, or the Surface
Grid menu) that grid points to GeoTIFF surfaces:

- **Grid tops to surfaces**: one GeoTIFF per top from a Well Tops GeoPackage
  (or any point layer with a name field). All tops share one grid, and
  *Keep stratigraphic order* clips each deeper surface so it stays at or
  below the one above. The order comes from the list you give, or from
  `top_defs`.
- **Grid points to surface**: one field (or Z) of a point layer, with an
  optional filter such as `"top" = 'Hutchinson Salt Member'`, and an
  optional kriging-variance raster.
- **Variogram of points**: the experimental semivariogram and the fitted
  model as a PNG plot, with nugget/sill/range in the log, to help choose
  kriging parameters.

| Method | Notes |
| --- | --- |
| TIN (default) | linear on Delaunay triangles; honours every point; nothing outside the points' hull |
| Cubic | Clough-Tocher on the same triangles; smooth, exact |
| Linear trend | least-squares plane (regional dip) |
| IDW | inverse distance, power and neighbours set |
| Thin-plate spline | global up to 800 points, 64 nearest above; optional smoothing |
| Ordinary kriging | local (16 nearest); variogram fitted to the data unless nugget/sill/range are given |
| Universal kriging | linear drift, variogram fitted to the residuals from the plane |
| GeoStatsPy kb2d / sgsim | GSLIB kriging and sequential Gaussian simulation (mean and variance of the realisations), when GeoStatsPy is installed |

Every surface also gets a leave-one-out cross-validation report in the log
(mean error, RMS; a random 300 points when there are more).

Points at the same location are averaged. The cell size defaults to about
250 cells across. Masks: the convex hull of the points (plus a margin), or a
distance from the nearest point. Output is float32 GeoTIFF with nodata
−9999, in the units of the value field (ft for Well Tops' `elev_ft`).

GeoStatsPy (optional): in the OSGeo4W Shell, `python -m pip install geostatspy`
(this also installs numba, statsmodels and tqdm), then restart QGIS.

Copyright (C) 2026 Matthew W. Bauer. GPL v2 or later.
