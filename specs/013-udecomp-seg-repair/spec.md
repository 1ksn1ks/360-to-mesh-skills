# Feature Specification: udecomp segmentation, parent-plane locking and repair tree

**Feature Branch**: `013-udecomp-seg-repair`

**Created**: 2026-12-21

**Status**: In progress

**Input**: Complete the pure-Python `udecomp/` core: stage 2 segmentation without SAM, a parent plane locked by
repeated children, and the residual-driven repair tree with a relative-gain stop. Together they give an end-to-end
pipeline from a raw noisy scene cloud to a validated `card.json`. MIT, numpy and scipy only.

Research note: [docs/research/universal-decomposition.md](../../docs/research/universal-decomposition.md), sections 3, 8 and 15.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Segmentation without labels (Priority: P1)

**Independent Test**: `python tests/test_segment.py`.

1. **Given** a flat wall with a painted stripe that arrives as two 3D lines and a chromaticity band (B11),
   **Then** it stays one patch.
   **Given** the same line on a 25° fold or a 10 cm step, **Then** it is cut.
2. **Given** G1–G5, G7, G9 and B4 at σ = 8 cm, **Then** patches are pure (≥ 0.95 against the generator labels)
   and smooth surfaces are not over-segmented.
3. **Given** the gate (G6, B8), **Then** posts, rail and every observed bar are separated, and the bars are
   tubes.
4. **Given** the noise cube (B1), **Then** there is no patch.

### User Story 2 - Parent plane locked by repeated children (Priority: P1)

**Independent Test**: `python tests/test_parent_lock.py`.

1. **Given** a wall seen as a thin noisy sliver with 8 window frames in a row, **Then** the locked wall plane is
   within 0.5° and 1 cm of the truth, closer than the free fit, and MDL keeps the lock.
2. **Given** the frames 0.5 m in front of the wall, or a row tilted 10°, **Then** the lock is refused and the
   wall is unchanged.

### User Story 3 - Repair tree and end-to-end pipeline (Priority: P1)

**Independent Test**: `python tests/test_repair_e2e.py`.

1. **Given** a cone forced to start as a prism (B7), **Then** it reaches `ngon_revolve` N = ∞ in ≤ 2 accepted
   actions.
2. **Given** two coplanar slabs with a gap of 1.5σ (B6) under 3 seeds, **Then** the tree terminates within its
   limits, never repeats a cycle hash, and gives the same part count and families for every seed.
3. **Given** a plane with pure noise, **Then** no action is accepted.
4. **Given** the raw clouds of G1, G8, the B8 gate and the wall with frames, without labels, **Then** the
   pipeline returns a valid card:
   - G1: a prism;
   - G8: a prism tower, an N = 8 helm and dormers, joined by locked welds;
   - B8 gate: posts, a rail and one array of 14 with mask [5, 6, 7];
   - wall with frames: the wall locked.

### Edge Cases

- Chromaticity and 3D lines are optional; without them, segmentation uses geometry only.
- Per-part silhouette and crease terms need the real renderer (Spec 014). With evidence, the pipeline applies
  only the free-space reject.
- Recess (`subtract`) repairs need signed residuals and views. They are not in this spec.

## Requirements *(mandatory)*

- **FR-001**: `udecomp/` imports only the standard library, numpy and scipy. No SAM, no learned weights, no
  place names, personal paths or per-building values.
- **FR-002**: Every threshold is derived from noise or geometry, or is a section 3/8 value, and is argued in
  section 15.3. None is tuned to a test.
- **FR-003**: A soft boundary (3D line, colour edge) only lowers the odds. It never cuts a surface alone.
- **FR-004**: A parent lock is kept only when it preserves or improves total description length.
- **FR-005**: The repair tree obeys the section 8 stop rules: relative gain, monotone DL, depth, retries, tabu
  and cycle hash.
- **FR-006**: CI job `udecomp` runs the three new tests on both matrix rows.

## Success Criteria *(mandatory)*

- **SC-001**: All GitHub CI jobs pass; `main` is fast-forwarded only then.
- **SC-002**: The Ubuntu block runs all ten `udecomp` scripts in a clean venv and each prints PASS.
