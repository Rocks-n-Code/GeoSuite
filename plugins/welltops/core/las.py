"""LAS well log files (LAS 1.2 / 2.0, wrapped or not) and curve aliases.

* :func:`read_header` reads the ~V/~W/~C sections only (fast, for the index).
* :func:`read_data` reads the curves (numpy).
* :class:`Aliases` maps curve mnemonics to families (GR, RESD, NPHI...), from
  the AlasKA dictionaries (FRI Energy Analytics, MIT licence, in
  ``data/alaska``), then the user's own file, then keywords in the curve
  description.
"""
from __future__ import annotations

import csv
import json
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Optional

import numpy as np

from . import api as _api

HERE = os.path.dirname(os.path.dirname(__file__))
ALASKA = os.path.join(HERE, "data", "alaska")

# family code -> description
FAMILIES = {
    "GR": "Gamma ray", "SGR": "Spectral gamma ray", "POTA": "Potassium", "THOR": "Thorium", "URAN": "Uranium",
    "SP": "Spontaneous potential", "CAL": "Caliper", "BIT": "Bit size",
    "RESD": "Deep resistivity", "RESM": "Medium resistivity", "RESS": "Shallow resistivity",
    "RMIC": "Micro resistivity", "COND": "Conductivity",
    "RHOB": "Bulk density", "DRHO": "Density correction", "PE": "Photoelectric factor",
    "NPHI": "Neutron porosity", "DPHI": "Density porosity", "SPHI": "Sonic porosity",
    "DT": "Sonic (compressional)", "DTS": "Shear sonic", "TENS": "Cable tension", "DEPT": "Depth",
}
_LABEL = {
    "GAMMA RAY": "GR", "SPECTRAL GAMMA RAY": "SGR", "SPONTANEOUS POTENTIAL": "SP", "CALIPER": "CAL",
    "BIT SIZE": "BIT", "DEEP RESISTIVITY": "RESD", "MEDIUM RESISTIVITY": "RESM", "SHALLOW RESISTIVITY": "RESS",
    "MICRO RESISTIVITY": "RMIC", "DEEP CONDUCTIVITY": "COND", "BULK DENSITY": "RHOB", "FORMATION DENSITY": "RHOB",
    "DENSITY CORRECTION": "DRHO", "PHOTOELECTRIC EFFECT": "PE", "NEUTRON POROSITY": "NPHI",
    "DENSITY POROSITY": "DPHI", "SONIC POROSITY": "SPHI", "SONIC TRAVEL TIME": "DT", "SHEAR SONIC": "DTS",
    "CABLE TENSION": "TENS", "DEPTH": "DEPT",
}
# names seen in Kansas LAS files that the dictionaries miss
_EXTRA = {"MI": "RMIC", "MN": "RMIC", "MINV": "RMIC", "MNOR": "RMIC", "CNPOR": "NPHI", "CNDL": "NPHI",
          "RTAO": "RESD", "R90O": "RESD", "R60O": "RESM", "R40O": "RESM", "R30O": "RESS", "R20O": "RESS",
          "RLL3": "RESS", "RLL1": "RESS", "CILD": "COND", "ILD": "RESD", "ILM": "RESM", "SFLU": "RESS"}
