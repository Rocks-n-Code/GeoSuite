"""Depth calibrations of raster logs.

Every source becomes the same model: a :class:`LogImage` (one raster file) with
one or more :class:`LogSection` (a depth-registered stretch of the image,
``md = a + row / ppf``).

Sources:

* LogVision results: ``summary.jsonl`` (fast, one line per image) or the
  per-image ``*.json(.gz)`` files (adds the left/right edges of each section).
* Petra ``.LIC`` (ASCII Log Image Calibration v1.0) and MJ / GeoGraphix
  ``.DRA`` files next to the image.

The LIC/DRA readers are trimmed copies of LogVision's ``calfiles`` module.
"""
from __future__ import annotations

import csv
import gzip
import json
import os
from dataclasses import asdict, dataclass, field
from typing import Optional

from . import api as _api

ENC = "cp1252"          # NeuraLog/Petra write "PETRA\xae" in the LIC banner
IMAGE_EXT = (".tif", ".tiff", ".png", ".jpg", ".jpeg", ".bmp", ".gif")


@dataclass
class LogSection:
    """A depth-registered stretch of a log image: md = a + row / ppf (ft)."""
    index: int
    top: int                    # first image row of the section
    bottom: int                 # last image row (exclusive)
    a: float                    # md at image row 0
    ppf: float                  # image rows per ft
    left: int = 0
    right: int = 0              # 0 = full width
    in_per_100ft: Optional[float] = None
    rms_ft: Optional[float] = None
    label: str = ""             # curve / scale label, e.g. "5 IN/100 FT"
    source: str = ""            # logvision | lic | dra

    def md_at(self, row: float) -> float:
        return self.a + row / self.ppf

    def row_at(self, md: float) -> float:
        return (md - self.a) * self.ppf

    @property
    def top_md(self) -> float:
        return self.md_at(self.top)

    @property
    def bottom_md(self) -> float:
        return self.md_at(self.bottom)

    @property
    def scale_text(self) -> str:
        if self.label:
            return self.label
        return f"{self.in_per_100ft:.1f} in/100 ft" if self.in_per_100ft else ""

    def describe(self) -> str:
        s = f"{self.top_md:,.0f}-{self.bottom_md:,.0f} ft"
        if self.scale_text:
            s += f", {self.scale_text}"
        return s


@dataclass
class LogImage:
    path: str
    api: str                    # as found (with suffix), e.g. 15-159-00002-0001
    api10: str
    width: int = 0
    height: int = 0
    dpi: float = 0.0
    sections: list[LogSection] = field(default_factory=list)
    source: str = ""            # where the calibration came from (file path)

    @property
    def name(self) -> str:
        return os.path.splitext(os.path.basename(self.path))[0]

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "LogImage":
        d = dict(d)
        secs = [LogSection(**s) for s in d.pop("sections", [])]
        return cls(sections=secs, **d)

    def best_section(self, window: Optional[tuple[float, float]] = None) -> Optional[LogSection]:
        """The section to show first: the most detailed scale, then the most
        overlap with ``window`` (md top, md bottom) when given."""
        if not self.sections:
            return None

        def score(s: LogSection):
            ov = 0.0
            if window:
                ov = max(0.0, min(s.bottom_md, window[1]) - max(s.top_md, window[0]))
            return (ov > 0, s.in_per_100ft or s.ppf, ov, s.bottom_md - s.top_md)
        return max(self.sections, key=score)


# --------------------------------------------------------------------------- LogVision

def _section_from_lv(i: int, s: dict, source: str) -> Optional[LogSection]:
    ppf = s.get("px_per_ft")
    if not ppf:
        return None
    reg = s.get("region") or s
    top, bottom = int(reg["top"]), int(reg["bottom"])
    if "depth_at_y0" in s and s["depth_at_y0"] is not None:
        a = float(s["depth_at_y0"])
    else:
        a = float(s["top_depth"]) - top / float(ppf)
    return LogSection(index=int(s.get("index", i)), top=top, bottom=bottom, a=a, ppf=float(ppf),
                      left=int(reg.get("left", 0) or 0), right=int(reg.get("right", 0) or 0),
                      in_per_100ft=s.get("in_per_100ft"), rms_ft=s.get("rms_ft"), source=source)


