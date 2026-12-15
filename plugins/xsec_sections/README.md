# Xsec Cross Sections (QGIS plugin)

Geologic cross sections from gridded horizons, 3D point clouds and triangle
meshes, previewed live and exported as figures and 3D GeoPackage layers.

## Quick start (demo data)

1. *Processing Toolbox → Xsec cross sections → Create salt-dome demo data*.
   Pick a folder; the layers are added to the project. Set the project CRS
   to EPSG:26915 if it isn't already.
2. Click the **Xsec** toolbar button (or *Raster → Xsec → Xsec cross sections*). The control dock opens on the right
   and the section view at the bottom.
3. *Section line*: choose **From layer** → `section_lines`, name field `name`
   (or press **Draw on map** and click a line; right click finishes).
4. *Inputs*: **+ Rasters** → `dem_ft` and the five horizons;
   **+ Point layers** → `top_of_salt`, `caprock_top`, `cavern_1_sonar`;
   **+ Mesh files** → `cavern_2.stl`.
   - The DEM gets the role *Line only* (names containing dem/dtm/topo do).
   - `top_of_salt` is a *Body*. In its settings (…), tick **Close the base**
     (the shell is open at the bottom) and **Cuts horizons**. Names with
     salt/diapir/TOS get both by default.
   - `caprock_top` is a *Surface* (a trace through the points); set its
     trace to `max` for an upper envelope.
5. *Sampling*: station step 50, point slab half-width 60.
6. Press **Update section**. Pick A or B in the section view, set the VE,
   and hover: a yellow marker follows the cursor on the map.
7. **Export figure…** (SVG/PNG/PDF, one file per section) or
   **Export GeoPackage…** (3D layers, optionally added to the project).

## Inputs and roles

| input | role | drawn as |
|---|---|---|
| raster | **Horizon** | The top of a unit, filled down to the next horizon. Horizons are listed top to bottom, or use *Sort rasters by elevation*. |
| raster | **Line only** | A line (a DEM, a marker horizon). It isn't filled, gap-filled or order-clipped. |
| points | **Body** | Slab points plus a closed outline: sonar cavern shots, a salt-diapir shell. Several bodies on one line stay separate, and overhangs are kept. |
| points | **Surface** | Slab points plus a trace (binned median/mean/max/min), e.g. top of caprock. |
| points | **Horizon** | The trace joins the horizon stack and is filled like a raster horizon. |
| points | **Points** | Slab points only. |
| mesh | **Mesh cut** | The exact cut of an STL / GOCAD TSurf (.ts) / OBJ mesh by the section plane. Closed cuts (a watertight cavern) are filled; small gaps in non-watertight meshes are stitched. |

The **Section CRS** line above the table shows the CRS sections are built in
(the project CRS) and links to the project properties. Rasters and point
layers in other CRSs are reprojected, and their EPSG code is shown in grey.
Mesh files store no CRS. When one is added, its CRS is taken from the
project layers whose extent holds it. Check it in the EPSG column (red
**set** means none was found), or click there to choose one. A mesh that
lands far from a section is reported in the message bar.

Table tips:

- **+ Rasters / + Point layers** pre-tick the layers selected in the
  Layers panel. In the picker, Shift/Ctrl-click rows and press Space to
  tick them all.
- Shift/Ctrl-click names in the table to select several inputs. **Remove**,
  ⤒ ▲ ▼ ⤓ (top, up, down, bottom) act on all of them.
- **Selected ▾** (also on right-click in the table) edits many inputs at
  once, for example 40 cavern STLs:
  - **Select all meshes** (or all point clouds, or all rasters);
  - set the CRS of the selected meshes or of all meshes, or guess it from
    the project layers;
  - set the z scale, z offset, opacity or one colour;
  - turn horizon cutting on or off;
  - turn inputs on or off, or remove them;
  - **Group as…** / **Ungroup** / **Select group**.
- **Groups**: inputs in a group, such as 40 cavern STLs as "Caverns", share
  one colour and opacity and get a single legend entry with the group's
  name. Changing the colour of one member changes them all.
  - Grouped rows show in italics with a tint of the group colour.
  - An input's group can also be set in its … settings.
  - Exported features carry a `group` field.
- With several meshes selected, choosing a CRS in any one of their EPSG
  cells sets it for all of them.
- When several mesh files are added at once, each one's CRS is guessed
  from its extent. Any that no project layer covers get one shared "choose
  a CRS" prompt.