_FORCE = {"COND": "COND", "CILD": "COND", "CILM": "COND", "CLLD": "COND"}   # AlasKA files these as resistivity
_CRAIN = {"DENS": "RHOB", "DCOR": "DRHO", "PHID": "DPHI", "PHIN": "NPHI", "PHIS": "SPHI"}
# description keywords, in order (first hit wins)
_KEYWORDS = [
    ("spectral", "SGR"), ("potassium", "POTA"), ("thorium", "THOR"), ("uranium", "URAN"),
    ("gamma", "GR"), ("spontaneous", "SP"), ("self potential", "SP"), ("caliper", "CAL"), ("bit size", "BIT"),
    ("photoelectric", "PE"), ("pef", "PE"), ("density porosity", "DPHI"), ("neutron", "NPHI"),
    ("sonic porosity", "SPHI"), ("shear", "DTS"), ("sonic", "DT"), ("transit", "DT"), ("delta-t", "DT"),
    ("delta t", "DT"), ("correction", "DRHO"), ("density", "RHOB"), ("conductiv", "COND"),
    ("micro", "RMIC"), ("deep", "RESD"), ("induction", "RESD"), ("laterolog", "RESD"), ("medium", "RESM"),
    ("shallow", "RESS"), ("short normal", "RESS"), ("normal", "RESS"), ("resistiv", "RESD"),
    ("tension", "TENS"), ("depth", "DEPT"),
]


def _norm_mnem(m: str) -> str:
    m = (m or "").strip().upper()
    m = re.sub(r"[:\[].*$", "", m)          # GR:1, GR[1]
    return m.strip()


