# Feature Specification: held-out frames and the proof-frame spread

**Feature Branch**: `019-held-out-frames`

**Created**: 2026-12-22

**Status**: Done (branch pushed; testing and merge on Ubuntu)

**Input**: Later step 1 of spec 018. A deterministic split of the frames that see a part into proof frames (fit) and
held-out frames (score only). The gate enforces:
- the "two proof frames >= 30 deg apart" rule (`360-staged-modelling/SKILL.md`);
- the held-out score (`360-outline-fit/SKILL.md` section 4b);
- "passing only the frames you looked at is a FAIL" (`360-visual-qa/SKILL.md` check 2).

`edge_gate_mode` stays `warn`. No planted defects, blind naming or thin/curved tools.

Research note: [docs/research/held-out-frames.md](../../docs/research/held-out-frames.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A deterministic split (Priority: P1)

**Independent Test**: `split_frames.split` on synthetic cameras.

1. **Given** frames that see the part from many sides, **Then** 3-5 proof frames with two >= 30 deg apart (3D
   viewing-ray angle at the part centre) and the rest held out, disjoint, and the same JSON every run.
2. **Given** views of one camera position (same centre within 1 mm), **Then** they all go into one set.
3. **Given** a part seen only from a narrow arc, **Then** status `narrow`. **Given** two or fewer positions,
   **Then** status `few` and no held-out frames.

### User Story 2 - Proof frames are spread (Priority: P1)

**Independent Test**: `parts_gate.check` with `raw/frames.json`.

1. **Given** a PARTS.md row whose proof frames are all within < 30 deg of each other, **Then** the gate fails.
2. **Given** a proof frame missing from frames.json, **Then** the gate fails.

### User Story 3 - Sizes are proved on frames the fit did not use (Priority: P1)

**Independent Test**: `parts_gate.part_fits` and `stage_sessions.fit_check`.

1. **Given** proof and held-out frames that overlap by name or by camera centre, **Then** the row fails.
2. **Given** held-out frames and no `metrics_heldout.json`, **Then** the row fails.
3. **Given** a held-out frame > 4 px, < 10 samples or not scored, **Then** the row fails.
4. **Given** a held-out result older than `params.json` or the newest `.blend`, **Then** the row fails.
5. **Given** a split that says no held-out frames while `frames_used.json` lists other frames, **Then** the row fails.

## Requirements *(mandatory)*

- **FR-001** `360-outline-fit/scripts/split_frames.py`: stdlib, deterministic; candidates from `frames_used.json`,
  a visibility list with a centre, or a 3D box; writes `split.json`.
- **FR-002** `parts_gate.py` checks the proof-frame spread for every row when `raw/frames.json` exists.
- **FR-003** `parts_gate.part_fit` checks held-out frames for every `fit` row: disjoint, present, each <= 4 px with
  >= 10 samples, fresh. The stage `fit` check uses the same function.
- **FR-004** Section 4b's held-out command uses `--tag heldout`, so the proof `metrics.json` is kept.
- **FR-005** No new tuned thresholds: 30 deg (the method), 4 px and 10 samples (pf_fit), 1 mm (view_budget).
- **FR-006** Universal: no place, building or object names; drone data only.

## Success Criteria

- `tests/test_held_out_frames.py` known-good cases pass and every known-bad case fails, in CI.
- `test_parts_gate`, `test_stage_sessions` and `test_detail_levels` stay green.
