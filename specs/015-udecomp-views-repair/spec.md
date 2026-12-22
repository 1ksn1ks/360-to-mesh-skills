# Feature Specification: udecomp per-part views, recess repair, missing volumes and wrap completion

**Feature Branch**: `015-udecomp-views-repair`

**Created**: 2026-12-22

**Status**: In progress

**Input**: The four items left by Spec 014 (research note §16.6). (1) A per-part multi-view renderer from real
`frames.json` poses. Its free-space, silhouette and crease evidence comes from the photographs and is attributed
to parts, occlusion included, and it feeds the MDL terms in place of evidence splatted from the true surface.
(2) The §8 recess / opening action as a `subtract` join. (3) Missing volumes from outlines seen in ≥ 3 views ≥ 30°
apart. (4) The offset wrap cropped to its support, closed against locked seams, decimated at σ̄, and optionally
remeshed by QuadriFlow in Blender 4.2 LTS. (5) The CLI takes `--frames` with `--images`. The core stays
numpy + scipy.

Research note: [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md), section 17.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Evidence from photographs, attributed to parts (Priority: P1)

**Independent Test**: `python tests/test_udecomp_render.py` (numpy, scipy).

1. **Given** two boxes, the far one partly behind the near one, **Then** the near box owns the occluding
   contour, and the far box's hidden silhouette belongs to no part.
2. **Given** a photograph of G1 against a sky, **Then** free space lies only on true background, and the observed
   contour lies within 1.5 px of the true contour.
3. **Given** G1 with photograph evidence, **Then** MDL selects the prism.
4. **Given** 1000 frames around an object, **Then** 150–300 are kept with even coverage. **Given** 40 frames,
   all 40 are kept and the shortfall is reported.

### User Story 2 - Recess and opening repair (Priority: P1)

**Independent Test**: `python tests/test_udecomp_recess.py`.

1. **Given** a wall with a 1.2 × 1.0 m recess 0.20 m deep, **Then** one subtract cutter is found, with its
   outline within 2h + 3σ̄ and its depth within 3σ̄, and the action passes the relative-gain stop.
2. **Given** a through opening seen to the sky, **Then** the cutter goes through the wall.
3. **Given** a flat wall, or a wall with a data hole and nothing behind it, **Then** no cutter.
4. **Given** the repaired card, **Then** the builder carries out the subtract join, and the result is watertight.

### User Story 3 - Missing volumes from views (Priority: P2)

**Independent Test**: `python tests/test_udecomp_volumes.py`.

1. **Given** G1 and a second box with no points, seen in 12 ring views, **Then** one box is accepted near the
   truth.
2. **Given** the same box in 2 views, or in 3 views within 20°, **Then** it is refused, and the reason is
   recorded.

### User Story 4 - Wrap completion (Priority: P2)

**Independent Test**: `python tests/test_udecomp_build.py` (manifold3d); `python tests/test_udecomp_blender.py
--blender PATH` (QuadriFlow).

1. **Given** a dome wrap on a locked tower, **Then** the cropped wrap is watertight, its union with the tower is
   one shell, and no wrap volume is left inside the tower.
2. **Given** a remesher that returns an open mesh, **Then** that mesh is rejected, and the decimated mesh is
   kept.

### User Story 5 - Real input on the command line (Priority: P1)

**Independent Test**: `python tests/test_udecomp_cli.py`.

1. **Given** a cloud, `frames.json` and PNG images, **Then** `summary.json` records the views, the per-part
   view terms, the recesses and the volumes.
2. **Given** a missing image, an image of the wrong size or an unreadable PNG, **Then** exit 2 with a reason.

### Edge Cases

- A view with no sky has no free space; its other pixels are object or unknown.
- A part hidden in a view gets no evidence there.
- A data hole without evidence behind it is never cut.
- A volume that only one or two views see, or views less than 30° apart, is never added.
- QuadriFlow output that is open, or farther than σ̄ from the input, is never kept.

## Requirements *(mandatory)*

- **FR-001** `udecomp/render.py`: cameras from `frames.json`, the 150–300 view subset, per-part z-buffer
  render (id map, silhouette and occluding contours, seams, visible creases), evidence from photographs (sky
  mixture, free / object / unknown, Y/u/v edges), attribution.
- **FR-002** `mdl.view_bits` accepts occluder depth and contour-explained edges. The pipeline re-scores and
  repairs parts with attributed evidence when the evidence comes from images.
- **FR-003** Signed distances and a `Difference` model; the recess action in `repair.py`; cutters written as
  extrusion parts with `subtract` joins.
- **FR-004** `udecomp/volumes.py`: outlines, carving, ≥ 3 views pairwise ≥ 30°, oriented-box proposal, MDL and
  free-space acceptance.
- **FR-005** `build.wrap_part`: support, wrap, crop minus locked neighbours, `simplify(σ̄)`, optional QuadriFlow
  through `scripts/udecomp_quadriflow.py`, always watertight.
- **FR-006** CLI `--images`, an own PNG reader, Pillow optional; summary fields.
- **FR-007** Every threshold is derived in §17.3 from noise or geometry; none is tuned to pass a test.

## Success Criteria *(mandatory)*

- **SC-001** All known-good and known-bad rows of §17.4 pass in GitHub CI.
- **SC-002** Both numpy + scipy matrix rows, the builder job and the Blender job stay green.
- **SC-003** `import udecomp.pipeline` works with manifold3d, Pillow and bpy blocked.
