"""An editable depth registration (calibration) of one raster log image, read
from and written to Petra .LIC and MJ / GeoGraphix .DRA files.

The model keeps what the files keep: per section ("group") the calibration
points (depth, image row), the left/right edges, the scale label and the header
rows above the section. Depth is the least-squares line through the points
(``md = a + b * row``); with a single point the scale (in/100 ft at the image
dpi) sets the slope.

Section extents follow the reader in :mod:`calib`: a section starts at its
HEADERBOTTOM (or its shallowest point) and ends where the next section's
HEADERTOP starts (or at the end of the image).

The writers follow LogVision's ``calfiles`` (see the log-calibration-formats
notes): cp1252, CRLF, ``DEPPIX depth, row, 0, 0, 0``; the DRA bottom row is
the LIC row + 1.
"""
from __future__ import annotations

import copy
import datetime as _dt
import math
import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Optional

from .calib import ENC, IMAGE_EXT, LogImage, LogSection, _fields, _num, _read_text, image_size

CREATOR = "Well Tops"
_SCALE_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*_?IN/100", re.I)


@dataclass
class EditSection:
    points: list = field(default_factory=list)     # [[depth ft, image row], ...]
    top: int = 0                                   # first image row of the section
    bottom: int = 0                                # last row (exclusive)
    left: int = 0
    right: int = 0
    label: str = ""                                # e.g. "5 IN/100 FT" or "GR_5_IN/100_FT"
    header_top: Optional[int] = None               # header box above the section
    footer: Optional[int] = None                   # row where the log ends, when set (LIC FOOTERTOP)
    group_id: int = 0
    scale_ipf: Optional[float] = None              # in/100 ft, used when only one point

    # ------------------------------------------------------------ the fit
    def fit(self, dpi: float = 0.0) -> Optional[tuple[float, float]]:
        """(a, b) with md = a + b * row, or None."""
        pts = [p for p in self.points if p is not None]
        if len(pts) >= 2:
            n = len(pts)
            my = sum(p[1] for p in pts) / n
            md = sum(p[0] for p in pts) / n
            sxx = sum((p[1] - my) ** 2 for p in pts)
            if sxx <= 0:
                return None
            b = sum((p[1] - my) * (p[0] - md) for p in pts) / sxx
            if b <= 0:
                return None
            return md - b * my, b
        ipf = self.scale_ipf or self.label_ipf()
        if len(pts) == 1 and ipf and dpi:
            b = 100.0 / (ipf * dpi)          # ft per row
            return pts[0][0] - b * pts[0][1], b
        return None

    def label_ipf(self) -> Optional[float]:
        m = _SCALE_RE.search(self.label.replace("_", " "))
        return float(m.group(1)) if m else None

    def md_at(self, row: float, dpi: float = 0.0) -> Optional[float]:
        f = self.fit(dpi)
        return None if f is None else f[0] + f[1] * row

    def row_at(self, md: float, dpi: float = 0.0) -> Optional[float]:
        f = self.fit(dpi)
        return None if f is None else (md - f[0]) / f[1]

    def residuals(self, dpi: float = 0.0) -> list[Optional[float]]:
        """Depth misfit (point depth - fitted depth, ft) of each point."""
        f = self.fit(dpi)
        if f is None or len(self.points) < 3:
            return [None if f is None else 0.0 for _ in self.points]
        return [p[0] - (f[0] + f[1] * p[1]) for p in self.points]

    def rms(self, dpi: float = 0.0) -> Optional[float]:
        r = [x for x in self.residuals(dpi) if x is not None]
        if len(self.points) < 3 or not r:
            return None
        return math.sqrt(sum(x * x for x in r) / len(r))

    def ipf(self, dpi: float) -> Optional[float]:
        """Measured scale in in/100 ft at the image dpi."""
        f = self.fit(dpi)
        if f is None or not dpi:
            return self.scale_ipf or self.label_ipf()
        return 100.0 / f[1] / dpi

    def to_logsection(self, index: int, dpi: float = 0.0) -> Optional[LogSection]:
        f = self.fit(dpi)
        if f is None:
            return None
        return LogSection(index=index, top=int(self.top), bottom=int(self.bottom), a=f[0], ppf=1.0 / f[1],
                          left=int(self.left), right=int(self.right), in_per_100ft=self.ipf(dpi),
                          rms_ft=self.rms(dpi), label=self.label, source="lic")


