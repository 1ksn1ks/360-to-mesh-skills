# Feature Specification: udecomp open items (gain stop, free space, real photographs, remesh, volume families, speed, curved recesses)

**Feature Branch**: `016-udecomp-open-items`

**Created**: 2026-12-22

**Status**: In progress

**Input**: The seven items left by Spec 015 (research note §17.6). (1) A gain stop that judges a small feature on
its own region. (2) Free space beyond the sky, from visibility. (3) Synthetic photographs with shadows, specular
reflections, vegetation and exposure changes; the evidence fixed where they break it. (4) QuadriFlow or another
free remesher against the unchanged σ̄ gate. (5) Missing volumes in the part families (cylinder, gable prism),
chosen by MDL. (6) Timings at 150–300 views at full size; the bottleneck removed without changing results.
(7) Recesses in curved faces. The core stays numpy + scipy.

Research note: [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md), section 18.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Small features on big parts (Priority: P1)

**Independent Test**: `python tests/test_udecomp_recess.py`.

1. **Given** a 1.2 × 1.6 m niche in a 6 m wall, **Then** it is cut, with its mouth within 2h + 3σ̄ and its depth
   within 3σ̄.
2. **Given** a flat wall, a data hole, or a data hole with scattered outliers behind it, **Then** no cutter.

### User Story 2 - Free space without sky (Priority: P1)

**Independent Test**: `python tests/test_udecomp_freespace.py`.

1. **Given** a through opening seen only against ground and a backdrop (no sky in any view), **Then** the
   opening is cut through the wall.
2. **Given** a textureless data hole with ground and the wall's back face behind it, **Then** no free space on
   the wall and no cutter.
3. **Given** a niche seen without sky, **Then** it stays a recess, never an opening.

### User Story 3 - Photographs with real-world effects (Priority: P1)

**Independent Test**: `python tests/test_udecomp_photo_effects.py`.

1. **Given** texture, a gradient sky with clouds, cast shadows and exposure changes between frames, **Then** G1
   is a prism, the opening is cut, the missing box is found, and the flat wall and data hole get nothing.
2. **Given** glass that mirrors the sky over a data hole, **Then** no opening.
3. **Given** foliage with no points against the sky, **Then** no volume, with the reason recorded.

### User Story 4 - Remeshing (Priority: P3)

**Independent Test**: `python tests/test_udecomp_blender.py --blender PATH`.

1. **Given** the dome wrap, **Then** the remesh is kept only if closed and within σ̄ of the wrap both ways;
   otherwise the wrap stays and the reason is recorded. The study's numbers are in §18.5.

### User Story 5 - Missing volumes other than boxes (Priority: P2)

**Independent Test**: `python tests/test_udecomp_volumes.py`.

1. **Given** G1 and an unpointed cylinder in 12 views, **Then** a cylinder is accepted near the truth.
2. **Given** the cylinder in 2 views, or in 3 views within 20°, **Then** refused.
3. **Given** the unpointed box, **Then** still a box.

### User Story 6 - Speed (Priority: P2)

**Independent Test**: `python scripts/udecomp_bench_views.py --views 150 --width 1024 --height 768`.

1. **Given** the W2 opening at 12, 150 and 300 views, **Then** the timings before and after are reported, and
   the card digest is the same before and after every pure speed change.

### User Story 7 - Recesses in curved faces (Priority: P2)

**Independent Test**: `python tests/test_udecomp_recess.py`.

1. **Given** a niche in a cylinder wall, **Then** the cutter opens the whole mouth and its floor is within 3σ̄.
2. **Given** a plain cylinder or a data hole in it, **Then** no cutter.

### Edge Cases

- A point that does not pass photo-consistency in a view gives no free space in that view.
- A back face is never the visible surface.
- An outline that is mostly textured is never a missing volume.
- A remesh that is open or farther than σ̄ from the wrap is never kept.

## Requirements *(mandatory)*

- **FR-001** Rule 3 takes its relative margin on the data the action recodes (§18.3 item 1).
- **FR-002** `render.observe_images` adds a free-depth map from front-facing points that pass the NCC visibility
  test; `mdl.view_bits`, `repair._free_behind` and `volumes.propose` read it.
- **FR-003** `render.photograph` takes texture, sky, clouds, shadows, glass, foliage and exposure keywords
  (synthetic suite only); `volumes.propose` refuses textured outlines.
- **FR-004** `scripts/udecomp_quadriflow.py --shrinkwrap`; the σ̄ gate unchanged; remesh study in §18.5.
- **FR-005** `volumes.propose` offers box, cylinder and gable prisms, refined on the outline XOR and chosen by MDL.
- **FR-006** Speed changes with identical cards; V′ applied to the MDL view terms.
- **FR-007** The recess cutter spans from the outermost mouth sample to the floor along its own axis.
- **FR-008** Every threshold is derived in §18.3; none is tuned to pass a test.

## Success Criteria *(mandatory)*

- **SC-001** All rows of §18.4 pass in GitHub CI.
- **SC-002** Both numpy + scipy matrix rows, the builder job and the Blender job stay green.
- **SC-003** `import udecomp.pipeline` works with manifold3d, Pillow and bpy blocked.
