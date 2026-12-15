import os

from qgis.core import QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon


class XsecProvider(QgsProcessingProvider):
    def loadAlgorithms(self):  # noqa: N802
        from .algorithms import (DemoDataAlgorithm, MeshCutAlgorithm, SectionsAlgorithm,
                                 SlabPointsAlgorithm)
        for a in (SectionsAlgorithm(), SlabPointsAlgorithm(), MeshCutAlgorithm(), DemoDataAlgorithm()):
            self.addAlgorithm(a)

    def id(self):
        return "xsec"

    def name(self):
        return "Xsec cross sections"

    def longName(self):  # noqa: N802
        return self.name()

    def icon(self):
        return QIcon(os.path.join(os.path.dirname(os.path.dirname(__file__)), "icon.svg"))
