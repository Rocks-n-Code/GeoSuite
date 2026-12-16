"""Reference (published or other-machine) tops from a table.

A *source* is a file, optionally with a layer and a column mapping, written as one
string so it can be listed and saved::

    C:/data/ks_tops.txt                                    (columns found by name)
    C:/data/salt.gpkg?layer=public_tops_hutchinson         (one GeoPackage layer)
    C:/data/picks.csv?api=API&md=top_md&base=base_md&fixed=Hutchinson%20Salt&where=confidence&in=high,medium

Tables that can be read:

* delimited text (``.txt``, ``.csv``, ``.tsv``; comma, tab, ``;`` or ``|``), e.g. the
  Kansas Geological Survey tops download;
* GeoPackage / SQLite layers (read with Python's sqlite3, no GDAL needed);
* anything else GDAL/OGR opens as a table: shapefile or dBASE, Excel ``.xlsx``,
  LibreOffice ``.ods``, FileGDB...

Two layouts:

* *long*: one row per pick, with a formation-name column (FORMATION, UNIT, ...);
* *one row per well*: no name column; the depth (and base) columns are the pick, and
  the pick takes a fixed name (``fixed=``, by default the layer or file name).

Without a mapping, columns are found by name, case-insensitive (``COLS``). The
mapping keys: ``api``, ``name``, ``md``, ``base``, ``source``, ``fixed`` (pick name
when there is no name column), ``where`` + ``in`` (keep only rows whose ``where``
column is one of the comma-separated ``in`` values; ``true``/``false`` also match
1/0).

Depths are measured depths (ft). A base becomes a pick named "<name> base".
The file is indexed once by API and the index is cached (keyed by the source, file
size and time), so a 2-million-row file loads in about a second after the first time.
"""
from __future__ import annotations

import csv
import gzip
import json
import os
import sqlite3
from collections import Counter
from typing import Iterator, Optional
from urllib.parse import parse_qsl, quote, urlencode

from . import api as _api

COLS = dict(
    api=("api_number", "api", "api10", "api_10", "api14", "uwi", "api_no", "api_num", "well_api", "uwi10",
         "api_num_nodash", "api_number_nodash"),
    name=("formation", "formation_name", "top_name", "fm", "unit", "marker", "horizon", "surface",
          "pick_name", "zone", "name"),
    md=("top", "top_md", "md", "md_top", "top_depth", "depth", "pick", "pick_md", "top_ft", "depth_ft"),
    base=("base", "base_md", "md_base", "base_depth", "bottom", "bot", "base_ft"),
    source=("source", "interpreter", "author", "picker"),
)
ROLES = ("api", "name", "md", "base", "source")
TEXT_EXT = (".txt", ".csv", ".tsv", ".dat", ".asc", ".prn")
SQLITE_EXT = (".gpkg", ".sqlite", ".db")


# ------------------------------------------------------------------ sources
def parse_source(src: str) -> tuple[str, dict]:
    """(path, options) from a source string."""
    path, _, q = str(src).partition("?")
    return path, dict(parse_qsl(q, keep_blank_values=False))


def make_source(path: str, opts: Optional[dict] = None) -> str:
    path = os.path.normpath(path)
    opts = {k: v for k, v in (opts or {}).items() if v not in (None, "")}
    return path + ("?" + urlencode(opts, quote_via=quote, safe=",") if opts else "")


def describe(src: str) -> str:
    """Short text for a list: file name, layer, fixed name."""
    path, o = parse_source(src)
    s = os.path.basename(path)
    if o.get("layer"):
        s += f" : {o['layer']}"
    if o.get("fixed") and not o.get("name"):
        s += f" (as {o['fixed']})"
    if o.get("where"):
        s += f" [{o['where']} in {o.get('in', '')}]"
    return s


