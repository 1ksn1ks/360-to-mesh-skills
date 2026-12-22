# Feature Specification: planted defects and blind naming

**Feature Branch**: `020-planted-defects-blind-naming`

**Created**: 2026-12-22

**Status**: Done (branch pushed; testing and merge on Ubuntu)

**Input**: Later step 1 of spec 019. Make review checks 3 (blind naming) and 4 (planted defects) of
`360-visual-qa/SKILL.md` real: tools that run them through the existing judge plumbing, deterministic records, and
gate enforcement in `parts_gate.py` / `artifact_gate.py`. `edge_gate_mode` stays `warn`. No thin-part, curved-grid or
curved-edge tools.

Research note: [docs/research/planted-defects-blind-naming.md](../../docs/research/planted-defects-blind-naming.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A rubber-stamp reviewer is caught (Priority: P1)

**Independent Test**: `planted_defects.run_audit` with an injected judge and renderer.

1. **Given** a reviewer that fails every planted copy for its own reason and passes the real copy, **Then** the
   audit is PASSED.
2. **Given** a reviewer that passes a planted copy, or fails it for another reason, **Then** the audit is FAILED
   and the gate voids every PASS row of the object.
3. **Given** an object without a repeated part, **Then** `array_missing` is listed as skipped and every other kind
   is planted.

### User Story 2 - The audit keeps pace (Priority: P1)

**Independent Test**: `parts_gate.planted_check`.

1. **Given** PASS rows and no audit, **Then** require fails and auto warns.
2. **Given** 6 PASS rows and only an audit run at 0, **Then** the gate fails (every 5 parts).
3. **Given** an audit older than the newest `.blend`, or of another `.blend`, **Then** the gate fails.

### User Story 3 - A part is what a stranger would call it (Priority: P1)

**Independent Test**: `blind_naming.name_part`, `parts_gate.naming_check`.

1. **Given** a close-up answered with the PARTS.md noun, a plural or a listed synonym, **Then** match.
2. **Given** a different or generic answer, **Then** the gate fails the PASS row.
3. **Given** 2 mismatches in a row on an `organic` part, **Then** the gate asks for NEEDS_REVIEW.
4. **Given** the request, **Then** it holds no part id, noun, object id or file name, and the image no text chunk.

## Requirements *(mandatory)*

- **FR-001** `360-visual-qa/scripts/plant_defects.py` (Blender): inventory, one defect per copy, saved as a copy.
- **FR-002** `planted_defects.py`: plan (seeded, every applicable kind), renders through
  `judge_evidence.render_with_blender`, sheets, metadata stripped, shuffled, judged via `visual_judge.complete` or a
  review session's verdicts file; `qa/planted_audit.json`.
- **FR-003** `blind_naming.py`: opaque close-up, fixed prompt, match rule, `qa/blind_naming.json`.
- **FR-004** `parts_gate.py` checks both records; `--review-audit off|auto|require`; the gate runs the reviewer
  only with a judge URL and `visual_judge_mode` not off.
- **FR-005** Universal: no place, building or object names; drone data only; no SAM; no photo textures.

## Success Criteria

- `tests/test_review_audit.py` known-good cases pass and every known-bad case fails, in CI.
- `test_parts_gate`, `test_held_out_frames`, `test_detail_levels` and `test_stage_sessions` stay green.
