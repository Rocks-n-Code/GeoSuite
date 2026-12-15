"""Xsec Cross Sections: a QGIS plugin.

Geologic cross sections from raster horizons, 3D point clouds and meshes.
Copyright (C) 2026 Matthew W. Bauer. Licensed under the GNU GPL v2 or later
(see LICENSE).
"""


def classFactory(iface):  # noqa: N802 (QGIS API name)
    from .plugin import XsecPlugin
    return XsecPlugin(iface)
