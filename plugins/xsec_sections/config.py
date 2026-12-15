"""Section configuration: the inputs and options of a cross section, as plain
data (serialised to JSON in the QGIS project)."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

# roles per input kind
RASTER_ROLES = ("horizon", "line")              # filled unit top / line only (DEM, marker)
POINT_ROLES = ("body", "surface", "horizon", "points")
MESH_ROLES = ("cut",)

ROLE_LABELS = {
    "horizon": "Horizon",
    "line": "Line only",
    "body": "Body",
    "surface": "Surface",
    "points": "Points",
    "cut": "Mesh cut",
}
ROLE_LABELS_POINTS_HORIZON = "Horizon"
ROLE_TIPS = {
    "horizon": "A horizon: the top of a unit, filled down to the next horizon",
    "line": "Drawn as a line only: no unit fill, no gap filling or order clipping (a DEM, a marker)",
    "body": "Slab points plus a closed outline (sonar cavern, salt shell); can cut horizons",
    "surface": "Slab points plus a trace line through them (top of caprock)",
    "points": "Slab points only",
    "cut": "The mesh cut by the section plane; closed cuts are filled",
}
ROLE_TIPS_POINTS_HORIZON = "A trace through the points that joins the horizon stack (filled like a raster horizon)"

PALETTE = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b",
           "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]


@dataclass
class InputItem:
    kind: str                     # 'raster' | 'points' | 'mesh'
    name: str
    layer_id: str = ""            # raster / points: QGIS layer id
    path: str = ""                # mesh: file path
    role: str = "horizon"
    enabled: bool = True
    color: str = "#1f77b4"
    fill_alpha: float = 0.35
    z_scale: float = 1.0
    z_offset: float = 0.0
    z_field: str = ""             # points: '' = geometry Z
    crs: str = ""                 # mesh: CRS of the file ('' = section CRS)
    close_base: bool = False      # body: close the shell along its base
    cuts: bool = False            # body / mesh: blank horizons inside its outline (salt)
    trace_stat: str = "median"    # surface: median | mean | max | min
    slab: float = 0.0             # points: slab half-width override (0 = section default)
    relief: float = 1.0           # raster / points: exaggerate the relief about a centre (1 = off)
    relief_about: float | None = None   # centre elevation; None = middle of the range on the section
    group: str = ""               # inputs in a group share colour / opacity and one legend entry

    def label(self):
        return self.name


@dataclass
class SectionConfig:
    # path
    line_source: str = "drawn"    # 'drawn' | 'layer'
    drawn: list = field(default_factory=list)   # [[x, y], ...] in section CRS
    drawn_crs: str = ""
    line_layer_id: str = ""
    name_field: str = ""
    selected_only: bool = False
    extend: float = 0.0
    # sampling
    step: float = 0.0             # 0 = auto (finest raster cell, else length / 500)
    swath: float = 0.0
    swath_n: int = 9
    stat: str = "mean"
    method: str = "bilinear"
    slab: float = 0.0             # 0 = auto (1 % of the section length)
    keep_zero: bool = False
    nodata: str = "-9999, -99999, -999999"   # extra raster no-data values (fills with wrong metadata)
    order: str = "given"          # 'given' | 'z'
    # clean-up
    project_gaps: bool = True
    enforce_order: bool = True
    smooth: float = 0.0
    min_thickness: float = 0.0
    # display
    ve: float = 0.0               # 0 = fit the view
    zunits: str = "ft"
    dist_scale: float = 0.0       # 0 = from the CRS
    show_points: bool = True
    point_size: float = 3.0
    wells_layer_id: str = ""
    wells_name_field: str = ""
    wells_top_field: str = ""
    wells_base_field: str = ""
    wells_max_offset: float = 0.0
    items: list = field(default_factory=list)

    # ------------------------------------------------------------ helpers
    def to_json(self):
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text):
        d = json.loads(text) if text else {}
        items = [InputItem(**{k: v for k, v in it.items() if k in InputItem.__dataclass_fields__})
                 for it in d.pop("items", [])]
        cfg = cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        cfg.items = items
        return cfg

    def groups(self):
        """{input name: group} for grouped inputs."""
        return {it.name: it.group for it in self.items if it.group}

    def group_names(self):
        out = []
        for it in self.items:
            if it.group and it.group not in out:
                out.append(it.group)
        return out

    def set_group(self, items, group):
        """Put `items` in `group` ('' = ungroup). They take the colour and
        opacity of the group's existing members, or of the first item."""
        group = (group or "").strip()
        items = list(items)
        if not items:
            return
        if group:
            ref = next((it for it in self.items if it.group == group and it not in items), items[0])
            for it in items:
                it.group = group
                it.color, it.fill_alpha = ref.color, ref.fill_alpha
        else:
            for it in items:
                it.group = ""

    def sync_group(self, item):
        """Copy `item`'s colour and opacity to the rest of its group."""
        if item.group:
            for it in self.items:
                if it.group == item.group:
                    it.color, it.fill_alpha = item.color, item.fill_alpha

    def null_values(self):
        vals = [] if self.keep_zero else [0.0]
        for t in str(self.nodata or "").replace(";", ",").split(","):
            t = t.strip()
            if t:
                try:
                    vals.append(float(t))
                except ValueError:
                    pass
        return tuple(vals)

    def enabled(self, kind=None):
        return [i for i in self.items if i.enabled and (kind is None or i.kind == kind)]

    def next_color(self):
        used = {i.color for i in self.items}
        for c in PALETTE:
            if c not in used:
                return c
        return PALETTE[len(self.items) % len(PALETTE)]

    def unique_name(self, name):
        names = {i.name for i in self.items}
        if name not in names:
            return name
        k = 2
        while f"{name}_{k}" in names:
            k += 1
        return f"{name}_{k}"


_DEM = re.compile(r"(^|[^a-z])(dem|dtm|dsm|topo|lidar|elev|ground|surface_elev)", re.I)
_CAP = re.compile(r"cap ?rock|caprock|(^|[^a-z])toc([^a-z]|$)|top.?of.?cap", re.I)
_SALT = re.compile(r"salt|diapir|dome|(^|[^a-z])tos([^a-z]|$)|top.?of.?salt", re.I)
_SONAR = re.compile(r"sonar|cavern|cwr|dmv|shots?", re.I)


def guess_role(kind, name):
    """A sensible default role (and close_base) from the layer name."""
    if kind == "raster":
        return ("line" if _DEM.search(name) else "horizon"), False
    if kind == "mesh":
        return "cut", False
    if _CAP.search(name):
        return "surface", False
    if _SONAR.search(name):
        return "body", False
    if _SALT.search(name):
        return "body", True
    return "body", False
