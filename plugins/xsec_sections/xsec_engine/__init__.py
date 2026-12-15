"""xsec: geologic cross sections from gridded surfaces.

    from xsec import Surface, sample_section, project_gaps, enforce_order, plot_section, to_geopackage
    sec = sample_section(line, [Surface("dem.tif", "dem", z_scale=3.28084), "B5a_202412.tif", ...],
                         step=50, swath=200, swath_n=9)
    project_gaps(sec, skip=["dem"]); enforce_order(sec, skip=["dem"])
    to_geopackage([sec], "xsec.gpkg")
    fig, ax = plot_section(sec, ve=5)
"""
import os as _os

# geo3d ships MKL 2026 with an older libiomp5md: MKL's default (Intel OpenMP)
# threading layer then dies with Windows error 0xc06d007f on the first
# linear-algebra call (matplotlib fills, scipy filters). TBB works. This only
# helps if xsec is imported before numpy; otherwise set it for the user/session.
del _os  # MKL_THREADING_LAYER workaround removed in the plugin build

from .geom import Polyline
from .paths import extend_line, read_lines, stations, straight_line
from .sample import (Section, Surface, crs_differs, raster_crs, sample_section, sample_surface,
                     surface_name, transform_xy)
from .process import cut_by_bodies, enforce_order, exaggerate_relief, project_gaps, smooth
from .clouds import CloudSlice, add_surface_trace, outline_rings, slice_cloud, trace
from .mesh import Mesh, MeshCut, cut_mesh, mesh_bounds, read_mesh, transform_mesh
from .build import (body_rows, bodies, contact_rows, contacts, trace_rows, traces, unit_rows,
                    units)
from .export import feature_layers, to_csv, to_geopackage
from .plot import dist_factor, load_styles, plot_section, project_wells, section_limits

__all__ = [
    "Section", "Surface", "Polyline", "sample_section", "sample_surface", "surface_name",
    "raster_crs", "transform_xy", "crs_differs",
    "straight_line", "extend_line", "read_lines", "stations",
    "project_gaps", "smooth", "enforce_order", "cut_by_bodies", "exaggerate_relief",
    "CloudSlice", "slice_cloud", "outline_rings", "trace", "add_surface_trace",
    "Mesh", "MeshCut", "read_mesh", "mesh_bounds", "transform_mesh", "cut_mesh",
    "contacts", "units", "bodies", "traces",
    "contact_rows", "unit_rows", "body_rows", "trace_rows",
    "feature_layers", "to_geopackage", "to_csv",
    "plot_section", "load_styles", "project_wells", "dist_factor", "section_limits",
]
__version__ = "0.2.0"