def _image_from_lv(d: dict, source: str) -> Optional[LogImage]:
    path = os.path.normpath(d.get("path", ""))
    if not path:
        return None
    name = os.path.splitext(os.path.basename(path))[0]
    api = _api.api_from_name(name)
    secs = []
    for i, s in enumerate(d.get("sections", [])):
        if s.get("kind", "log") != "log":
            continue
        sec = _section_from_lv(i, s, "logvision")
        if sec is not None:
            sec.index = i if "index" not in s else sec.index
            secs.append(sec)
    if not secs:
        return None
    return LogImage(path=path, api=api, api10=_api.api10(api), width=int(d.get("width", 0)),
                    height=int(d.get("height", 0)), dpi=float(d.get("dpi", 0) or 0),
                    sections=secs, source=source)


def read_logvision_summary(path: str) -> list[LogImage]:
    """All registered images in a LogVision ``summary.jsonl``. The summary has no
    left/right edges: :func:`refine_from_result` adds them when a log is opened."""
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not d.get("n_registered"):
                continue
            for i, s in enumerate(d.get("sections", [])):
                s.setdefault("index", i)
            im = _image_from_lv(d, path)
            if im is not None:
                out.append(im)
    return out


def read_logvision_result(path: str) -> Optional[LogImage]:
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        d = json.load(f)
    return _image_from_lv(d, path)


def result_file_for(summary_path: str, image_path: str) -> Optional[str]:
    """The per-image LogVision result next to a summary (``<dir>/<sub>/<name>.json.gz``)."""
    base = os.path.dirname(summary_path)
    name = os.path.splitext(os.path.basename(image_path))[0]
    sub = os.path.basename(os.path.dirname(image_path))
    for d in (os.path.join(base, sub), base):
        for ext in (".json.gz", ".json"):
            p = os.path.join(d, name + ext)
            if os.path.exists(p):
                return p
    return None


def refine_from_result(img: LogImage) -> LogImage:
    """Fill in section left/right edges from the per-image LogVision result,
    when the image came from a summary.jsonl."""
    if not img.source.endswith("summary.jsonl"):
        return img
    if all(s.right for s in img.sections):
        return img
    p = result_file_for(img.source, img.path)
    if not p:
        return img
    try:
        full = read_logvision_result(p)
    except Exception:  # noqa: BLE001
        return img
    if full is None:
        return img
    for s in img.sections:
        for t in full.sections:
            if abs(t.top - s.top) < 3 and abs(t.bottom - s.bottom) < 3:
                s.left, s.right, s.index = t.left, t.right, t.index
    return img


# --------------------------------------------------------------------------- LIC / DRA

def _fields(line: str) -> list[str]:
    return [f.strip() for f in next(csv.reader([line], skipinitialspace=True))]


def _num(s: str) -> float:
    try:
        return float(s) if s.strip() else 0.0
    except ValueError:
        return 0.0


def _read_text(path: str) -> list[str]:
    with open(path, "rb") as f:
        return f.read().decode(ENC, errors="replace").splitlines()


def _fit(points):
    """Least-squares md = a + b * row over the calibration points."""
    pts = sorted(points, key=lambda p: p[1])
    if len(pts) < 2:
        return None
    n = len(pts)
    my = sum(p[1] for p in pts) / n
    md = sum(p[0] for p in pts) / n
    sxx = sum((p[1] - my) ** 2 for p in pts)
    if sxx == 0:
        return None
    b = sum((p[1] - my) * (p[0] - md) for p in pts) / sxx
    if b <= 0:
        return None
    return md - b * my, b


def _resolve_image(cal_path: str, file_field: str) -> str:
    folder = os.path.dirname(cal_path)
    cands = []
    if file_field:
        f = file_field.strip().strip('"')
        cands += [f, os.path.join(folder, os.path.basename(f.replace("\\", "/")))]
    stem = os.path.splitext(os.path.basename(cal_path))[0]
    cands += [os.path.join(folder, stem + e) for e in IMAGE_EXT]
    cands += [os.path.join(folder, stem + e.upper()) for e in IMAGE_EXT]
    for c in cands:
        if c and os.path.isabs(c) and os.path.exists(c):
            return os.path.normpath(c)
    return ""


def image_size(path: str) -> tuple[int, int]:
    """(width, height) of an image from its header only."""
    try:
        from osgeo import gdal
        gdal.UseExceptions()
        ds = gdal.Open(path)
        return ds.RasterXSize, ds.RasterYSize
    except ImportError:
        pass
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    with Image.open(path) as im:
        return im.size


