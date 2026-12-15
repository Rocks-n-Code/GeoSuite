"""Processing provider of Surface Grid."""
import os

from qgis.core import QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon

from .algorithms import GridPoints, GridTops, Variogram


class SurfaceGridProvider(QgsProcessingProvider):
    def id(self):
        return "surfacegrid"

    def name(self):
        return "Surface Grid"

    def icon(self):
        return QIcon(os.path.join(os.path.dirname(__file__), "icon.svg"))

    def loadAlgorithms(self):  # noqa: N802
        for a in (GridPoints(), GridTops(), Variogram()):
            self.addAlgorithm(a)
