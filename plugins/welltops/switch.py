"""Only one of Well Tops and Xsec open at a time: opening one closes the other, after a prompt
the user can turn off ("geosuite/switch" in the QGIS settings: ask, close or keep)."""
from qgis.core import QgsSettings
from qgis.PyQt.QtWidgets import QCheckBox, QMessageBox

KEY = "geosuite/switch"
PLUGINS = {"welltops": ("Well Tops", ("WellTopsDock", "WellTopsSectionDock")),
           "xsec_sections": ("Xsec", ("XsecDock", "XsecSectionView"))}


def _open_docks(iface, names):
    from qgis.PyQt.QtWidgets import QDockWidget
    mw = iface.mainWindow()
    return [d for d in mw.findChildren(QDockWidget) if d.objectName() in names and d.isVisible()]


def close_other(iface, me: str, other: str) -> None:
    """Before plugin `me` opens: close plugin `other` if it is open (asking first, unless told not to)."""
    other_title, names = PLUGINS[other]
    my_title = PLUGINS[me][0]
    if not _open_docks(iface, names):
        return
    choice = QgsSettings().value(KEY, "ask", str)
    if choice == "ask":
        box = QMessageBox(iface.mainWindow())
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle(my_title)
        box.setText(f"Closing {other_title} before opening {my_title}.")
        box.setInformativeText(f"Nothing is lost: {other_title} keeps its work and comes back as it was "
                               f"when you open it again (which closes {my_title}).")
        b_close = box.addButton(f"Close {other_title}", QMessageBox.AcceptRole)
        b_keep = box.addButton("Keep both open", QMessageBox.RejectRole)
        box.setDefaultButton(b_close)
        cb = QCheckBox("Don't show this again")
        box.setCheckBox(cb)
        box.exec_()
        choice = "keep" if box.clickedButton() is b_keep else "close"
        if cb.isChecked():
            QgsSettings().setValue(KEY, choice)
    if choice != "close":
        return
    try:
        from qgis.utils import plugins
        p = plugins.get(other)
    except Exception:  # noqa: BLE001
        p = None
    act = getattr(p, "action", None)
    if act is not None and act.isChecked():
        act.setChecked(False)              # the plugin's own toggle hides its windows and map overlays
    for d in _open_docks(iface, names):
        d.hide()
