"""Draw a section: filled units, contacts (dashed where projected), swath spread,
path bends, wells projected onto the line."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .sample import Section

# a neutral default cycle (line, fill)
_CYCLE = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b",
          "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]


def load_styles(path):
    """Styles file (JSON): {"B5a": ["blue", "#0000ff7f"], "dem": {"line": "g", "fill": null}, ...}"""
    raw = json.loads(Path(path).read_text())
    out = {}
    for k, v in raw.items():
        if isinstance(v, dict):
            out[k] = (v.get("line"), v.get("fill"))
        else:
            out[k] = (v[0], v[1] if len(v) > 1 else None)
    return out


def style_for(name, styles, i):
    from matplotlib.colors import to_rgba
    if styles and name in styles:
        line, fill = styles[name]
    else:
        line = _CYCLE[i % len(_CYCLE)]
        fill = None
    if fill is None and line is not None:
        r, g, b, _ = to_rgba(line)
        fill = (r, g, b, 0.35)
    return line, fill


def project_wells(sec: Section, wells, max_offset, name_field=None):
    """Wells within `max_offset` of the path -> rows of (name, dist along
    section, offset from line, row). `wells` is a point GeoDataFrame or a list
    of dicts with x, y (section CRS), name and optionally top/base."""
    out = []
    if isinstance(wells, (list, tuple)):
        it = ((w.get("name", str(i)), w["x"], w["y"], w) for i, w in enumerate(wells))
    else:
        g = wells.to_crs(sec.crs) if getattr(wells, "crs", None) is not None and sec.crs is not None else wells
        it = ((str(r[name_field]) if name_field else str(i),) + tuple(r.geometry.coords[0][:2]) + (r,)
              for i, r in g.iterrows() if r.geometry is not None and not r.geometry.is_empty)
    for name, x, y, row in it:
        d, _, off = sec.path.project([x], [y])
        if off[0] <= max_offset and -max_offset <= d[0] <= sec.path.length + max_offset:
            out.append(dict(name=str(name), dist=float(d[0]), offset=float(off[0]), row=row))
    return out


def _well_value(row, field):
    try:
        v = float(row[field]) if field else np.nan
    except (KeyError, TypeError, ValueError):
        v = np.nan
    return v


_TO_FT = {"metre": 3.28084, "meter": 3.28084, "m": 3.28084, "foot": 1.0, "ft": 1.0,
          "us survey foot": 1.0000020000, "foot_us": 1.000002, "us-ft": 1.000002}


def crs_unit(crs):
    """Linear unit name of a projected CRS ('metre', 'US survey foot', ...) or None."""
    try:
        from pyproj import CRS
        c = CRS.from_user_input(crs)
        return c.axis_info[0].unit_name.lower() if c.is_projected else None
    except Exception:
        return None


def dist_factor(crs, zunits="ft"):
    """Multiplier taking map distance into the elevation unit, so VE is true."""
    u = crs_unit(crs)
    if u is None:
        return 1.0
    to_ft = _TO_FT.get(u, 1.0)
    return to_ft if zunits == "ft" else to_ft / 3.28084


def _fill(ax, ring, holes, k, **kw):
    """Fill a section-space polygon (with optional holes)."""
    if not holes:
        return ax.fill(ring[:, 0] * k, ring[:, 1], **kw)
    from matplotlib.patches import PathPatch
    from matplotlib.path import Path as MPath
    rings = [ring] + list(holes)
    verts = np.vstack([np.column_stack([r[:, 0] * k, r[:, 1]]) for r in rings])
    codes = np.concatenate([[MPath.MOVETO] + [MPath.LINETO] * (len(r) - 2) + [MPath.CLOSEPOLY] for r in rings])
    kw.setdefault("edgecolor", "none")
    return ax.add_patch(PathPatch(MPath(verts, codes), **kw))


def section_limits(sec: Section):
    """(zmin, zmax) over surfaces, cloud points and mesh cuts."""
    vals = [v for v in sec.z.values() if np.isfinite(v).any()]
    vals += [cs.z for cs in sec.clouds if len(cs)]
    vals += [p[:, 1] for mc in sec.meshes for p in mc.pieces]
    if not vals:
        return 0.0, 1.0
    return (min(float(np.nanmin(v)) for v in vals), max(float(np.nanmax(v)) for v in vals))


def plot_section(sec: Section, ax=None, styles=None, ve=1.0, unit_kw=None,
                 lines_only=(), no_fill=(), show_swath=True, show_bends=True,
                 wells=None, well_name_field=None, well_max_offset=None,
                 well_top_field=None, well_base_field=None,
                 labels=True, title=None, zunits="ft", dist_scale=None, figsize=None,
                 show_points=True, point_size=2.0, legend=True, adjustable="box",
                 legend_names=None):
    """Matplotlib cross section. Returns (fig, ax).

    legend_names: {input name: legend label}; inputs sharing a label get one
    legend entry (groups of caverns, for example).

    styles      {name: (line colour, fill colour)} for surfaces, clouds and meshes;
                the fill of a unit is its top surface's fill
    lines_only  surfaces drawn as lines that don't start a filled unit (e.g. 'dem')
    no_fill     surfaces whose unit below is not filled
    wells       point GeoDataFrame; drawn as sticks if within well_max_offset
                (default: 5 % of section length, map units). Stick top/base come from
                well_top_field / well_base_field (elevations) or the section limits.
    zunits      elevation unit of the surfaces ('ft' or 'm').
    dist_scale  map distance -> zunits multiplier; default from the CRS unit
                (UTM metres with ft surfaces -> 3.28084), so the VE is true.
    show_points draw the slab points of point clouds.
    adjustable  'box' (shrink the axes to the VE; figures) or 'datalim' (fill the
                axes and widen the limits instead; interactive views).
    """
    import matplotlib.pyplot as plt

    from .build import body_rows, contact_rows, trace_rows, unit_rows

    styles = styles or {}
    k = dist_scale if dist_scale is not None else dist_factor(sec.crs, zunits)
    D = sec.dist * k                        # plotted distance, in elevation units
    zmin, zmax = section_limits(sec)
    zpad = 0.05 * max(zmax - zmin, 1.0)
    if ax is None:
        if figsize is None:
            w = 16.0
            h = w * (zmax - zmin + 2 * zpad) * (ve or 0) / max(D[-1], 1.0) if ve else 8.0
            figsize = (w, float(np.clip(h, 3.0, 14.0)) + 1.5)
        fig, ax = plt.subplots(figsize=figsize)
    else:
        fig = ax.figure

    relief = getattr(sec, "relief", {}) or {}

    groups = legend_names or {}

    def lab(n):
        """Legend label: the group name for grouped inputs (one entry per group)."""
        if groups.get(n):
            return groups[n]
        return f"{n} (relief \u00d7{relief[n][0]:g})" if n in relief else n

    names_all = list(sec.names) + [c.name for c in sec.clouds] + [m.name for m in sec.meshes]
    col = {n: style_for(n, styles, i) for i, n in enumerate(names_all)}

    # units
    for u in unit_rows(sec, exclude=tuple(lines_only), **(unit_kw or {})):
        if u["top"] in no_fill:
            continue
        _fill(ax, u["sec_ring"], u.get("sec_holes"), k, facecolor=col[u["top"]][1], lw=0, zorder=1)

    # bodies (cloud outlines, closed mesh cuts)
    seen = set()
    for b in body_rows(sec):
        ring = b["sec_ring"]
        line, fill = col[b["layer"]]
        ax.fill(ring[:, 0] * k, ring[:, 1], facecolor=fill, edgecolor=line,
                lw=1.4, zorder=4 if b["kind"] == "mesh_cut" else 3.5,
                label=None if lab(b["layer"]) in seen else lab(b["layer"]))
        seen.add(lab(b["layer"]))

    # swath spread
    if show_swath and sec.swath:
        for n in sec.names:
            z, sd = sec.z[n], sec.z_std.get(n)
            if sd is None:
                continue
            ax.fill_between(D, z - sd, z + sd, color=col[n][0], alpha=0.12, lw=0, zorder=2)

    # contacts
    for c in contact_rows(sec):
        xy = c["sec_xy"]
        proj = c["kind"] == "projected"
        ax.plot(xy[:, 0] * k, xy[:, 1], color=col[c["surface"]][0], lw=1 if proj else 1.8,
                ls="--" if proj else "-", zorder=3,
                label=None if lab(c["surface"]) in seen else lab(c["surface"]))
        seen.add(lab(c["surface"]))

    # cloud points and open traces / mesh cuts
    if show_points:
        for cs in sec.clouds:
            if len(cs):
                ax.scatter(cs.d * k, cs.z, s=point_size, color=col[cs.name][0], alpha=0.6,
                           lw=0, zorder=4.5, label=None if lab(cs.name) in seen else lab(cs.name))
                seen.add(lab(cs.name))
    for t in trace_rows(sec):
        xy = t["sec_xy"]
        ax.plot(xy[:, 0] * k, xy[:, 1], color=col[t["layer"]][0], lw=1.6, zorder=4.6,
                label=None if lab(t["layer"]) in seen else lab(t["layer"]))
        seen.add(lab(t["layer"]))
    # surface labels at the left end of each surface's first sampled run
    if labels:
        import matplotlib.patheffects as pe
        for n in sec.names:
            z = sec.z[n]
            ok = np.where(np.isfinite(z))[0]
            if len(ok):
                j = ok[0]
                ax.text(D[j], z[j], " " + lab(n), color=col[n][0], fontsize=8,
                        va="bottom", ha="left", zorder=6,
                        path_effects=[pe.withStroke(linewidth=2.5, foreground="white")])

    # bends in a user-drawn path
    if show_bends:
        for d in sec.st.vertex_dist:
            ax.axvline(d * k, color="0.6", lw=0.6, ls=":", zorder=0)

    # wells
    top_level = 0
    if wells is not None and len(wells):
        mo = well_max_offset if well_max_offset is not None else 0.05 * sec.path.length
        last_d, level = -np.inf, 0
        for w in sorted(project_wells(sec, wells, mo, well_name_field), key=lambda w: w["dist"]):
            # stagger labels of wells closer than ~10 % of the section (a view
            # fitted at a VE can show more than the section's length)
            level = (level + 1) % 4 if w["dist"] - last_d < 0.10 * sec.path.length else 0
            top_level = max(top_level, level)
            last_d = w["dist"]
            r = w["row"]
            t = _well_value(r, well_top_field)
            b = _well_value(r, well_base_field)
            t = t if np.isfinite(t) else zmax
            b = b if np.isfinite(b) else zmin
            ax.plot([w["dist"] * k] * 2, [t, b], color="k", lw=1.2, zorder=5)
            ax.annotate(f"{w['name']}\n({w['offset'] * k:.0f} {zunits} off)", (w["dist"] * k, t),
                        xytext=(0, 2 + 20 * level), textcoords="offset points",
                        ha="center", va="bottom", fontsize=7, zorder=6,
                        arrowprops=dict(arrowstyle="-", color="0.5", lw=0.5) if level else None)

    # ends, axes
    ax.text(0, 1.01, sec.name, transform=ax.get_xaxis_transform(), ha="left", va="bottom",
            fontsize=14, fontweight="bold")
    ax.text(D[-1], 1.01, sec.name + "'", transform=ax.get_xaxis_transform(),
            ha="right", va="bottom", fontsize=14, fontweight="bold")
    ax.set_xlim(0, D[-1])
    ax.set_ylim(zmin - zpad, zmax + zpad)
    ax.set_xlabel(f"Distance along section ({zunits})")
    ax.set_ylabel(f"Elevation ({zunits})")
    ax.grid(True, ls="--", alpha=0.3)
    if ve:
        ax.set_aspect(ve, adjustable=adjustable)
    sub = (f"VE {ve:g}x" if ve else "auto aspect") + (f", swath {sec.swath * k:.0f} {zunits}" if sec.swath else "")
    slabs = sorted({c.halfwidth for c in sec.clouds})
    if slabs:
        sub += ", slab " + "/".join(f"\u00b1{h * k:.0f}" for h in slabs) + f" {zunits}"
    ax.set_title(title or f"{sec.name} - {sec.name}'   ({sub})", fontsize=10, loc="center", pad=22 + 20 * top_level)
    if legend and seen:
        ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1.0), fontsize="x-small", framealpha=0.8)
    return fig, ax