- **Reset…** clears the inputs, or puts every setting back to its default.

Per-input settings (the … button):

- **Z scale / offset**: for example 3.28084 for a metre DEM on a feet
  section, or −1 for depths.
- **Z field**: for 2D points; empty means the geometry Z.
- **Slab half-width**: overrides the section default for this input.
- **Close the base**: for bodies whose shell is open at the bottom (top of
  salt). The outline is closed along the base of the section's data, and
  with walls where the shell runs off the ends of the line.
- **Cuts horizons**: horizons stop at the body. Units are clipped exactly
  against its outline, so beds dragged up against a salt flank still fill up
  to the salt.
- **Mesh CRS**: the CRS of the mesh coordinates. Not set means the section
  CRS. SaltPy STLs, for example, are in UTM metres. **Guess** takes it from
  the project layers.
- **Relief exaggeration** (rasters and point clouds): stretches one
  surface's relief, typically the ground, so it reads on a true-scale
  section. The formula is z′ = centre + factor·(z − centre). The centre
  stays where it is: by default the middle of the surface's range on each
  section, or an elevation you give, such as ground level, which keeps
  crossing sections consistent. The legend shows "(relief ×10)". Exports
  carry the exaggerated values.

## How it samples

- **Working CRS.** Sections use the project CRS, which must be projected.
  If it isn't, the line layer's CRS or the first raster's is used. Rasters,
  point layers and meshes in other CRSs are reprojected. Distances are in
  CRS units and are converted to the elevation unit, so the VE is true
  (UTM metres with feet elevations: ×3.28084).
- **Rasters** are sampled bilinearly (or nearest) at stations spaced by the
  *station step*. The default step is the finest raster cell. A *swath*
  averages several parallel paths, and its ±1σ spread is drawn as a light
  band. Nodata, 0 (unless *Raster value 0 is data* is ticked) and the
  *Also no data* values are masked before interpolating.
- **Gaps** in a horizon are filled by hanging it off the neighbouring
  horizon at their mean separation, and drawn dashed. **Order clipping**
  stops a horizon rising above the one over it (pinch-outs).
- **Point clouds** are cut by a slab (the shaded band on the map): every
  point within the half-width of the path is projected onto the section.
  Body outlines are alpha shapes. Delaunay edges no longer than about 4×
  the local point spacing (and long enough to close each body) form walls,
  and everything enclosed by walls is the body. So a ring of shell points
  gives a solid section. Bodies farther apart than about 10× the spacing
  stay separate.
- **Bent paths** work throughout. Stations follow the path, bends are drawn
  as dotted verticals, and each segment cuts meshes in its own plane.

## Outputs

GeoPackage layers. Map space uses the section CRS with Z, so the layers can
be viewed in the QGIS 3D map view:

| layer | geometry | contents |
|---|---|---|
| `lines`, `labels` | LineString, Point | section paths with A / A′ labels |
| `contacts` | LineString Z | horizon contacts (`kind` = sampled / projected) |
| `units` | Polygon Z | vertical curtains between horizons, with thickness and area |
| `bodies` | Polygon Z | point-cloud outlines and closed mesh cuts |
| `traces` | LineString Z | surface traces and open mesh cuts |
| `cloud_points` | Point Z | slab points, with distance `d` and `offset` |
| `section_*` | 2D, no CRS | the same in section space (x = distance, y = elevation), for CAD |

The curtains are vertical, so in plan view they have no area. That's
expected; look at them in 3D.

## Processing algorithms

- **Cross sections (rasters, point clouds, meshes)**: everything above for
  every line of a layer. It writes a GeoPackage plus figures, so it can be
  used in batch mode or models.
- **Point cloud slab along lines**: the slab points with `d`, `offset`
  and `z`.
- **Cut mesh along lines**: mesh cuts as LineString Z, with `closed` and
  `area`.
- **Create salt-dome demo data**.

## Requirements

numpy and matplotlib, which the QGIS Windows and macOS installers bundle.
scipy is used for point-cloud outlines; without it they fall back to
shapely's concave hull. shapely is used for exact clipping of horizons
against bodies; without it the stations inside a body are dropped. On Linux,
install `python3-scipy python3-shapely python3-matplotlib` if your
distribution's QGIS lacks them.

## Licence

GNU GPL v2 or later (see LICENSE).
