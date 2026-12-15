"""Well Tops: pick formation tops on depth-registered raster logs in a
log cross section, and store them in a GeoPackage for gridding."""


def classFactory(iface):  # noqa: N802
    from .plugin import WellTopsPlugin
    return WellTopsPlugin(iface)
