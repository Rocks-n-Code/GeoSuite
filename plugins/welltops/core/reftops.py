"""Reference (published) tops from a delimited text file, such as the Kansas
Geological Survey tops download (``ks_tops.txt``: KID, API_NUMBER, ...,
FORMATION, TOP, BASE, SOURCE ...).

Columns are found by name, case-insensitive:

* API:        API_NUMBER, API, UWI, API_NUM_NODASH, API10, API14
* name:       FORMATION, FORMATION_NAME, TOP_NAME, FM, NAME, SURFACE
* depth:      TOP, MD, DEPTH, TOP_MD, PICK
* base:       BASE, BASE_MD (optional; a base becomes a pick named "<name> base")
* source:     SOURCE, INTERPRETER, AUTHOR (optional)

The file is indexed once by API and the index is cached next to the plugin
settings (keyed by file size and time), so a 2-million-row file loads in
about a second after the first time.
"""
from __future__ import annotations

import csv
import gzip
import json
import os
from collections import Counter
from typing import Optional

from . import api as _api

COLS = dict(
    api=("api_number", "api", "uwi", "api_num_nodash", "api10", "api14", "api_no"),
    name=("formation", "formation_name", "top_name", "fm", "name", "surface", "horizon"),
    md=("top", "md", "depth", "top_md", "pick", "top_depth"),
    base=("base", "base_md", "base_depth"),
    source=("source", "interpreter", "author"),
)


def _find(header: list[str], keys) -> Optional[int]:
    low = [h.strip().strip('"').lower() for h in header]
    for k in keys:
        if k in low:
            return low.index(k)
    return None


def _sniff(path: str):
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        head = f.read(8192)
    try:
        return csv.Sniffer().sniff(head, delimiters=",\t;|")
    except csv.Error:
        return csv.excel


class RefTops:
    def __init__(self, path: str = ""):
        self.path = path
        self.by_api: dict[str, list[tuple[str, float, str]]] = {}
        self.names: Counter = Counter()

    def for_well(self, api, names=None) -> list[tuple[str, float, str]]:
        """[(name, md, source)] for a well, optionally only the given names."""
        rows = self.by_api.get(_api.api10(api), [])
        if names is not None:
            names = set(names)
            rows = [r for r in rows if r[0] in names]
        return rows

    def __len__(self):
        return sum(len(v) for v in self.by_api.values())

    @classmethod
    def merge(cls, parts: list) -> "RefTops":
        """One set from several files. A row without a source gets its file name, so
        the files can be told apart in the section."""
        if len(parts) == 1:
            return parts[0]
        rt = cls("|".join(p.path for p in parts))
        for p in parts:
            tag = os.path.basename(p.path)
            for a, rows in p.by_api.items():
                rt.by_api.setdefault(a, []).extend((n, md, src or tag) for n, md, src in rows)
            rt.names.update(p.names)
        return rt

    @classmethod
    def load_many(cls, paths, cache_dir: str = "", progress=None) -> "RefTops":
        return cls.merge([cls.load(p, cache_dir, progress) for p in paths]) if paths else cls()

    # ------------------------------------------------------------ read
    @classmethod
    def read(cls, path: str, progress=None) -> "RefTops":
        rt = cls(path)
        dialect = _sniff(path)
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
            rd = csv.reader(f, dialect)
            header = next(rd)
            ia, inm, imd = _find(header, COLS["api"]), _find(header, COLS["name"]), _find(header, COLS["md"])
            ib, isrc = _find(header, COLS["base"]), _find(header, COLS["source"])
            if ia is None or inm is None or imd is None:
                raise ValueError(f"{os.path.basename(path)}: needs API, formation-name and depth columns "
                                 f"(found: {', '.join(header)})")
            need = max(x for x in (ia, inm, imd, ib, isrc) if x is not None)
            for k, row in enumerate(rd):
                if len(row) <= need:
                    continue
                a = _api.api10(row[ia])
                if not a:
                    continue
                name = row[inm].strip()
                src = row[isrc].strip() if isrc is not None else ""
                for v, nm in ((row[imd], name), (row[ib] if ib is not None else "", name + " base")):
                    try:
                        md = float(v)
                    except ValueError:
                        continue
                    rt.by_api.setdefault(a, []).append((nm, md, src))
                    rt.names[nm] += 1
                if progress and k % 200000 == 0:
                    progress(k)
        return rt

    # ----------------------------------------------------------- cache
    @staticmethod
    def _key(path: str) -> str:
        st = os.stat(path)
        return f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}"

    @classmethod
    def load(cls, path: str, cache_dir: str = "", progress=None) -> "RefTops":
        cache = None
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)
            import hashlib
            h = hashlib.sha1(os.path.abspath(path).lower().encode(), usedforsecurity=False).hexdigest()[:12]
            cache = os.path.join(cache_dir, f"reftops_{h}.json.gz")
            if os.path.exists(cache):
                try:
                    with gzip.open(cache, "rt", encoding="utf-8") as f:
                        d = json.load(f)
                    if d.get("key") == cls._key(path):
                        rt = cls(path)
                        rt.by_api = {k: [tuple(r) for r in v] for k, v in d["by_api"].items()}
                        rt.names = Counter(d["names"])
                        return rt
                except Exception:  # noqa: BLE001
                    pass
        rt = cls.read(path, progress)
        if cache:
            tmp = cache + ".tmp"
            with gzip.open(tmp, "wt", encoding="utf-8") as f:
                json.dump(dict(key=cls._key(path), by_api=rt.by_api, names=rt.names), f)
            os.replace(tmp, cache)
        return rt
