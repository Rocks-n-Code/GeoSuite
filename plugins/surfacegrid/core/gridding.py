"""Grid scattered points (x, y, z) to a regular surface.

Methods (``METHODS``):

  tin       Delaunay triangles, linear on each (scipy 'linear'). Honours every
            point exactly; no extrapolation beyond the convex hull. Default.
  cubic     Clough-Tocher piecewise cubic on the same triangles (smooth, exact).
  trend     Least-squares plane (first-order trend surface): regional dip.
  idw       Inverse distance weighting (power, k nearest).
  tps       Thin-plate spline (scipy RBF); smoothing optional.
  ok        Ordinary kriging, local neighbourhood, variogram fitted from the data
            unless given.
  uk        Universal kriging with a linear drift (kriging on top of regional dip).
  gsp_kb2d  GeoStatsPy kb2d (GSLIB ordinary/simple kriging), when installed.
  gsp_sgsim GeoStatsPy sgsim (sequential Gaussian simulation), when installed:
            returns the mean of the realisations; the variance output holds their
            variance.

All functions take numpy arrays; the grid is described by ``Grid`` (cell
centres, row 0 at the top / max y, like a GeoTIFF).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

import numpy as np

METHODS = {
    "tin": "TIN (linear on Delaunay triangles)",
    "cubic": "Cubic (Clough-Tocher on triangles)",
    "trend": "Linear trend (plane)",
    "idw": "Inverse distance weighting",
    "tps": "Thin-plate spline",
    "ok": "Ordinary kriging",
    "uk": "Universal kriging (linear drift)",
    "gsp_kb2d": "GeoStatsPy kb2d kriging",
    "gsp_sgsim": "GeoStatsPy sgsim simulation (mean)",
}
VARIOGRAM_MODELS = ("spherical", "exponential", "gaussian")


@dataclass
class Grid:
    x0: float          # left edge
    y1: float          # top edge
    cell: float
    nx: int
    ny: int

    @classmethod
    def around(cls, x, y, cell: float, margin: float = 0.0, extent=None) -> "Grid":
        """A grid covering the points (or extent = (xmin, ymin, xmax, ymax)),
        snapped to multiples of the cell size."""
        if extent is None:
            xmin, xmax = float(np.min(x)) - margin, float(np.max(x)) + margin
            ymin, ymax = float(np.min(y)) - margin, float(np.max(y)) + margin
        else:
            xmin, ymin, xmax, ymax = extent
        x0 = math.floor(xmin / cell) * cell
        y0 = math.floor(ymin / cell) * cell
        nx = max(1, int(math.ceil((xmax - x0) / cell)))
        ny = max(1, int(math.ceil((ymax - y0) / cell)))
        return cls(x0=x0, y1=y0 + ny * cell, cell=cell, nx=nx, ny=ny)

    def centres(self):
        xs = self.x0 + (np.arange(self.nx) + 0.5) * self.cell
        ys = self.y1 - (np.arange(self.ny) + 0.5) * self.cell
        return np.meshgrid(xs, ys)

    @property
    def geotransform(self):
        return (self.x0, self.cell, 0.0, self.y1, 0.0, -self.cell)


# ------------------------------------------------------------------ variogram

def _gamma(model: str, h, nugget, sill, rng):
    """Semivariogram value (sill = total sill, incl. nugget)."""
    h = np.asarray(h, float)
    c = max(sill - nugget, 0.0)
    a = max(rng, 1e-12)
    if model == "spherical":
        r = np.minimum(h / a, 1.0)
        g = c * (1.5 * r - 0.5 * r ** 3)
    elif model == "exponential":
        g = c * (1 - np.exp(-3 * h / a))
    elif model == "gaussian":
        g = c * (1 - np.exp(-3 * (h / a) ** 2))
    else:
        raise ValueError(model)
    return np.where(h > 0, nugget + g, 0.0)


@dataclass
class Variogram:
    model: str = "spherical"
    nugget: float = 0.0
    sill: float = 1.0
    range: float = 1.0
    lags: Optional[np.ndarray] = None       # experimental
    gammas: Optional[np.ndarray] = None
    counts: Optional[np.ndarray] = None

    def __call__(self, h):
        return _gamma(self.model, h, self.nugget, self.sill, self.range)

    def describe(self) -> str:
        return (f"{self.model} variogram: nugget {self.nugget:.4g}, sill {self.sill:.4g}, "
                f"range {self.range:.4g}")


def experimental_variogram(x, y, z, nlags: int = 15, maxlag: Optional[float] = None, max_pairs: int = 2_000_000,
                           seed: int = 0):
    """Isotropic experimental semivariogram (binned); pairs are subsampled when
    there are very many points."""
    x, y, z = map(np.asarray, (x, y, z))
    n = len(z)
    rng = np.random.default_rng(seed)
    if n * (n - 1) // 2 > max_pairs:
        m = int(max_pairs)
        i = rng.integers(0, n, m)
        j = rng.integers(0, n, m)
        keep = i != j
        i, j = i[keep], j[keep]
    else:
        i, j = np.triu_indices(n, 1)
    h = np.hypot(x[i] - x[j], y[i] - y[j])
    g = 0.5 * (z[i] - z[j]) ** 2
    if maxlag is None:
        diag = math.hypot(np.ptp(x), np.ptp(y))
        maxlag = diag / 2
    edges = np.linspace(0, maxlag, nlags + 1)
    k = np.digitize(h, edges) - 1
    ok = (k >= 0) & (k < nlags)
    cnt = np.bincount(k[ok], minlength=nlags)
    s = np.bincount(k[ok], weights=g[ok], minlength=nlags)
    hs = np.bincount(k[ok], weights=h[ok], minlength=nlags)
    with np.errstate(invalid="ignore", divide="ignore"):
        gam = s / cnt
        lag = hs / cnt
    good = cnt > 0
    return lag[good], gam[good], cnt[good]


def fit_variogram(x, y, z, model: str = "spherical", nlags: int = 15, maxlag=None,
                  nugget=None, sill=None, rng=None) -> Variogram:
    """Weighted least-squares fit (weights = pair counts) of a model to the
    experimental variogram. Values given are kept fixed."""
    lags, gams, cnts = experimental_variogram(x, y, z, nlags, maxlag)
    var = float(np.var(z)) or 1.0
    if len(lags) < 3:
        return Variogram(model, nugget or 0.0, sill or var, rng or (float(np.max(lags)) if len(lags) else 1.0),
                         lags, gams, cnts)
    free = [nugget is None, sill is None, rng is None]
    p0 = [0.05 * var, var, float(np.max(lags)) / 2]
    fixed = [nugget, sill, rng]

    def unpack(p):
        it = iter(p)
        return [next(it) if f else v for f, v in zip(free, fixed)]

    def loss(p):
        nu, si, ra = unpack(p)
        if nu < 0 or si <= 0 or ra <= 0 or nu > si:
            return 1e30
        r = _gamma(model, lags, nu, si, ra) - gams
        return float(np.sum(cnts * r * r))

    start = [v for v, f in zip(p0, free) if f]
    best = None
    if start:
        try:
            from scipy.optimize import minimize
            res = minimize(loss, start, method="Nelder-Mead", options=dict(maxiter=4000, xatol=1e-6, fatol=1e-9))
            best = res.x
        except ImportError:
            best = start
    nu, si, ra = unpack(best if best is not None else [])
    return Variogram(model, float(nu), float(si), float(ra), lags, gams, cnts)


# -------------------------------------------------------------------- kriging

def krige(x, y, z, gx, gy, vario: Variogram, neighbors: int = 16, drift: bool = False, chunk: int = 20000):
    """Ordinary (or universal with a linear drift) kriging at points gx, gy with
    the ``neighbors`` nearest data. Returns (estimate, kriging variance)."""
    from scipy.spatial import cKDTree
    x, y, z = map(lambda a: np.asarray(a, float), (x, y, z))
    gx, gy = np.ravel(gx), np.ravel(gy)
    n = len(z)
    k = min(neighbors, n)
    # centre coordinates for numerical stability of the drift terms
    cx, cy = x.mean(), y.mean()
    scale = max(np.ptp(x), np.ptp(y), 1.0)
    xs, ys = (x - cx) / scale, (y - cy) / scale
    tree = cKDTree(np.c_[x, y])
    est = np.empty(len(gx))
    var = np.empty(len(gx))
    nd = 3 if drift else 0
    m = k + 1 + nd
    for s in range(0, len(gx), chunk):
        px, py = gx[s:s + chunk], gy[s:s + chunk]
        _, idx = tree.query(np.c_[px, py], k=k)
        idx = idx.reshape(len(px), k)
        X, Y = x[idx], y[idx]
        # data-data covariances via semivariogram: C(h) = sill - gamma(h)
        dd = np.hypot(X[:, :, None] - X[:, None, :], Y[:, :, None] - Y[:, None, :])
        A = np.zeros((len(px), m, m))
        A[:, :k, :k] = vario(dd)
        A[:, :k, k] = 1.0
        A[:, k, :k] = 1.0
        b = np.zeros((len(px), m))
        b[:, :k] = vario(np.hypot(X - px[:, None], Y - py[:, None]))
        b[:, k] = 1.0
        if drift:
            XS, YS = xs[idx], ys[idx]
            A[:, :k, k + 1] = XS
            A[:, :k, k + 2] = YS
            A[:, k + 1, :k] = XS
            A[:, k + 2, :k] = YS
            b[:, k + 1] = (px - cx) / scale
            b[:, k + 2] = (py - cy) / scale
        # tiny regularisation for duplicate points
        A[:, np.arange(k), np.arange(k)] -= 1e-10 * max(vario.sill, 1e-12)
        try:
            w = np.linalg.solve(A, b[..., None])[..., 0]
        except np.linalg.LinAlgError:
            w = np.stack([np.linalg.lstsq(A[i], b[i], rcond=None)[0] for i in range(len(px))])
        est[s:s + chunk] = np.sum(w[:, :k] * z[idx], axis=1)
        var[s:s + chunk] = np.sum(w * b, axis=1)
    return est, np.maximum(var, 0.0)


# ----------------------------------------------------------------- methods

def _idw(x, y, z, gx, gy, power=2.0, neighbors=12):
    from scipy.spatial import cKDTree
    tree = cKDTree(np.c_[x, y])
    k = min(neighbors, len(z))
    d, idx = tree.query(np.c_[np.ravel(gx), np.ravel(gy)], k=k)
    d = d.reshape(-1, k)
    idx = idx.reshape(-1, k)
    with np.errstate(divide="ignore"):
        w = 1.0 / np.maximum(d, 1e-12) ** power
    exact = d[:, 0] < 1e-9
    out = np.sum(w * z[idx], axis=1) / np.sum(w, axis=1)
    out[exact] = z[idx[exact, 0]]
    return out


def _trend(x, y, z, gx, gy):
    A = np.c_[np.ones_like(x), x - x.mean(), y - y.mean()]
    c, *_ = np.linalg.lstsq(A, z, rcond=None)
    return c[0] + c[1] * (np.ravel(gx) - x.mean()) + c[2] * (np.ravel(gy) - y.mean())


def _tps(x, y, z, gx, gy, smoothing=0.0, neighbors=None):
    """Global thin-plate spline up to 800 points, local (64 nearest) above."""
    from scipy.interpolate import RBFInterpolator
    if neighbors is None and len(z) > 800:
        neighbors = 64
    s = max(np.ptp(x), np.ptp(y), 1.0)
    f = RBFInterpolator(np.c_[(x - x.mean()) / s, (y - y.mean()) / s], z, kernel="thin_plate_spline",
                        smoothing=smoothing, neighbors=neighbors)
    return f(np.c_[(np.ravel(gx) - x.mean()) / s, (np.ravel(gy) - y.mean()) / s])


def _tri(x, y, z, gx, gy, kind):
    from scipy.interpolate import CloughTocher2DInterpolator, LinearNDInterpolator
    pts = np.c_[x, y]
    f = LinearNDInterpolator(pts, z) if kind == "tin" else CloughTocher2DInterpolator(pts, z)
    return f(np.ravel(gx), np.ravel(gy))


def geostatspy_available() -> bool:
    try:
        import geostatspy.geostats  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


_GSLIB_IT = {"spherical": 1, "exponential": 2, "gaussian": 3}


def _gsp_vario(v: Variogram):
    import geostatspy.GSLIB as GSLIB
    return GSLIB.make_variogram(nug=v.nugget, nst=1, it1=_GSLIB_IT[v.model], cc1=max(v.sill - v.nugget, 1e-12),
                                azi1=0.0, hmaj1=v.range, hmin1=v.range)


def _gsp_kb2d(x, y, z, grid: Grid, v: Variogram, neighbors=16, radius=None):
    import geostatspy.geostats as gs
    import pandas as pd
    df = pd.DataFrame(dict(X=x, Y=y, V=z))
    radius = radius or 3 * max(np.ptp(x), np.ptp(y))
    est, var = gs.kb2d(df, "X", "Y", "V", -1e21, 1e21, grid.nx, grid.x0 + grid.cell / 2, grid.cell,
                       grid.ny, grid.y1 - grid.ny * grid.cell + grid.cell / 2, grid.cell, 1, 1, 1, neighbors,
                       radius, 1, float(np.mean(z)), _gsp_vario(v))
    est = np.where(est <= -998.9, np.nan, est)    # kb2d returns row 0 = top already
    var = np.where(var <= -998.9, np.nan, var)
    return est, var


def _normal_scores(z):
    from scipy.stats import norm
    r = np.argsort(np.argsort(z))
    return norm.ppf((r + 0.5) / len(z))


def _gsp_sgsim(x, y, z, grid: Grid, model="spherical", nsim=10, seed=73073, neighbors=16, rng=None):
    import geostatspy.geostats as gs
    import pandas as pd
    df = pd.DataFrame(dict(X=x, Y=y, V=z, W=np.ones_like(z)))
    ns = _normal_scores(z)
    v = fit_variogram(x, y, ns, model, sill=1.0, rng=rng)
    sims = gs.sgsim(df, "X", "Y", "V", wcol=-1, scol=-1, tmin=-1e21, tmax=1e21, itrans=1, ismooth=0,
                    dftrans=df, tcol="V", twtcol="W", zmin=float(z.min()), zmax=float(z.max()), ltail=1,
                    ltpar=float(z.min()), utail=1, utpar=float(z.max()), nsim=nsim, nx=grid.nx,
                    xmn=grid.x0 + grid.cell / 2, xsiz=grid.cell, ny=grid.ny,
                    ymn=grid.y1 - grid.ny * grid.cell + grid.cell / 2, ysiz=grid.cell, seed=seed, ndmin=0,
                    ndmax=neighbors, nodmax=12, mults=0, nmult=2, noct=-1, ktype=0, colocorr=0.0,
                    sec_map=0, vario=_gsp_vario(v))
    sims = np.asarray(sims, float)
    if sims.ndim == 2:
        sims = sims[None]
    return sims.mean(axis=0), sims.var(axis=0), v


# ------------------------------------------------------------------- driver

@dataclass
class Result:
    z: np.ndarray                    # (ny, nx), NaN outside the mask
    grid: Grid
    variance: Optional[np.ndarray] = None
    variogram: Optional[Variogram] = None
    method: str = ""
    n: int = 0
    notes: str = ""


def dedupe(x, y, z, tol: float = 1e-6):
    """Average points that share a location (duplicate wells / picks)."""
    key = np.round(np.c_[x, y] / max(tol, 1e-12)).astype(np.int64)
    _, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    inv = inv.ravel()
    if np.all(cnt == 1):
        return x, y, z
    m = len(cnt)
    sx = np.bincount(inv, x, m) / cnt
    sy = np.bincount(inv, y, m) / cnt
    sz = np.bincount(inv, z, m) / cnt
    return sx, sy, sz


def interpolate(x, y, z, gx, gy, method: str = "tin", vario: Optional[Variogram] = None, **kw):
    """Values at arbitrary points (used for the grid and for cross-validation)."""
    x, y, z = (np.asarray(a, float) for a in (x, y, z))
    if method in ("tin", "cubic"):
        return _tri(x, y, z, gx, gy, method), None
    if method == "trend":
        return _trend(x, y, z, gx, gy), None
    if method == "idw":
        return _idw(x, y, z, gx, gy, kw.get("power", 2.0), kw.get("neighbors", 12)), None
    if method == "tps":
        return _tps(x, y, z, gx, gy, kw.get("smoothing", 0.0)), None
    if method in ("ok", "uk"):
        v = vario or fit_variogram(x, y, z, kw.get("model", "spherical"))
        return krige(x, y, z, gx, gy, v, kw.get("neighbors", 16), drift=method == "uk")
    raise ValueError(f"method {method} can't interpolate at points")


def grid_points(x, y, z, grid: Grid, method: str = "tin", model: str = "spherical",
                nugget=None, sill=None, rng=None, neighbors: int = 16, power: float = 2.0,
                smoothing: float = 0.0, nsim: int = 10, seed: int = 73073) -> Result:
    x, y, z = (np.asarray(a, float) for a in (x, y, z))
    ok = np.isfinite(x) & np.isfinite(y) & np.isfinite(z)
    x, y, z = dedupe(x[ok], y[ok], z[ok])
    n = len(z)
    need = 3 if method in ("tin", "cubic", "trend") else 2
    if n < need:
        raise ValueError(f"{METHODS.get(method, method)} needs at least {need} points (have {n})")
    gx, gy = grid.centres()
    var = None
    v = None
    notes = ""
    if method in ("ok", "uk"):
        zz = z
        if method == "uk":
            # fit the variogram on residuals from the plane, krige with the drift
            zz = z - _trend(x, y, z, x, y)
        v = fit_variogram(x, y, zz, model, nugget=nugget, sill=sill, rng=rng)
        est, var = krige(x, y, z, gx, gy, v, neighbors, drift=method == "uk")
        notes = v.describe()
    elif method == "gsp_kb2d":
        if not geostatspy_available():
            raise RuntimeError(GSP_HINT)
        v = fit_variogram(x, y, z, model, nugget=nugget, sill=sill, rng=rng)
        est, var = _gsp_kb2d(x, y, z, grid, v, neighbors)
        notes = v.describe()
    elif method == "gsp_sgsim":
        if not geostatspy_available():
            raise RuntimeError(GSP_HINT)
        est, var, v = _gsp_sgsim(x, y, z, grid, model, nsim, seed, neighbors, rng)
        notes = f"{nsim} realisations; normal-score " + v.describe()
    else:
        est, _ = interpolate(x, y, z, gx, gy, method, power=power, neighbors=neighbors, smoothing=smoothing)
    est = np.asarray(est, float).reshape(grid.ny, grid.nx)
    if var is not None:
        var = np.asarray(var, float).reshape(grid.ny, grid.nx)
    return Result(z=est, grid=grid, variance=var, variogram=v, method=method, n=n, notes=notes)


GSP_HINT = ("GeoStatsPy is not installed in this Python. In the OSGeo4W Shell run:\n"
            "  python -m pip install geostatspy\n"
            "(it also installs numba, statsmodels and tqdm), then restart QGIS.")


# ------------------------------------------------------------------- masks

def hull_mask(x, y, grid: Grid, buffer: float = 0.0) -> np.ndarray:
    """True inside the convex hull of the points, grown by ``buffer``."""
    from scipy.spatial import ConvexHull, Delaunay
    pts = np.c_[x, y]
    gx, gy = grid.centres()
    q = np.c_[gx.ravel(), gy.ravel()]
    if len(pts) < 3:
        return np.ones(gx.shape, bool)
    try:
        hull = ConvexHull(pts)
    except Exception:  # noqa: BLE001  (collinear points)
        return distance_mask(x, y, grid, buffer) if buffer > 0 else np.ones(gx.shape, bool)
    inside = Delaunay(pts[hull.vertices]).find_simplex(q) >= 0
    if buffer > 0:
        hp = pts[hull.vertices]
        # distance to the hull edges
        a, b = hp, np.roll(hp, -1, axis=0)
        ab = b - a
        t = np.clip(((q[:, None, :] - a[None]) * ab[None]).sum(-1) / np.maximum((ab * ab).sum(-1), 1e-12), 0, 1)
        proj = a[None] + t[..., None] * ab[None]
        d = np.min(np.hypot(*(q[:, None, :] - proj).transpose(2, 0, 1)), axis=1)
        inside |= d <= buffer
    return inside.reshape(gx.shape)


def distance_mask(x, y, grid: Grid, maxdist: float) -> np.ndarray:
    """True within ``maxdist`` of the nearest point."""
    from scipy.spatial import cKDTree
    gx, gy = grid.centres()
    d, _ = cKDTree(np.c_[x, y]).query(np.c_[gx.ravel(), gy.ravel()], k=1)
    return (d <= maxdist).reshape(gx.shape)


# ---------------------------------------------------------- cross-validation

def cross_validate(x, y, z, method: str = "tin", max_points: int = 300, **kw):
    """Leave-one-out residuals (estimate - true) for the methods that can
    interpolate at points. Returns (residuals, used index) with NaN where the
    method gives no value (outside the hull for TIN/cubic). Above ``max_points``
    a random sample of points is left out (each one still against all others)."""
    x, y, z = (np.asarray(a, float) for a in (x, y, z))
    x, y, z = dedupe(x, y, z)
    n = len(z)
    idx = np.arange(n)
    if n > max_points:
        idx = np.random.default_rng(0).choice(n, max_points, replace=False)
    vario = None
    if method in ("ok", "uk"):
        zz = z - _trend(x, y, z, x, y) if method == "uk" else z
        vario = fit_variogram(x, y, zz, kw.get("model", "spherical"))
    res = np.full(len(idx), np.nan)
    keep = np.ones(n, bool)
    for j, i in enumerate(idx):
        keep[i] = False
        try:
            v, _ = interpolate(x[keep], y[keep], z[keep], np.array([x[i]]), np.array([y[i]]), method,
                               vario=vario, **kw)
            res[j] = float(np.ravel(v)[0]) - z[i]
        except Exception:  # noqa: BLE001
            res[j] = np.nan                                   # this point can't be predicted
        keep[i] = True
    return res, idx


def cv_summary(res) -> str:
    r = res[np.isfinite(res)]
    if not len(r):
        return "cross-validation: no estimates"
    return (f"leave-one-out on {len(r)} points: mean error {r.mean():+.2f}, RMS {np.sqrt(np.mean(r * r)):.2f}, "
            f"mean |error| {np.mean(np.abs(r)):.2f}, max |error| {np.max(np.abs(r)):.2f}")