@dataclass
class EditCal:
    image_path: str
    width: int = 0
    height: int = 0
    dpi: float = 0.0
    well: str = ""
    sections: list = field(default_factory=list)   # [EditSection], sorted by top
    source: str = ""            # file it was read from (lic / dra / LogVision result)
    source_kind: str = ""       # lic | dra | logvision
    creator: str = ""
    head: Optional[tuple] = None                   # DRA HEAD box x0, y0, x1, y1
    curves: list = field(default_factory=list)     # DRA CURV boxes

    @property
    def stem(self) -> str:
        return os.path.splitext(os.path.basename(self.image_path))[0]

    def copy(self) -> "EditCal":
        return copy.deepcopy(self)

    def sort(self):
        self.sections.sort(key=lambda s: s.top)
        self.normalise()

    def normalise(self):
        """Keep sections inside the image and in order; points sorted by row."""
        H, W = self.height or 10 ** 9, self.width or 10 ** 9
        for i, s in enumerate(self.sections):
            s.points.sort(key=lambda p: p[1])
            s.top = int(max(0, min(s.top, H - 1)))
            nxt = self.sections[i + 1] if i + 1 < len(self.sections) else None
            limit = (nxt.header_top if nxt is not None and nxt.header_top is not None
                     else nxt.top if nxt is not None else H)
            if s.footer is not None:
                s.footer = int(max(s.top + 1, min(s.footer, limit, H)))
                limit = s.footer
            s.bottom = int(max(s.top + 1, min(limit, H)))
            if s.header_top is not None:
                prev_bottom = self.sections[i - 1].top + 1 if i else 0
                s.header_top = int(max(prev_bottom, min(s.header_top, s.top)))
            s.left = int(max(0, min(s.left, W - 1)))
            s.right = int(s.right if s.right and s.right > s.left else W if self.width else 0)

    def section_at(self, row: float) -> Optional[int]:
        for i, s in enumerate(self.sections):
            if s.top <= row < s.bottom:
                return i
        return None

    def to_logimage(self, api: str, api10: str, source: str) -> LogImage:
        secs = [s.to_logsection(i, self.dpi) for i, s in enumerate(self.sections)]
        return LogImage(path=self.image_path, api=api, api10=api10, width=self.width, height=self.height,
                        dpi=self.dpi, sections=[s for s in secs if s is not None], source=source)

    def problems(self) -> list[str]:
        return [m for m, _, _ in self.problems_at()]

    def problems_at(self) -> list:
        """[(message, section index, image row to show)]"""
        out = []
        for i, s in enumerate(self.sections):
            pts = sorted(s.points, key=lambda p: p[1])
            if s.fit(self.dpi) is None:
                row = s.top
                why = "needs two tie points with different depths (or one point and a scale)"
                for a, b in zip(pts, pts[1:]):
                    if b[0] <= a[0]:
                        row = b[1]
                        why = (f"depth must increase down the log: tie {b[0]:,.1f} ft (row {b[1]:,.0f}) is "
                               f"below tie {a[0]:,.1f} ft")
                        break
                out.append((f"section {i + 1}: {why}", i, row))
                continue
            for d, r in pts:
                if r < s.top - 2 or r > s.bottom + 2:
                    out.append((f"section {i + 1}: tie {d:,.1f} ft (row {r:,.0f}) lies outside the section "
                                f"(rows {s.top:,}-{s.bottom:,})", i, r))
        return out


# =========================================================================== reading

def image_dpi(path: str) -> float:
    """The image resolution (max of x/y dpi, as LogVision uses), 0 if unknown."""
    try:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None
        with Image.open(path) as im:
            d = im.info.get("dpi")
            if d:
                return float(max(d))
    except Exception:  # noqa: BLE001
        return 0.0                                            # unreadable image: no dpi
    return 0.0


def calibration_files(img: LogImage) -> list[str]:
    """LIC / DRA files that belong to an image: its own calibration source,
    files beside the image and beside its LogVision result."""
    out, stem = [], os.path.splitext(os.path.basename(img.path))[0]
    folders = [os.path.dirname(img.path)]
    src = img.source or ""
    if src.lower().endswith((".lic", ".dra")):
        out.append(src)
        folders.insert(0, os.path.dirname(src))
    elif src:
        base = os.path.dirname(src)
        folders += [os.path.join(base, os.path.basename(os.path.dirname(img.path))), base]
    for d in folders:
        for ext in (".lic", ".LIC", ".dra", ".DRA"):
            p = os.path.join(d, stem + ext)
            if os.path.exists(p) and not any(os.path.normcase(p) == os.path.normcase(q) for q in out):
                out.append(p)
    return out


