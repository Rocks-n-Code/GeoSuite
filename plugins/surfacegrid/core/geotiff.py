"""Write a float32 GeoTIFF (GDAL, or rasterio when GDAL's Python bindings are
missing)."""
from __future__ import annotations

import numpy as np

NODATA = -9999.0


def write(path: str, arr: np.ndarray, geotransform, crs_wkt: str, nodata: float = NODATA,
          description: str = "", units: str = "ft"):
    a = np.where(np.isfinite(arr), arr, nodata).astype(np.float32)
    try:
        from osgeo import gdal
    except ImportError:
        return _write_rasterio(path, a, geotransform, crs_wkt, nodata, description)
    gdal.UseExceptions()
    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(path, a.shape[1], a.shape[0], 1, gdal.GDT_Float32,
                    options=["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"])
    ds.SetGeoTransform(geotransform)
    if crs_wkt:
        ds.SetProjection(crs_wkt)
    b = ds.GetRasterBand(1)
    b.SetNoDataValue(nodata)
    b.WriteArray(a)
    if description:
        b.SetDescription(description)
    if units:
        b.SetUnitType(units)
    b.ComputeStatistics(False)
    ds.FlushCache()
    ds = None
    return path


def _write_rasterio(path, a, gt, crs_wkt, nodata, description):
    import rasterio
    from rasterio.transform import Affine
    with rasterio.open(path, "w", driver="GTiff", width=a.shape[1], height=a.shape[0], count=1,
                       dtype="float32", crs=crs_wkt or None, transform=Affine.from_gdal(*gt), nodata=nodata,
                       compress="deflate") as ds:
        ds.write(a, 1)
        if description:
            ds.set_band_description(1, description)
    return path
