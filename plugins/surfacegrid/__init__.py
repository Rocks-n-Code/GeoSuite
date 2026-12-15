"""Surface Grid: grid points (e.g. Well Tops picks) to GeoTIFF surfaces."""


def classFactory(iface):  # noqa: N802
    from .plugin import SurfaceGridPlugin
    return SurfaceGridPlugin(iface)