class Aliases:
    """Mnemonic -> family, from the AlasKA dictionaries and a user file
    (CSV ``mnemonic,family``; the user's entries win)."""

    def __init__(self, user_file: str = ""):
        self.user_file = user_file
        self.base: dict[str, str] = {}
        self.user: dict[str, str] = {}
        self._load_alaska()
        self.load_user()

    def _load_alaska(self):
        votes: dict[str, Counter] = {}

        def vote(m, fam, w=1):
            m = _norm_mnem(m)
            if m and fam:
                votes.setdefault(m, Counter())[fam] += w
        try:
            with open(os.path.join(ALASKA, "original_lowered.csv"), encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    vote(r.get("mnemonics", ""), _LABEL.get((r.get("label") or "").upper()), 1)
        except OSError:
            pass
        try:
            with open(os.path.join(ALASKA, "comprehensive_dictionary.csv"), encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    vote(r.get("mnemonics", ""), _LABEL.get((r.get("label") or "").upper()), 5)
        except OSError:
            pass
        try:
            with open(os.path.join(ALASKA, "crains.json"), encoding="utf-8") as f:
                for fam, ms in json.load(f).items():
                    for m in ms:
                        vote(m, _CRAIN.get(fam, fam if fam in FAMILIES else None), 10)
        except (OSError, ValueError):
            pass
        self.base = {m: c.most_common(1)[0][0] for m, c in votes.items()}
        for m, fam in _EXTRA.items():
            self.base.setdefault(m, fam)
        self.base.update(_FORCE)

    def load_user(self):
        self.user = {}
        if self.user_file and os.path.exists(self.user_file):
            with open(self.user_file, encoding="utf-8") as f:
                for row in csv.reader(f):
                    if len(row) >= 2 and row[0].strip() and not row[0].startswith("#") \
                            and row[0].strip().lower() != "mnemonic":
                        self.user[_norm_mnem(row[0])] = row[1].strip().upper()

    def save_user(self, rows: dict):
        self.user = {_norm_mnem(k): v.strip().upper() for k, v in rows.items() if k.strip() and v.strip()}
        if not self.user_file:
            return
        os.makedirs(os.path.dirname(self.user_file), exist_ok=True)
        with open(self.user_file, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["mnemonic", "family"])
            for k in sorted(self.user):
                w.writerow([k, self.user[k]])

    def family(self, mnem: str, descr: str = "", unit: str = "") -> str:
        m = _norm_mnem(mnem)
        if m in self.user:
            return self.user[m]
        if m in self.base:
            return self.base[m]
        if m in FAMILIES:
            return m
        d = (descr or "").lower()
        for kw, fam in _KEYWORDS:
            if kw in d:
                return fam
        # common old-log names not in the dictionaries
        for pre, fam in (("ILD", "RESD"), ("RILD", "RESD"), ("LLD", "RESD"), ("ILM", "RESM"), ("SFL", "RESS"),
                         ("SN", "RESS"), ("LN", "RESD"), ("MSFL", "RMIC"), ("NEU", "NPHI"), ("CNL", "NPHI"),
                         ("NPHI", "NPHI"), ("DPHI", "DPHI"), ("RHOB", "RHOB"), ("DT", "DT"), ("AC", "DT"),
                         ("GR", "GR"), ("CAL", "CAL"), ("SP", "SP"), ("PE", "PE")):
            if m.startswith(pre):
                return fam
        return ""


@dataclass
class LasLog:
    """A LAS file as the index keeps it (header only)."""
    path: str
    api: str
    api10: str
    well: str = ""
    strt: float = 0.0
    stop: float = 0.0
    step: float = 0.0
    null: float = -999.25
    depth_unit: str = "FT"
    curves: list = field(default_factory=list)      # [[mnemonic, unit, description]]
    mtime: float = 0.0
    size: int = 0
    wrap: bool = False

    @property
    def name(self) -> str:
        return os.path.splitext(os.path.basename(self.path))[0]

    @property
    def top_md(self) -> float:
        return self.to_ft(min(self.strt, self.stop))

    @property
    def bottom_md(self) -> float:
        return self.to_ft(max(self.strt, self.stop))

    def to_ft(self, v: float) -> float:
        return v * 3.280839895 if self.depth_unit.upper().startswith("M") and "FT" not in self.depth_unit.upper() \
            else v

    def families(self, aliases: Aliases) -> dict:
        """{family: mnemonic} (first curve of each family; the depth curve left out)."""
        out = {}
        for i, (m, u, d) in enumerate(self.curves):
            if i == 0:
                continue
            fam = aliases.family(m, d, u)
            if fam and fam != "DEPT" and fam not in out:
                out[fam] = m
        return out

    def mnemonics(self) -> list:
        return [c[0] for c in self.curves[1:]]

    def describe(self) -> str:
        return f"{self.top_md:,.0f}-{self.bottom_md:,.0f} ft, " + " ".join(self.mnemonics()[:8])

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


_LINE = re.compile(r"^\s*([^.\s][^.]*?|)\s*\.(\S*)\s+(.*?)\s*:\s*(.*)$")


def _parse_line(line: str):
    """'MNEM.UNIT  value : description' -> (mnem, unit, value, descr)."""
    m = _LINE.match(line)
    if not m:
        # 'MNEM.UNIT value' without colon, or 'MNEM .UNIT ...'
        parts = line.split(".", 1)
        if len(parts) < 2:
            return None
        rest = parts[1]
        unit, _, val = rest.partition(" ")
        return parts[0].strip(), unit.strip(), val.split(":")[0].strip(), ""
    return m.group(1).strip(), m.group(2).strip(), m.group(3).strip(), m.group(4).strip()


def _float(s, default=0.0):
    try:
        return float(str(s).split()[0])
    except (ValueError, IndexError):
        return default


def _dashed(v: str) -> str:
    """'15-55-10016' (county without its leading zero) -> '15055100160000'-style digits."""
    m = re.match(r"^\s*(\d{1,2})-(\d{1,3})-(\d{1,5})(?:-(\d{1,2}))?(?:-(\d{1,2}))?\s*$", v or "")
    if not m:
        return v
    st, cty, well, a, b = m.groups()
    return f"{int(st):02d}{int(cty):03d}{int(well):05d}" + (f"{int(a):02d}" if a else "") + \
        (f"{int(b):02d}" if b else "")


def read_header(path: str, max_bytes: int = 262144) -> Optional[LasLog]:
    """The ~V/~W/~C information of a LAS file, or None if it isn't one."""
    with open(path, "rb") as f:
        raw = f.read(max_bytes)
    text = raw.decode("latin-1", errors="replace")
    sec = ""
    w: dict = {}
    curves = []
    wrap = False
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("~"):
            sec = s[1:2].upper()
            if sec == "A":
                break
            continue
        p = _parse_line(s)
        if p is None:
            continue
        mnem, unit, val, descr = p
        if sec == "V":
            if mnem.upper() == "WRAP":
                wrap = val.upper().startswith("Y")
        elif sec == "W":
            # LAS 1.2 puts the value after the colon for some items
            key = mnem.upper()
            w[key] = (unit, val if val else descr, descr)
        elif sec == "C":
            curves.append([mnem, unit, descr])
    if not curves:
        return None
    unit = w.get("STRT", ("FT", "", ""))[0] or curves[0][1] or "FT"
    strt = _float(w.get("STRT", ("", "0", ""))[1])
    stop = _float(w.get("STOP", ("", "0", ""))[1])
    step = _float(w.get("STEP", ("", "0", ""))[1])
    null = _float(w.get("NULL", ("", "-999.25", ""))[1], -999.25)
    well = w.get("WELL", ("", "", ""))[1]
    api_raw = ""
    for k in ("API", "UWI", "APIN", "API#"):
        v = _dashed(w.get(k, ("", "", ""))[1])
        if _api.api10(v):
            api_raw = v
            break
    base = os.path.basename(path)
    m = re.match(r"^(\d{10}|\d{12}|\d{14})(?:\D|$)", base)   # KGS: 1500130262_<id>.las (more reliable
    if m and _api.api10(m.group(1)):                        # than headers, ~3 % of which are malformed)
        api_raw = m.group(1)
    if not api_raw:
        api_raw = _api.api_from_name(base) or ""
    if not _api.api10(api_raw):
        m = re.match(r"^(\d{10,14})", base)          # KGS: 1500130262_<id>.las
        api_raw = m.group(1) if m else ""
    st = os.stat(path)
    return LasLog(path=os.path.normpath(path), api=api_raw, api10=_api.api10(api_raw), well=well, strt=strt,
                  stop=stop, step=step, null=null, depth_unit=unit, curves=curves, mtime=st.st_mtime,
                  size=st.st_size, wrap=wrap)


@dataclass
class LasData:
    depth: np.ndarray                 # ft, increasing
    curves: dict                      # mnemonic -> np.ndarray (NaN for null)
    log: LasLog

    @property
    def nbytes(self):
        return self.depth.nbytes + sum(a.nbytes for a in self.curves.values())


def read_data(log: LasLog) -> LasData:
    """All curves of a LAS file as float arrays on an increasing depth (ft)."""
    with open(log.path, "rb") as f:
        text = f.read().decode("latin-1", errors="replace")
    i = None
    for m in re.finditer(r"^\s*~A", text, re.M):
        i = m.start()
    if i is None:
        raise ValueError(f"no ~A section in {log.path}")
    body = text[i:].split("\n", 1)[1] if "\n" in text[i:] else ""
    n = len(log.curves)
    a = np.array(body.split(), dtype=object)
    try:
        vals = a.astype(np.float64)
    except ValueError:                 # text values in the data: keep the numeric ones as NaN
        vals = np.array([_float(x, np.nan) for x in a], dtype=np.float64)
    k = vals.size // n
    vals = vals[: k * n].reshape(k, n)
    vals[np.isclose(vals, log.null)] = np.nan
    vals[np.abs(vals) > 1e29] = np.nan
    depth = vals[:, 0]
    if log.depth_unit.upper().startswith("M") and "FT" not in log.depth_unit.upper():
        depth = depth * 3.280839895
    order = np.argsort(depth, kind="stable")
    depth = depth[order]
    curves = {}
    for j, (m, u, d) in enumerate(log.curves[1:], start=1):
        key = m
        while key in curves:
            key += "_"
        curves[key] = np.ascontiguousarray(vals[order, j])
    ok = ~np.isnan(depth)
    return LasData(depth=depth[ok], curves={k: v[ok] for k, v in curves.items()}, log=log)