def read_lic(path: str, image_path: str = "") -> Optional[LogImage]:
    groups, cur = [], None
    file_field = well = ""
    creator = ""
    meta = {}
    for raw in _read_text(path):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("!"):
            if "created by" in line.lower():
                creator = line.split("by", 1)[-1].strip()
            continue
        f = _fields(line)
        key, vals = f[0].upper(), f[1:]
        if key == "FILE":
            file_field = vals[0] if vals else ""
        elif key == "WELL":
            well = vals[0] if vals else ""
        elif key in ("IMAGEWIDTH", "IMAGEHEIGHT"):
            meta[key] = int(_num(vals[0])) if vals else 0
        elif key == "GROUP":
            if cur is not None and not cur["points"] and not cur.get("label"):
                cur["label"] = vals[-1] if vals else ""
            else:
                cur = dict(points=[], label=vals[-1] if vals else "")
                groups.append(cur)
        else:
            if cur is None:
                cur = dict(points=[], label="")
                groups.append(cur)
            if key == "DEPPIX" and len(vals) >= 2:
                cur["points"].append((_num(vals[0]), _num(vals[1])))
            elif key in ("LEFTMOSTPOS", "RIGHTMOSTPOS", "HEADERTOP", "HEADERBOTTOM", "FOOTERTOP"):
                cur[key] = int(_num(vals[0])) if vals else 0
    image_path = image_path or _resolve_image(path, file_field)
    if not image_path:
        return None
    w, h = meta.get("IMAGEWIDTH", 0), meta.get("IMAGEHEIGHT", 0)
    if not h:
        try:
            w, h = image_size(image_path)
        except Exception:  # noqa: BLE001
            return None
    fits = []
    for g in groups:
        fit = _fit(g["points"])
        if fit is None:
            continue
        top = g.get("HEADERBOTTOM", min(p[1] for p in g["points"]))
        fits.append((top, g, fit))
    fits.sort(key=lambda t: t[0])
    secs = []
    for i, (top, g, (a, b)) in enumerate(fits):
        nxt = fits[i + 1] if i + 1 < len(fits) else None
        bottom = h
        if nxt is not None:
            bottom = nxt[1].get("HEADERTOP", nxt[0])
        if "FOOTERTOP" in g:                       # where the log ends (set in the editor)
            bottom = min(bottom, g["FOOTERTOP"])
        bottom = max(bottom, int(max(p[1] for p in g["points"])) + 1)
        label = g.get("label", "").replace("_", " ").strip()
        ipf = None
        try:
            ipf = float(label.upper().split("IN/100")[0].split()[-1])
        except (ValueError, IndexError):
            pass
        secs.append(LogSection(index=i, top=int(top), bottom=int(min(bottom, h)), a=a, ppf=1.0 / b,
                               left=int(g.get("LEFTMOSTPOS", 0)), right=int(g.get("RIGHTMOSTPOS", 0)),
                               in_per_100ft=ipf, label=label, source="lic"))
    if not secs:
        return None
    api = _api.api_from_name(os.path.basename(image_path)) or _api.api_from_name(well) or well
    img = LogImage(path=image_path, api=api, api10=_api.api10(api), width=w, height=h,
                   sections=secs, source=path)
    img.creator = creator  # type: ignore[attr-defined]
    return img


def read_dra(path: str, image_path: str = "") -> Optional[LogImage]:
    secs, file_img, well = [], "", ""
    for raw in _read_text(path):
        line = raw.strip()
        if not line:
            continue
        f = _fields(line)
        key, vals = f[0].upper(), f[1:]
        if key == "WELL":
            well = vals[0] if vals else ""
        elif key == "LOG" and len(vals) >= 9:
            file_img = file_img or vals[0]
            d0, x0, y0, d1, x1, y1 = (_num(v) for v in vals[3:9])
            if y1 - 1 <= y0 or d1 <= d0:
                continue
            b = (d1 - d0) / (y1 - 1 - y0)
            secs.append(LogSection(index=len(secs), top=int(y0), bottom=int(y1), a=d0 - b * y0,
                                   ppf=1.0 / b, left=int(x0), right=int(x1), label=vals[2],
                                   source="dra"))
    image_path = image_path or _resolve_image(path, file_img)
    if not image_path or not secs:
        return None
    try:
        w, h = image_size(image_path)
    except Exception:  # noqa: BLE001
        w = h = 0
    api = _api.api_from_name(os.path.basename(image_path)) or _api.api_from_name(well) or well
    return LogImage(path=image_path, api=api, api10=_api.api10(api), width=w, height=h,
                    sections=secs, source=path)


def read_calibration(path: str, image_path: str = "") -> Optional[LogImage]:
    p = path.lower()
    if p.endswith(".lic"):
        return read_lic(path, image_path)
    if p.endswith(".dra"):
        return read_dra(path, image_path)
    if p.endswith(".json") or p.endswith(".json.gz"):
        return read_logvision_result(path)
    raise ValueError(f"unknown calibration file: {path}")