def creator_of(path: str) -> str:
    """'LogVision', 'Neuralog', 'Well Tops'... from the first lines of a LIC/DRA."""
    try:
        with open(path, "rb") as f:
            head = f.read(400).decode(ENC, errors="replace")
    except OSError:
        return ""
    for line in head.splitlines():
        s = line.strip()
        if s.startswith("!") and "created by" in s.lower():
            return s.split("by", 1)[-1].strip()
        if s.upper().startswith("FILE,") and s.count(",") >= 3:          # DRA: FILE,1.0,F,<creator>
            return s.split(",", 3)[3].strip()
    return ""


def read_lic_edit(path: str, image_path: str, width: int, height: int, dpi: float) -> EditCal:
    cal = EditCal(image_path=image_path, width=width, height=height, dpi=dpi, source=path, source_kind="lic",
                  creator=creator_of(path))
    cur = None
    for raw in _read_text(path):
        line = raw.strip()
        if not line or line.startswith("!"):
            continue
        f = _fields(line)
        key, vals = f[0].upper(), f[1:]
        if key == "WELL":
            cal.well = vals[0] if vals else ""
        elif key == "GROUP":
            if cur is not None and not cur.points and not cur.label:
                cur.label = vals[-1] if vals else ""
            else:
                cur = EditSection(label=vals[-1] if vals else "", group_id=int(_num(vals[0])) if len(vals) > 1 else 0)
                cur._hb = None
                cal.sections.append(cur)
        elif key in ("FILE", "DEPTHTYPE", "DEPTHUNITS", "IMAGEWIDTH", "IMAGEHEIGHT"):
            continue
        elif key == "FOOTERTOP" and cur is not None and vals:
            cur.footer = int(_num(vals[0]))
        else:
            if cur is None:
                cur = EditSection()
                cur._hb = None
                cal.sections.append(cur)
            if key == "DEPPIX" and len(vals) >= 2:
                cur.points.append([_num(vals[0]), _num(vals[1])])
            elif key == "LEFTMOSTPOS" and vals:
                cur.left = int(_num(vals[0]))
            elif key == "RIGHTMOSTPOS" and vals:
                cur.right = int(_num(vals[0]))
            elif key == "HEADERTOP" and vals:
                cur.header_top = int(_num(vals[0]))
            elif key == "HEADERBOTTOM" and vals:
                cur._hb = int(_num(vals[0]))
    cal.sections = [s for s in cal.sections if s.points]
    for s in cal.sections:
        hb = getattr(s, "_hb", None)
        s.top = int(hb if hb is not None else min(p[1] for p in s.points))
        if hasattr(s, "_hb"):
            del s._hb
    cal.sections.sort(key=lambda s: s.top)
    for i, s in enumerate(cal.sections):
        nxt = cal.sections[i + 1] if i + 1 < len(cal.sections) else None
        s.bottom = (nxt.header_top if nxt is not None and nxt.header_top is not None
                    else nxt.top if nxt is not None else height)
        s.bottom = max(s.bottom, int(max(p[1] for p in s.points)) + 1)
        s.label = s.label.strip()
    cal.normalise()
    return cal


def read_dra_edit(path: str, image_path: str, width: int, height: int, dpi: float) -> EditCal:
    cal = EditCal(image_path=image_path, width=width, height=height, dpi=dpi, source=path, source_kind="dra",
                  creator=creator_of(path))
    for raw in _read_text(path):
        line = raw.strip()
        if not line:
            continue
        f = _fields(line)
        key, vals = f[0].upper(), f[1:]
        if key == "WELL":
            cal.well = vals[0] if vals else ""
        elif key == "HEAD" and len(vals) >= 4:
            cal.head = tuple(int(_num(v)) for v in vals[:4])
        elif key == "CURV" and len(vals) >= 4:
            cal.curves.append(tuple(int(_num(v)) for v in vals[:4]))
        elif key == "LOG" and len(vals) >= 9:
            d0, x0, y0, d1, x1, y1 = (_num(v) for v in vals[3:9])
            cal.sections.append(EditSection(points=[[d0, y0], [d1, y1 - 1]], top=int(y0), left=int(x0),
                                            right=int(x1), label=vals[2]))
    cal.sections.sort(key=lambda s: s.top)
    for i, s in enumerate(cal.sections):
        nxt = cal.sections[i + 1] if i + 1 < len(cal.sections) else None
        s.bottom = nxt.top if nxt is not None else height
    if cal.head and cal.sections:
        s0 = cal.sections[0]
        if cal.head[3] <= s0.top:
            s0.header_top = cal.head[1]
    cal.normalise()
    return cal


