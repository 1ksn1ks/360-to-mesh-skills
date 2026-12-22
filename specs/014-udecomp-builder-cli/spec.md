# Feature Specification: udecomp watertight builder, Blender 4.2 LTS bridge and real-cloud CLI

**Feature Branch**: `014-udecomp-builder-cli`

**Created**: 2026-12-22

**Status**: In progress

**Input**: Turn any validated `udecomp` `card.json` into closed, 2-manifold, outward solids with manifold3d
(Apache-2.0, optional): every union, weld and subtract of the card, plus a watertight wrap for open and fallback
meshes (G8, G10). A thin Blender 4.2 LTS script, run over files, writes a `.blend`. A command line runs
`pipeline.run` on a real PLY cloud and builds the result. The `udecomp` core stays numpy + scipy.

Research note: [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md), section 16.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Watertight solids from a card (Priority: P1)

**Independent Test**: `python tests/test_udecomp_build.py` (numpy, scipy, manifold3d).

1. **Given** the G1 box card, **Then** one closed shell of 30 m³ with outward normals.
2. **Given** the B8 gate card (array of 14 bars, missing [5, 6, 7]), **Then** exactly the 11 present bars are
   built, and every solid is watertight.
3. **Given** the G8 card with the helm 1.5σ̄ above the tower, **Then** a seam band closes it into one shell,
   and no part moves. **Given** the helm 10σ̄ above the tower, **Then** the join is reported as not welded.
4. **Given** the G8 raw cloud through `pipeline.run`, **Then** the built compound is watertight and every union
   join is welded or overlapping.
5. **Given** the G10 half-dome seen only from outside, **Then** the wrap is one closed genus-0 shell that keeps
   ≥ 95 % of the points within its offset + 3σ, with no membrane over the open base.
6. **Given** a broken card (invalid, unknown family, NaN, mesh part without points, cutter in a union,
   degenerate part), **Then** a `BuildError` and no file.

### User Story 2 - Real-cloud CLI (Priority: P1)

**Independent Test**: `python tests/test_udecomp_cli.py` (with `--core` in the numpy + scipy matrix).

1. **Given** G1 as binary and as ASCII PLY, **Then** the same card from both, one box within 5 cm, and a
   watertight build.
2. **Given** G1 without normals, **Then** normals and σ (within 20 % of 1 cm) are estimated, and the box is found.
3. **Given** an empty, header-only, truncated, z-less, NaN or garbage file, **Then** exit 2 with a reason and no
   card.
4. **Given** `--build` without manifold3d, **Then** exit 4 with an install hint.

### User Story 3 - Blender 4.2 LTS `.blend` (Priority: P2)

**Independent Test**: `python tests/test_udecomp_blender.py --blender BLENDER` (CI job `blender`).

1. **Given** the built solids, **Then** `scripts/udecomp_to_blend.py` saves a `.blend` with one object per solid
   and Principled materials per part, and its own checks pass.
2. **Given** that `.blend`, **Then** the existing `mesh_check.py --no-logic` passes: closed solids, 0 non-manifold
   edges, no inside-out faces.

### Edge Cases

- A gap above 3σ̄ is never welded: the join is reported, and the solids stay separate closed shells.
- No part ever moves: a part held by two parents keeps both seams.
- Roughness and metallic are not measured by a point cloud, so they are written as labelled defaults.
- Per-part silhouettes and creases on real images, and recess repairs, are Spec 015.

## Requirements *(mandatory)*

- **FR-001**: `import udecomp.pipeline`, `udecomp.build` and `udecomp.cli` work with numpy + scipy only.
  manifold3d is imported only inside `udecomp/build.py` functions, and bpy only in `scripts/udecomp_to_blend.py`.
- **FR-002**: No SAM, no AGPL or NC code or weights, no GPL import (plyfile excluded), no photo textures, no VLM
  numbers, and no place names, usernames, personal paths or per-building values.
- **FR-003**: Every emitted solid passes the independent numpy check: 0 boundary edges, 0 non-manifold edges, and
  every component's volume > 0.
- **FR-004**: Tolerances come from the card (σ̄, TOUCH_K) or from the points (spacing). Grid and point caps are
  compute budgets, and they are reported. Nothing is tuned to a test.
- **FR-005**: CI keeps the numpy + scipy `udecomp` matrix, adds a build job with manifold3d, and adds a Blender
  4.2 LTS round trip.

## Success Criteria *(mandatory)*

- **SC-001**: All GitHub CI jobs pass. `main` is fast-forwarded only after that.
- **SC-002**: The Ubuntu block runs the new scripts in a clean venv, and each prints PASS.
