"""Read the image strip of a log section into memory, with a pyramid for
drawing at any zoom.

Raster logs are often one-strip CCITT G4 TIFFs of 20,000-100,000 rows, so
any read decodes the whole file. A strip is therefore read once, cropped to
the section, reduced to fit a pixel budget and kept as uint8 levels
(1, 1/2, 1/4, ...).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np

from .calib import LogImage, LogSection

DEFAULT_BUDGET = 30_000_000      # pixels kept at full resolution per log


@dataclass
class Strip:
    """Gray pixels of one section: row 0 is image row ``row0``, each array row
    covers ``1 / ppf`` ft at level 0 (``ppf`` already includes any reduction)."""
    levels: list[np.ndarray] = field(default_factory=list)   # uint8, 0 = black
    row0: float = 0.0           # image row of strip row 0 (in source pixels)
    ppf: float = 1.0            # strip rows per ft at level 0
    md_top: float = 0.0         # md of the top edge of strip row 0
    reduce: int = 1             # source pixels per level-0 pixel

    @property
    def md_bottom(self) -> float:
        return self.md_top + self.levels[0].shape[0] / self.ppf

    @property
    def nbytes(self) -> int:
        return sum(a.nbytes for a in self.levels)

    def level_for(self, screen_px_per_ft: float) -> int:
        """The coarsest level that still has >= 1 pixel per screen pixel."""
        k = 0
        while k + 1 < len(self.levels) and self.ppf / 2 ** (k + 1) >= screen_px_per_ft:
            k += 1
        return k


def _gray_gdal(ds, x0, y0, w, h):
    from osgeo import gdal
    band = ds.GetRasterBand(1)
    if ds.RasterCount >= 3:
        rgb = [ds.GetRasterBand(i + 1).ReadAsArray(x0, y0, w, h).astype(np.float32) for i in range(3)]
        return (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]).astype(np.uint8)
    a = band.ReadAsArray(x0, y0, w, h)
    ct = band.GetColorTable()
    if ct is not None:
        lut = np.zeros(256, np.uint8)
        for i in range(min(256, ct.GetCount())):
            c = ct.GetColorEntry(i)
            lut[i] = int(0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2])
        return lut[a]
    if band.DataType != gdal.GDT_Byte:
        a = a.astype(np.float32)
        lo, hi = np.nanpercentile(a, (1, 99))
        return (np.clip((a - lo) / max(hi - lo, 1e-9) * 255, 0, 255)).astype(np.uint8)
    if band.GetMetadataItem("NBITS", "IMAGE_STRUCTURE") == "1":
        return (a * 255).astype(np.uint8)
    return a


def _gray_pil(im, x0, y0, w, h):
    return np.asarray(im.crop((x0, y0, x0 + w, y0 + h)).convert("L"))


def _box(a: np.ndarray, r: int) -> np.ndarray:
    if r == 1:
        return a
    h, w = a.shape[0] // r * r, a.shape[1] // r * r
    return a[:h, :w].reshape(h // r, r, w // r, r).mean(axis=(1, 3)).astype(np.uint8)


def read_window(path: str, x0: int, y0: int, w: int, h: int, r: int = 1, chunk: int = 4096) -> np.ndarray:
    """Gray uint8 pixels of a window, box-reduced by r (read in row chunks, so
    1-bit scans keep their grey levels when reduced)."""
    try:
        from osgeo import gdal
        gdal.UseExceptions()
        src, gray = gdal.Open(path), _gray_gdal
    except ImportError:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None
        src, gray = Image.open(path), _gray_pil
    step = max(r, chunk // r * r)
    parts = []
    for y in range(y0, y0 + h // r * r, step):
        n = min(step, y0 + h // r * r - y)
        parts.append(_box(gray(src, x0, y, w, n), r))
    if hasattr(src, "close"):
        src.close()
    return np.concatenate(parts, axis=0) if parts else np.zeros((0, w // r), np.uint8)


def _halve(a: np.ndarray) -> np.ndarray:
    h, w = a.shape[0] // 2 * 2, a.shape[1] // 2 * 2
    if h == 0 or w == 0:
        return a
    b = a[:h, :w].astype(np.uint16)
    return ((b[0::2, 0::2] + b[1::2, 0::2] + b[0::2, 1::2] + b[1::2, 1::2] + 2) // 4).astype(np.uint8)


def _normalise(a: np.ndarray) -> np.ndarray:
    """Dark ink on light paper: invert scans stored white-on-black."""
    sub = a[:: max(1, a.shape[0] // 1000), :: max(1, a.shape[1] // 300)]
    if sub.size and sub.mean() < 100:
        a = 255 - a
    return a


def load_strip(img: LogImage, sec: LogSection, budget: int = DEFAULT_BUDGET,
               min_rows: int = 256) -> Strip:
    """Read section ``sec`` of ``img`` (rows top..bottom, columns left..right)."""
    if not os.path.exists(img.path):
        raise FileNotFoundError(img.path)
    W, H = img.width, img.height
    if not W or not H:
        from .calib import image_size
        W, H = image_size(img.path)
        img.width, img.height = W, H
    x0 = max(0, sec.left)
    x1 = sec.right if sec.right and sec.right > x0 else W
    x1 = min(x1, W)
    y0, y1 = max(0, sec.top), min(sec.bottom or H, H)
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        raise ValueError(f"empty section {sec.index} in {img.path}")
    r = 1
    while (w // r) * (h // r) > budget and h // (r * 2) >= min_rows:
        r *= 2
    a = _normalise(read_window(img.path, x0, y0, w, h, r))
    levels = [np.ascontiguousarray(a)]
    while levels[-1].shape[0] > 512 and levels[-1].shape[1] > 16:
        levels.append(_halve(levels[-1]))
    ppf = sec.ppf / r
    return Strip(levels=levels, row0=y0, ppf=ppf, md_top=sec.md_at(y0), reduce=r)
