# Feature Specification: Shell fit diagnostics and infill support waivers

**Feature Branch**: `fix/shell-fit-and-infill-support`

**Created**: 2026-12-20

**Status**: Draft

**Input**: In a 4-building stress test on `main` at `8bcc935`, 2 buildings stopped after 3/3 attempts:
- `stage shell`: `fit` failed on 7/7 frames while `mesh` and `card:shell` passed. Attempt 1 hit the 2400 s cap, and attempt 2 wrote no metrics.
- `stage infill`: `mesh` failed 3/3. The line started with `EXEMPT support ... (skipped)` on the walls (pocket heads), then on a door frame and door panel (one photo).

Research note: [docs/research/shell-fit-and-infill-support.md](../../docs/research/shell-fit-and-infill-support.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A failed fit says by how much and which way (Priority: P1)

A repair session reads the stage failure line and knows:
- which limit failed (edge or IoU)
- the per-frame numbers
- whether the model is too tall, short, wide or narrow, or shifted
- whether the silhouette mask is the suspect
- which parts are off

**Independent Test**: synthetic metrics records and synthetic masks, no Blender, no images.

**Acceptance Scenarios**:

1. **Given** a model silhouette 40 px taller than the photo silhouette in every frame, **When** the stage scores the fit, **Then** the line says "too tall" with the count and the median offset.
2. **Given** an empty photo-side silhouette in every frame, **When** the stage scores the fit, **Then** the line names the mask, not the model.
3. **Given** edges within 4 px and IoU below 0.9 in most frames, **When** the stage scores the fit, **Then** the line says to check the silhouette before changing the model.
4. **Given** an older metrics file without diagnostics, **When** the stage scores the fit, **Then** the line still lists the frames with edge and IoU.
5. **Given** every frame passes, **When** the stage scores the fit, **Then** the line is the existing PASS line.

### User Story 2 - A re-score is a verdict the factory reads (Priority: P1)

**Acceptance Scenarios**:

1. **Given** `pf_fit.py --eval-only` without `--tag`, **When** it runs, **Then** it writes `metrics.json` (stamped) as well as `metrics_eval.json`.
2. **Given** `work/planefit/B01/metrics.json` and the building folder `wiki/b01`, **When** the factory looks for metrics, **Then** it finds the file.
3. **Given** no fresh verdict in this attempt, **When** the stage scores the fit, **Then** the line names the places it looked.

### User Story 3 - A waiver never hides the failure, and never reaches beyond contact (Priority: P1)

**Acceptance Scenarios**:

1. **Given** mesh_check output with a waiver and a FAIL, **When** the gate builds its mesh line, **Then** the FAIL text comes first, and the waiver stays in the warnings.
2. **Given** a support waiver on the walls, **When** support runs with photos, **Then** the walls stay in the cover silhouette.
3. **Given** a support waiver on a door frame or panel, **When** support runs, **Then** it fails as an invalid waiver, and the two-photo rule still applies.
4. **Given** `exempt.py --rule support`, **When** it parses, **Then** the rule is accepted.

### User Story 4 - Opening pockets are not roof gaps; floating parts still fail (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a wall with a recessed pocket or a through opening under a seated roof, **When** roof contact runs, **Then** there is no gap.
2. **Given** a wall top 0.30 m below the roof underside, **When** roof contact runs, **Then** the gap fails.
3. **Given** a window frame seated sideways into a pocket reveal, **When** the floating check runs, **Then** the frame is supported through the wall.
4. **Given** a frame 0.30 m out from the wall, or a panel 0.20 m behind the pocket back, **When** the floating check runs, **Then** it floats.

## Requirements *(mandatory)*

- **FR-001**: pf_fit records per-frame `sil`, `limits` and `why`; `fit.log` ends with the diagnostic summary.
- **FR-002**: the stage fit line holds counts by limit, a cause class, a systematic direction (strict majority of failing frames, offsets beyond the 4 px edge limit), the parts that are off, and the worst frames with their numbers. It ends with the fixed note that fit scores `model.py` + `params.json`.
- **FR-003**: `--eval-only` without a tag writes `metrics.json`. `--init` does not.
- **FR-004**: the work-dir lookup ignores letter case. The no-verdict line names the places searched.
- **FR-005**: the gate's mesh line lists FAIL lines before waivers. The waivers keep the `EXEMPT ` prefix.
- **FR-006**: a support waiver skips only the contact test. It is invalid on a part with no contact test.
- **FR-007**: the roof contact top is the highest own-surface hit at each vertex xy (`top_samples`).
- **FR-008**: `floating_parts` takes its contact test as a parameter. The default is unchanged.
- **FR-009**: no threshold is added or changed. Settings log row 119. Known-bad index rows.

## Success Criteria

- **SC-001**: every known-good case passes, and every known-bad case fails, in GitHub CI (checks job, Blender job).
- **SC-002**: the existing suites pass unchanged, including the gate on the committed example.
