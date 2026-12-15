"""Build installable zips of the suite's QGIS plugins, optionally install them.

    python scripts/build.py              # dist/<plugin>-<version>.zip for every plugin
    python scripts/build.py --install    # also copy into the default QGIS 3 profile
    python scripts/build.py welltops     # only some plugins
    python scripts/build.py --share      # dist/GeoSuite-share-<date>.zip: plugin zips + GETTING_STARTED

After --install, enable the plugins in QGIS: Plugins > Manage and Install Plugins > Installed.
"""
from __future__ import annotations

import argparse
import configparser
import os
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGINS = ROOT / "plugins"
DIST = ROOT / "dist"
SKIP = {"__pycache__", ".pytest_cache"}


def plugin_dirs(names=None):
    for p in sorted(PLUGINS.iterdir()):
        if (p / "metadata.txt").exists() and (not names or p.name in names):
            yield p


def files(plugin: Path):
    for p in sorted(plugin.rglob("*")):
        if p.is_dir() or any(s in p.parts for s in SKIP) or p.suffix in (".pyc", ".pyo"):
            continue
        yield p


def build_zip(plugin: Path) -> Path:
    meta = configparser.ConfigParser()
    meta.read(plugin / "metadata.txt", encoding="utf-8")
    version = meta["general"]["version"]
    DIST.mkdir(exist_ok=True)
    out = DIST / f"{plugin.name}-{version}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files(plugin):
            z.write(p, Path(plugin.name) / p.relative_to(plugin))
    return out


def profile_plugins() -> Path:
    base = Path(os.environ.get("APPDATA", Path.home() / ".local" / "share"))
    if sys.platform.startswith("win"):
        return base / "QGIS" / "QGIS3" / "profiles" / "default" / "python" / "plugins"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/QGIS/QGIS3/profiles/default/python/plugins"
    return Path.home() / ".local/share/QGIS/QGIS3/profiles/default/python/plugins"


def install(plugin: Path) -> Path:
    dst = profile_plugins() / plugin.name
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(plugin, dst, ignore=shutil.ignore_patterns(*SKIP, "*.pyc"))
    return dst


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plugins", nargs="*", help="plugin folder names (default: all)")
    ap.add_argument("--install", action="store_true", help="copy into the default QGIS profile")
    ap.add_argument("--share", action="store_true",
                    help="also make one zip to hand to a colleague (plugin zips, GETTING_STARTED.md, LICENSE)")
    a = ap.parse_args()
    zips = []
    for p in plugin_dirs(a.plugins):
        z = build_zip(p)
        zips.append(z)
        print(f"{p.name:12s} zip -> {z}")
        if a.install:
            print(f"{'':12s} installed -> {install(p)}")
    if a.share:
        import datetime
        out = DIST / f"GeoSuite-share-{datetime.date.today():%Y%m%d}.zip"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for f in zips:
                z.write(f, Path("GeoSuite") / f.name)
            for f in ("GETTING_STARTED.md", "SCHEMA.md", "LICENSE"):
                z.write(ROOT / f, Path("GeoSuite") / f)
            for p in plugin_dirs(a.plugins):
                z.write(p / "README.md", Path("GeoSuite") / f"README-{p.name}.md")
        print(f"share bundle -> {out}")


if __name__ == "__main__":
    main()