# ------------------------------------------------------------------- tables
def _kind(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in SQLITE_EXT:
        return "sqlite"
    if ext in TEXT_EXT or ext == "":
        return "text"
    return "ogr"


def _sniff(path: str):
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        head = f.read(16384)
    try:
        return csv.Sniffer().sniff(head, delimiters=",\t;|")
    except csv.Error:
        return csv.excel_tab if head.count("\t") > head.count(",") else csv.excel


def _sqlite(path: str):
    return sqlite3.connect(f"file:{quote(os.path.abspath(path).replace(os.sep, '/'))}?mode=ro", uri=True)


def _ogr():
    from osgeo import ogr  # only for tables that are neither text nor GeoPackage
    ogr.UseExceptions()
    return ogr


def layers(path: str) -> list[str]:
    """Layer (table) names of a file; [''] for a text file."""
    k = _kind(path)
    if k == "text":
        return [""]
    if k == "sqlite":
        con = _sqlite(path)
        try:
            try:
                rws = con.execute("SELECT table_name FROM gpkg_contents "
                                  "WHERE data_type IN ('features','attributes') ORDER BY table_name").fetchall()
            except sqlite3.DatabaseError:
                rws = con.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                                  "AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'rtree_%' "
                                  "AND name NOT LIKE 'gpkg_%' ORDER BY name").fetchall()
        finally:
            con.close()
        return [r[0] for r in rws]
    ds = _ogr().Open(path)
    return [ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())]


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


_GEOM_TYPES = {"BLOB", "POINT", "MULTIPOINT", "LINESTRING", "MULTILINESTRING", "POLYGON", "MULTIPOLYGON",
               "GEOMETRY", "GEOMETRYCOLLECTION", "POINTZ", "POINTM", "POINTZM"}


def header(path: str, layer: str = "") -> list[str]:
    k = _kind(path)
    if k == "text":
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
            return [h.strip().strip('"') for h in next(csv.reader(f, _sniff(path)), [])]
    if k == "sqlite":
        layer = layer or layers(path)[0]
        con = _sqlite(path)
        try:
            return [r[1] for r in con.execute(f"PRAGMA table_info({_q(layer)})")
                    if (r[2] or "").upper() not in _GEOM_TYPES]
        finally:
            con.close()
    ds = _ogr().Open(path)
    lyr = ds.GetLayerByName(layer) if layer else ds.GetLayer(0)
    d = lyr.GetLayerDefn()
    return [d.GetFieldDefn(i).GetName() for i in range(d.GetFieldCount())]


def rows(path: str, layer: str, cols: list[str], limit: int = 0) -> Iterator[list]:
    """The given columns of every row (values as read: str for text, typed for tables)."""
    k = _kind(path)
    n = 0
    if k == "text":
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
            rd = csv.reader(f, _sniff(path))
            head = [h.strip().strip('"') for h in next(rd, [])]
            idx = [head.index(c) for c in cols]
            need = max(idx) if idx else -1
            for row in rd:
                if len(row) <= need:
                    continue
                yield [row[i] for i in idx]
                n += 1
                if limit and n >= limit:
                    return
        return
    if k == "sqlite":
        layer = layer or layers(path)[0]
        # identifiers can't be bound parameters: only names the file itself lists are used,
        # quoted, on a read-only connection
        if layer not in layers(path):
            raise ValueError(f"no layer {layer!r}")
        known = set(header(path, layer))
        bad = [c for c in cols if c not in known]
        if bad:
            raise ValueError(f"no column {bad[0]!r} in {layer}")
        query = " ".join(("SELECT", ", ".join(_q(c) for c in cols), "FROM", _q(layer)))
        if limit:
            query = " ".join((query, "LIMIT", str(int(limit))))
        con = _sqlite(path)
        try:
            for r in con.execute(query):
                yield list(r)
        finally:
            con.close()
        return
    ds = _ogr().Open(path)
    lyr = ds.GetLayerByName(layer) if layer else ds.GetLayer(0)
    for feat in lyr:
        yield [feat.GetField(c) for c in cols]
        n += 1
        if limit and n >= limit:
            return


def guess(head: list[str]) -> dict:
    """Column for each role found by name, case-insensitive ('' when none)."""
    low = {}
    for h in head:
        low.setdefault(h.strip().lower(), h)
    return {role: next((low[k] for k in COLS[role] if k in low), "") for role in ROLES}


def _num(v) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None          # NaN -> None


def _norm(v) -> str:
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip().lower() if v is not None else ""


def default_name(path: str, layer: str = "") -> str:
    return layer or os.path.splitext(os.path.basename(path))[0]


