"""Surface Grid plugin: a Processing provider plus menu shortcuts."""
import os

from qgis.core import QgsApplication
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

HERE = os.path.dirname(__file__)


class SurfaceGridPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.provider = None
        self.actions = []

    def initProcessing(self):  # noqa: N802
        from .provider import SurfaceGridProvider
        self.provider = SurfaceGridProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def initGui(self):  # noqa: N802
        self.initProcessing()
        icon = QIcon(os.path.join(HERE, "icon.svg"))
        for alg, text in (("surfacegrid:gridtops", "Grid tops to surfaces…"),
                          ("surfacegrid:gridpoints", "Grid points to surface…"),
                          ("surfacegrid:variogram", "Variogram of points…")):
            a = QAction(icon, text, self.iface.mainWindow())
            a.triggered.connect(lambda _=False, alg=alg: self._open(alg))
            self.iface.addPluginToRasterMenu("&Surface Grid", a)
            self.actions.append(a)
        self.iface.addToolBarIcon(self.actions[0])

    def _open(self, alg):
        from processing import execAlgorithmDialog
        execAlgorithmDialog(alg, {})

    def unload(self):
        for a in self.actions:
            self.iface.removePluginRasterMenu("&Surface Grid", a)
        if self.actions:
            self.iface.removeToolBarIcon(self.actions[0])
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
