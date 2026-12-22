# Feature Specification: gate checks for the universal method

**Feature Branch**: `018-gate-checks-universal-method`

**Created**: 2026-12-22

**Status**: In progress

**Input**: Make the gate enforce the universal method's checks from files that already exist. Open item 2 of
settings-log row 127, plus the two gaps found in spec 017:
- PARTS.md registry and counts (review check 6);
- the negative-word scan (review check 5);
- the per-part fit pass (section 4b), including `work/planefit/<id>/<part>/`;
- card checks only where the object has roofed volumes, and the PARTS.md inventory otherwise.

`edge_gate_mode` stays `warn`. No held-out split, planted defects or blind naming.

Research note: [docs/research/gate-checks-universal-method.md](../../docs/research/gate-checks-universal-method.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - No invented or missing parts (Priority: P1)

**Independent Test**: `parts_gate.registry` on mesh_check objects and a PARTS.md.

1. **Given** an object with no row, **Then** the gate fails and names it.
2. **Given** a row whose instance count differs from its locked count, **Then** the gate fails.
3. **Given** a PASS row with no object, or a row with fewer than 2 proof frames, **Then** the gate fails.

### User Story 2 - A defect written down is not a PASS (Priority: P1)

**Independent Test**: `parts_gate.negative_lines`.

1. **Given** a HANDOFF or review line naming a PASS part with a word from check 5, **Then** the gate fails with the
   file, the line and the word.
2. **Given** the same word negated in its clause ("no gap"), **Then** it does not fail.

### User Story 3 - Sizes are proved per part (Priority: P1)

**Independent Test**: `parts_gate.part_fits` on metrics written by `metrics_file.write_metrics`.

1. **Given** a `fit` part, **Then** it passes only with >= 2 scoring frames, each with median <= 4 px and >= 10
   samples, in a result newer than the newest `.blend`.
2. **Given** a fit only in `work/planefit/<id>/<part>/`, **Then** the gate and the stage fit reader find it.

### User Story 4 - Every object is checked (Priority: P1)

**Independent Test**: `check_building` with an empty card.

1. **Given** card checks on and a card with no parts, **Then** `card_check` is skipped and PARTS.md is required.

### Edge Cases

- An array built as one object with a fixed-count Array modifier counts as its fixed count. A mirror counts 2 per
  axis. An array that is not fixed-count fails with "array count not fixed".
- Blender suffixes (`.001`), numbered (`_02`) and handed (`_L`, `_R`) copies map to their row.
- No object list (the gate ran without `--mesh-check`) under `require`: the registry fails and says why.

## Requirements *(mandatory)*

- **FR-001** `parts_gate.py` (stdlib): PARTS.md reader, registry, negative words, per-part fit.
- **FR-002** `mesh_check.py` records `instances` per object (`instance_count`).
- **FR-003** `artifact_gate.py`:
  - `--parts-check off|auto|require` (CLI `auto`, `check_building` `off`);
  - the mesh_check JSON object list;
  - card scope.
- **FR-004** `stage_sessions.fit_metrics_files` reads `work/planefit/<id>/*/metrics.json`.
- **FR-005** Factory: `GATE_KEYS`, `gate_cmd` and the template set `parts_check: "require"`.
- **FR-006** Tests in `tests/test_parts_gate.py`, wired into CI. Known-bad index rows. Settings-log row 129.
- **FR-007** No new thresholds. `edge_gate_mode` stays `warn`.

## Success Criteria *(mandatory)*

- **SC-001** Every GitHub CI job is green on the branch head, and `main` is fast-forwarded to it.
- **SC-002** Every known-good case passes and every known-bad case fails with its rule's line.
