"""Ground elevation at well locations.

* USGS 3DEP: py3dep when it is installed, otherwise the same national
  elevation service queried directly (the Elevation Point Query Service).
  Needs internet; values are ground level (GL) in feet. US only.
* A DEM raster is sampled by the QGIS side (``qgis`` layer), not here.

Results are cached in memory per (lon, lat) rounded to 1e-6 deg.
"""
from __future__ import annotations

import json
import urllib.parse
from typing import Iterable, Optional

EPQS = "https://epqs.nationalmap.gov/v1/json"
_cache: dict[tuple[float, float], Optional[float]] = {}


def _get(url: str, timeout: float) -> str:
    """GET through QGIS's network manager (uses the QGIS proxy settings)."""
    from qgis.core import QgsBlockingNetworkRequest
    from qgis.PyQt.QtCore import QUrl
    from qgis.PyQt.QtNetwork import QNetworkRequest
    req = QNetworkRequest(QUrl(url))
    req.setTransferTimeout(int(timeout * 1000))
    br = QgsBlockingNetworkRequest()
    if br.get(req, forceRefresh=True) != QgsBlockingNetworkRequest.NoError:
        raise OSError(br.errorMessage())
    return bytes(br.reply().content()).decode("utf-8")


def _epqs(lon: float, lat: float, timeout: float = 20.0) -> Optional[float]:
    q = urllib.parse.urlencode(dict(x=f"{lon:.7f}", y=f"{lat:.7f}", wkid=4326, units="Feet",
                                    includeDate="false"))
    last = None
    for _ in range(2):
        try:
            d = json.loads(_get(f"{EPQS}?{q}", timeout))
            break
        except (OSError, ValueError) as e:
            last = e
    else:
        raise last
    v = d.get("value")
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if v < -1000 else v


def ground_ft(points: Iterable[tuple[float, float]], use_py3dep: bool = True,
              progress=None, cancelled=None) -> list[Optional[float]]:
    """Ground elevation (ft) at (lon, lat) points (WGS84 / NAD83 degrees)."""
    pts = [(round(float(x), 6), round(float(y), 6)) for x, y in points]
    todo = [p for p in dict.fromkeys(pts) if p not in _cache]
    if todo and use_py3dep:
        try:
            import py3dep
            vals = py3dep.elevation_bycoords(todo, crs=4326, source="tep")
            vals = vals if isinstance(vals, list) else [vals]
            for p, v in zip(todo, vals):
                _cache[p] = None if v is None else float(v) * 3.280839895
            todo = []
        except Exception:  # noqa: BLE001  (not installed, or service error: fall back)
            todo = list(todo)                                 # ask the USGS web service below
    for k, p in enumerate(todo):
        if cancelled and cancelled():
            break
        try:
            _cache[p] = _epqs(*p)
        except Exception:  # noqa: BLE001
            _cache[p] = None
        if progress:
            progress(k + 1, len(todo))
    return [_cache.get(p) for p in pts]