def _nice_points(sec: LogSection) -> list:
    """Two tie points on round depths near the top and bottom of a section."""
    t, b = sec.top_md, sec.bottom_md
    step = 10.0 if b - t > 40 else 1.0
    d0 = math.ceil(t / step) * step
    d1 = math.floor(b / step) * step
    if d1 <= d0:
        d0, d1 = t, b
    return [[d0, round(sec.row_at(d0), 1)], [d1, round(sec.row_at(d1), 1)]]


def from_logimage(img: LogImage) -> EditCal:
    """The registration of an indexed image, for editing. A LIC/DRA file that
    belongs to the image is read in full (points, header rows); otherwise the
    sections of the index (e.g. a LogVision summary) become two points each."""
    w, h = img.width, img.height
    if not w or not h:
        w, h = image_size(img.path)
    dpi = img.dpi or image_dpi(img.path)
    files = calibration_files(img)
    src = (img.source or "").lower()
    prefer = [p for p in files if os.path.normcase(p) == os.path.normcase(img.source or "")]
    prefer += [p for p in files if p.lower().endswith(".lic") and p not in prefer]
    prefer += [p for p in files if p not in prefer]
    for p in prefer:
        try:
            cal = (read_lic_edit if p.lower().endswith(".lic") else read_dra_edit)(p, img.path, w, h, dpi)
        except Exception:  # noqa: BLE001
            cal = None                                        # unreadable file: try the next one
        if cal is not None and cal.sections:
            # the index came from a LogVision result: a same-creator file is the same registration
            return cal
    cal = EditCal(image_path=img.path, width=w, height=h, dpi=dpi, well=img.api, source=img.source,
                  source_kind="logvision" if src.endswith((".jsonl", ".json", ".gz")) else "index")
    for s in sorted(img.sections, key=lambda s: s.top):
        cal.sections.append(EditSection(points=_nice_points(s), top=s.top, bottom=s.bottom, left=s.left,
                                        right=s.right, label=s.label or (f"{s.in_per_100ft:.1f} IN/100 FT"
                                                                         if s.in_per_100ft else "")))
    cal.normalise()
    return cal


# =========================================================================== writing

def _group_name(s: EditSection, dpi: float) -> str:
    lab = (s.label or "").strip()
    if lab:
        return lab.replace(" ", "_")
    ipf = s.ipf(dpi)
    return f"_{ipf:.1f}_IN/100_FT" if ipf else "DEFAULT"


def _scale_text(s: EditSection, dpi: float) -> str:
    ipf = s.label_ipf() or s.ipf(dpi)
    return f"{ipf:.1f} IN/100 FT" if ipf else (s.label or "")


def _write_points(s: EditSection, dpi: float) -> list:
    """The points to write: as entered; one point becomes two (from the scale)."""
    pts = sorted(s.points, key=lambda p: p[1])
    if len(pts) >= 2:
        return pts
    f = s.fit(dpi)
    if f is None:
        return pts
    y1 = max(s.bottom - 1, pts[0][1] + 100)
    return pts + [[f[0] + f[1] * y1, y1]]


def lic_text(cal: EditCal, creator: str = CREATOR) -> str:
    d = _dt.date.today()
    out = ["! PETRA\xae ASCII Log Image Calibration Import Format - Version 1.0",
           f"! Created by {creator}",
           f"! Date created {d.month}/{d.day}/{d.year}",
           "!",
           f'FILE, "{os.path.basename(cal.image_path)}"',
           f'WELL, "{cal.well}"',
           "DEPTHTYPE, 0",
           "DEPTHUNITS, 0"]
    for s in cal.sections:
        pts = _write_points(s, cal.dpi)
        out.append(f'GROUP, {s.group_id}, "{_group_name(s, cal.dpi)}"')
        ht = s.header_top if s.header_top is not None else s.top
        out += [f"HEADERTOP, {int(ht)}", f"HEADERBOTTOM, {int(s.top)}"]
        if s.footer is not None:
            i = cal.sections.index(s)
            nxt = cal.sections[i + 1] if i + 1 < len(cal.sections) else None
            fb = (nxt.header_top if nxt is not None and nxt.header_top is not None
                  else nxt.top if nxt is not None else cal.height)
            out += [f"FOOTERTOP, {int(s.footer)}", f"FOOTERBOTTOM, {int(max(fb, s.footer))}"]
        out += [f"LEFTMOSTPOS, {int(s.left)}", f"RIGHTMOSTPOS, {int(s.right or cal.width)}", f"NUMDEP, {len(pts)}"]
        for depth, y in pts:
            out.append(f"DEPPIX, {depth:.6f}, {int(round(y))}, 0, 0, 0")
    return "\n".join(out) + "\n"