class RefTops:
    def __init__(self, path: str = ""):
        self.path = path
        self.by_api: dict[str, list[tuple[str, float, str]]] = {}
        self.names: Counter = Counter()

    def for_well(self, api, names=None) -> list[tuple[str, float, str]]:
        """[(name, md, source)] for a well, optionally only the given names."""
        rws = self.by_api.get(_api.api10(api), [])
        if names is not None:
            names = set(names)
            rws = [r for r in rws if r[0] in names]
        return rws

    def __len__(self):
        return sum(len(v) for v in self.by_api.values())

    @classmethod
    def merge(cls, parts: list) -> "RefTops":
        """One set from several sources. A row without a source gets its file (and
        layer) name, so the sources can be told apart in the section."""
        if len(parts) == 1:
            return parts[0]
        rt = cls("\n".join(p.path for p in parts))
        for p in parts:
            tag = describe(p.path)
            for a, rws in p.by_api.items():
                rt.by_api.setdefault(a, []).extend((n, md, src or tag) for n, md, src in rws)
            rt.names.update(p.names)
        return rt

    @classmethod
    def load_many(cls, sources, cache_dir: str = "", progress=None) -> "RefTops":
        return cls.merge([cls.load(s, cache_dir, progress) for s in sources]) if sources else cls()

    # ------------------------------------------------------------ read
    @staticmethod
    def mapping(src: str) -> dict:
        """The column for each role of a source: its options, else found by name."""
        path, o = parse_source(src)
        layer = o.get("layer", "")
        head = header(path, layer)
        cols = guess(head)
        if any(r in o for r in ROLES):          # an explicit mapping: no guessing
            cols = {r: o.get(r, "") for r in ROLES}
        for r in ROLES:
            if cols[r] and cols[r] not in head:
                raise ValueError(f"{describe(src)}: no column {cols[r]!r}")
        return cols

    @classmethod
    def read(cls, src: str, progress=None) -> "RefTops":
        rt = cls(src)
        path, o = parse_source(src)
        layer = o.get("layer", "")
        cols = cls.mapping(src)
        if not cols["api"] or not cols["md"]:
            raise ValueError(f"{describe(src)}: needs an API column and a depth column "
                             f"(found: {', '.join(header(path, layer))}). Double-click it in the list "
                             f"to choose the columns.")
        fixed = o.get("fixed") or default_name(path, layer)
        where = o.get("where", "")
        keep = {s.strip().lower() for s in o.get("in", "").split(",") if s.strip()}
        if keep & {"true", "yes"}:
            keep |= {"1", "true"}
        if keep & {"false", "no"}:
            keep |= {"0", "false"}
        use = list(dict.fromkeys([cols["api"], cols["md"]] + [c for c in (cols["base"], cols["name"],
                                                                         cols["source"], where) if c]))
        pos = {c: i for i, c in enumerate(use)}
        for k, row in enumerate(rows(path, layer, use)):
            if progress and k % 200000 == 0:
                progress(k)
            if where and keep and _norm(row[pos[where]]) not in keep:
                continue
            a = _api.api10(row[pos[cols["api"]]])
            if not a:
                continue
            name = str(row[pos[cols["name"]]] or "").strip() if cols["name"] else fixed
            if not name:
                continue
            s = str(row[pos[cols["source"]]] or "").strip() if cols["source"] else ""
            for v, nm in ((row[pos[cols["md"]]], name),
                          (row[pos[cols["base"]]] if cols["base"] else None, name + " base")):
                md = _num(v)
                if md is None:
                    continue
                rt.by_api.setdefault(a, []).append((nm, md, s))
                rt.names[nm] += 1
        return rt

    # ----------------------------------------------------------- cache
    @staticmethod
    def _key(src: str) -> str:
        path, _ = parse_source(src)
        st = os.stat(path)
        return f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}|{src}|v2"

    @classmethod
    def load(cls, src: str, cache_dir: str = "", progress=None) -> "RefTops":
        cache = None
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)
            import hashlib
            h = hashlib.sha1(str(src).lower().encode(), usedforsecurity=False).hexdigest()[:12]
            cache = os.path.join(cache_dir, f"reftops_{h}.json.gz")
            if os.path.exists(cache):
                try:
                    with gzip.open(cache, "rt", encoding="utf-8") as f:
                        d = json.load(f)
                    if d.get("key") == cls._key(src):
                        rt = cls(src)
                        rt.by_api = {k: [tuple(r) for r in v] for k, v in d["by_api"].items()}
                        rt.names = Counter(d["names"])
                        return rt
                except Exception:  # noqa: BLE001
                    rt = None                                 # a bad cache is rebuilt below
        rt = cls.read(src, progress)
        if cache:
            tmp = cache + ".tmp"
            with gzip.open(tmp, "wt", encoding="utf-8") as f:
                json.dump(dict(key=cls._key(src), by_api=rt.by_api, names=rt.names), f)
            os.replace(tmp, cache)
        return rt
