"""An index of depth-registered raster logs by API.

``LogIndex.scan(folders)`` walks the folders once and collects every
calibrated image:

1. A LogVision output folder with a ``summary.jsonl`` is read from that file
   alone (14,500 KS images in a few seconds). Per-image ``*.json.gz`` files are
   read only in folders without a summary.
2. ``.LIC`` / ``.DRA`` files found next to their image. A calibration written by
   hand (any creator other than LogVision) replaces LogVision's for the same
   image.

The index is cached as gzipped JSON and reloaded with ``LogIndex.load``.
"""
from __future__ import annotations

import gzip
import json
import os
import re
import time
from typing import Callable, Iterable, Optional

from . import api as _api
from .calibedit import creator_of
from .las import LasLog, read_header
from .calib import IMAGE_EXT, LogImage, read_dra, read_lic, read_logvision_result, read_logvision_summary

VERSION = 3              # 2: LAS files


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


class LogIndex:
    def __init__(self, images: Iterable[LogImage] = (), folders: Iterable[str] = ()):
        self.folders = list(folders)
        self.by_path: dict[str, LogImage] = {}
        self.by_api: dict[str, list[LogImage]] = {}
        self.built = 0.0
        self.las_by_path: dict[str, LasLog] = {}
        self.las_by_api: dict[str, list[LasLog]] = {}
        self.stats = dict(folders=0, summaries=0, results=0, calibrations=0, images=0,
                          uncalibrated=0, missing=[], las=0, las_read=0, las_failed=0)
        for im in images:
            self.add(im)

    # ------------------------------------------------------------ build
    def add(self, im: LogImage, replace: bool = True):
        if not im.api10:
            return
        k = _norm(im.path)
        old = self.by_path.get(k)
        if old is not None:
            if not replace:
                return
            self.by_api[old.api10] = [x for x in self.by_api.get(old.api10, []) if x is not old]
        self.by_path[k] = im
        self.by_api.setdefault(im.api10, []).append(im)

    def add_las(self, lg: LasLog):
        if not lg.api10:
            return
        k = _norm(lg.path)
        old = self.las_by_path.get(k)
        if old is not None:
            self.las_by_api[old.api10] = [x for x in self.las_by_api.get(old.api10, []) if x is not old]
        self.las_by_path[k] = lg
        self.las_by_api.setdefault(lg.api10, []).append(lg)

    @classmethod
    def scan(cls, folders: Iterable[str], progress: Optional[Callable[[str, int], None]] = None,
             cancelled: Optional[Callable[[], bool]] = None, subfolders: bool = True,
             extra: Iterable[str] = (), previous: Optional["LogIndex"] = None) -> "LogIndex":
        """Index every calibrated image in the folders and, by default, in all their
        subfolders (county folders, LogVision runs, ...).

        progress(message, n_images); cancelled() -> True stops the scan.
        ``idx.stats`` counts folders walked, calibration files read and raster
        images found without any calibration. ``extra``: more LIC/DRA files to
        read (registrations edited in Well Tops), as paths or (path, image path).
        LAS files are indexed by their header; ``previous`` (the last index) lets
        unchanged LAS files be reused without reading them again.
        """
        idx = cls(folders=folders)
        hand: list[str] = []
        covered: set[str] = set()      # image names a summary.jsonl already accounts for
        covered_t = 0.0                # newest summary time: older LIC/DRA files are LogVision's
        images: dict[str, str] = {}    # normcase path -> path of every raster image seen
        st = idx.stats
        n = 0
        old_las = previous.las_by_path if previous is not None else {}
        las_todo = []
        for root in idx.folders:
            if not os.path.isdir(root):
                st["missing"].append(root)
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                if cancelled and cancelled():
                    return idx
                dirnames[:] = sorted(d for d in dirnames if subfolders and not _skip_dir(d))
                st["folders"] += 1
                if "summary.jsonl" in filenames:
                    sp = os.path.join(dirpath, "summary.jsonl")
                    try:
                        lv, names = _read_summary(sp)
                    except OSError:
                        lv, names = [], set()
                    for im in lv:
                        idx.add(im, replace=False)
                    covered |= names
                    try:
                        covered_t = max(covered_t, os.path.getmtime(sp))
                    except OSError:
                        pass
                    st["summaries"] += 1
                    if progress:
                        progress(f"{dirpath}: summary.jsonl", len(idx.by_path))
                mtimes = None
                for f in sorted(filenames):
                    fl = f.lower()
                    p = os.path.join(dirpath, f)
                    if fl.endswith(".las"):
                        las_todo.append(p)
                        continue
                    if fl.endswith(IMAGE_EXT):
                        images[_norm(p)] = p
                        continue
                    if fl.endswith(".json.gz"):
                        stem, kind = fl[:-8], "lv"
                    elif fl.endswith(".json") and fl != "summary.json":
                        stem, kind = fl[:-5], "lv"
                    elif fl.endswith((".lic", ".dra")):
                        stem, kind = fl[:-4], "cal"
                    else:
                        continue
                    if stem in covered:
                        # LogVision's own output is already in the summary; a LIC/DRA
                        # rewritten by hand (Well Tops, Petra...) still counts
                        if kind == "cal":
                            if mtimes is None:
                                mtimes = _mtimes(dirpath)
                            if mtimes.get(f, 0.0) > covered_t + 2 and \
                                    not creator_of(p).lower().startswith("logvision"):
                                hand.append(p)
                        continue
                    if kind == "cal":
                        hand.append(p)
                        continue
                    try:
                        im = read_logvision_result(p)
                    except Exception:  # noqa: BLE001
                        im = False                            # unreadable result: skip it
                    if im is False:
                        continue
                    st["results"] += 1
                    if im is not None:
                        idx.add(im, replace=False)
                if progress and len(idx.by_path) != n:
                    n = len(idx.by_path)
                    progress(dirpath, n)
        seen = {_norm(p) for p in hand}
        todo = [(p, "") for p in hand]
        for e in extra:
            p, image = (e, "") if isinstance(e, str) else (e[0], e[1] or "")
            if os.path.exists(p) and _norm(p) not in seen:
                seen.add(_norm(p))
                todo.append((p, image if image and os.path.exists(image) else ""))
        todo.sort(key=lambda t: t[0].lower().endswith(".lic"))   # a LIC (more detail) wins over its DRA
        for p, image in todo:
            if cancelled and cancelled():
                break
            try:
                im = read_lic(p, image) if p.lower().endswith(".lic") else read_dra(p, image)
            except Exception:  # noqa: BLE001
                im = False                                    # unreadable calibration: skip it
            if im is False:
                continue
            st["calibrations"] += 1
            if im is None:
                continue
            by_lv = creator_of(p).lower().startswith("logvision")
            idx.add(im, replace=not by_lv)
        t_prog = time.time()
        for i, p in enumerate(las_todo):
            if cancelled and cancelled():
                break
            k = _norm(p)
            try:
                stt = os.stat(p)
            except OSError:
                continue
            o = old_las.get(k)
            if o is not None and o.mtime == stt.st_mtime and o.size == stt.st_size:
                idx.add_las(o)
                continue
            try:
                lg = read_header(p)
            except Exception:  # noqa: BLE001
                lg = None
            st["las_read"] += 1
            if lg is None or not lg.api10:
                st["las_failed"] += 1
                continue
            idx.add_las(lg)
            if progress and time.time() - t_prog > 2:
                t_prog = time.time()
                progress(f"LAS {i + 1:,}/{len(las_todo):,}", len(idx.by_path))
        st["las"] = len(idx.las_by_path)
        st["images"] = len(images)
        st["uncalibrated"] = sum(1 for k in images if k not in idx.by_path)
        if progress:
            progress("done", len(idx.by_path))
        idx.built = time.time()
        return idx

    def scan_report(self) -> str:
        """One line about the last scan, for the user."""
        st = self.stats
        msg = f"{len(self):,} registered logs on {self.n_wells:,} wells"
        if st.get("las"):
            msg += f"; {st['las']:,} LAS files on {len(self.las_by_api):,} wells"
        msg += f"; {st['folders']:,} folders scanned"
        if st["uncalibrated"]:
            msg += (f"; {st['uncalibrated']:,} of {st['images']:,} images in these folders have no"
                    " depth registration (not run yet, or LogVision found no depth scale; LogVision output"
                    " kept in another folder must be added too)")
        if st["missing"]:
            msg += "; not found: " + ", ".join(st["missing"])
        return msg

    # ------------------------------------------------------------- query
    def __len__(self):
        return len(self.by_path)

    @property
    def n_wells(self) -> int:
        return len(self.by_api)

    def logs_for(self, api) -> list[LogImage]:
        return list(self.by_api.get(_api.api10(api), []))

    def las_for(self, api) -> list[LasLog]:
        return list(self.las_by_api.get(_api.api10(api), []))

    def has(self, api) -> bool:
        """A registered raster or a LAS file for the well."""
        a = _api.api10(api)
        return a in self.by_api or a in self.las_by_api

    def has_raster(self, api) -> bool:
        return _api.api10(api) in self.by_api

    def has_las(self, api) -> bool:
        return _api.api10(api) in self.las_by_api

    def apis(self) -> set:
        return set(self.by_api) | set(self.las_by_api)

    def best(self, api, window=None):
        """(LogImage, LogSection) to show first for a well, or (None, None)."""
        best = None
        for im in self.logs_for(api):
            s = im.best_section(window)
            if s is None:
                continue
            ov = 0.0
            if window:
                ov = max(0.0, min(s.bottom_md, window[1]) - max(s.top_md, window[0]))
            key = (ov > 0, s.in_per_100ft or s.ppf, ov, s.bottom_md - s.top_md)
            if best is None or key > best[0]:
                best = (key, im, s)
        return (best[1], best[2]) if best else (None, None)

    # -------------------------------------------------------------- cache
    def save(self, path: str):
        d = dict(version=VERSION, built=self.built, folders=self.folders, stats=self.stats,
                 images=[im.to_dict() for im in self.by_path.values()],
                 las=[lg.to_dict() for lg in self.las_by_path.values()])
        tmp = path + ".tmp"
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: str) -> "LogIndex":
        with gzip.open(path, "rt", encoding="utf-8") as f:
            d = json.load(f)
        if d.get("version") != VERSION:
            raise ValueError("index cache from another version; rebuild it")
        idx = cls((LogImage.from_dict(x) for x in d["images"]), d.get("folders", []))
        idx.built = d.get("built", 0.0)
        idx.stats.update(d.get("stats", {}))
        for x in d.get("las", []):
            idx.add_las(LasLog.from_dict(x))
        return idx


_SKIP = {"$recycle.bin", "system volume information", "__pycache__", ".git", "lost+found"}


def _mtimes(folder: str) -> dict:
    """{file name: mtime} of a folder; free on Windows (from the directory listing)."""
    out = {}
    try:
        with os.scandir(folder) as it:
            for e in it:
                try:
                    out[e.name] = e.stat().st_mtime
                except OSError:
                    pass
    except OSError:
        pass
    return out


def _skip_dir(name: str) -> bool:
    return name.lower() in _SKIP or name.startswith(".")


def _read_summary(path: str):
    """(registered images, lower-case names of every image the summary lists)."""
    names = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = _NAME.search(line)
            if m:
                names.add(os.path.splitext(os.path.basename(m.group(1).replace("\\\\", "/")))[0].lower())
    return read_logvision_summary(path), names


_NAME = re.compile(r'"path":\s*"([^"]+)"')