def dra_text(cal: EditCal, creator: str = CREATOR) -> str:
    out = [f"FILE,1.0,F,{creator}", f'WELL, "{cal.well}",",,",""']
    head = cal.head
    if head is None and cal.sections and cal.sections[0].header_top is not None \
            and cal.sections[0].header_top < cal.sections[0].top:
        s0 = cal.sections[0]
        head = (s0.left, s0.header_top, s0.right or cal.width, s0.top)
    if head is not None:
        out.append("HEAD,{},{},{},{}".format(*head))
    for s in cal.sections:
        f = s.fit(cal.dpi)
        pts = sorted(_write_points(s, cal.dpi), key=lambda p: p[1])
        if f is None or not pts:
            continue
        y0, y1 = pts[0][1], pts[-1][1]
        d0, d1 = f[0] + f[1] * y0, f[0] + f[1] * y1          # depths on the fit (LogVision convention)
        out.append(f'LOG,"{os.path.basename(cal.image_path)}","","{_scale_text(s, cal.dpi)}",{d0:.6f},'
                   f"{int(s.left)},{int(round(y0))},{d1:.6f},{int(s.right or cal.width)},{int(round(y1)) + 1}")
    for c in cal.curves:
        out.append("CURV,{},{},{},{}".format(*c))
    return "\n".join(out) + "\n"


def targets(cal: EditCal) -> dict:
    """Where the edited registration is written: beside the file it came from
    when that was a LIC/DRA, otherwise beside the image."""
    folder = os.path.dirname(cal.source) if cal.source_kind in ("lic", "dra") else os.path.dirname(cal.image_path)
    return {ext: os.path.join(folder, cal.stem + "." + ext) for ext in ("lic", "dra")}


def save(cal: EditCal, formats=("lic", "dra"), folder: Optional[str] = None, creator: str = CREATOR) -> dict:
    """Write the registration. An existing file is kept once as ``<file>.orig``
    (never overwritten), then replaced. Returns {ext: path written}."""
    probs = cal.problems()
    if probs:
        raise ValueError("; ".join(probs))
    cal.normalise()
    tg = targets(cal)
    if folder:
        tg = {k: os.path.join(folder, os.path.basename(v)) for k, v in tg.items()}
    written = {}
    for ext in formats:
        p = tg[ext]
        text = lic_text(cal, creator) if ext == "lic" else dra_text(cal, creator)
        if os.path.exists(p):
            orig = p + ".orig"
            if not os.path.exists(orig):
                shutil.copy2(p, orig)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding=ENC, newline="\r\n", errors="replace") as f:
            f.write(text)
        os.replace(tmp, p)
        written[ext] = p
    return written


# =========================================================================== picks

def moved_md(md: float, old: LogImage, new: LogImage, section_index: int = -1) -> Optional[float]:
    """The new depth of a pick made on ``old`` so it stays on the same image row."""
    secs = [s for s in old.sections if s.index == section_index] or \
        [s for s in old.sections if s.top_md <= md <= s.bottom_md]
    if not secs:
        return None
    row = secs[0].row_at(md)
    tgt = [s for s in new.sections if s.top <= row < s.bottom]
    if not tgt:
        tgt = sorted(new.sections, key=lambda s: min(abs(s.top - row), abs(s.bottom - row)))[:1]
    return tgt[0].md_at(row) if tgt else None


__all__ = ["EditSection", "EditCal", "from_logimage", "calibration_files", "creator_of", "save", "targets",
           "lic_text", "dra_text", "moved_md", "image_dpi", "CREATOR", "IMAGE_EXT"]
