# Feature Specification: Time sync between the extracted frames and the drone's GPS track

**Feature Branch**: `georef-sync`

**Created**: 2026-12-16

**Status**: Draft

**Input**: User description: "The first real run of georef_sparse.py on a panorama rig model failed. The vertical error was small, the horizontal error was large, and only a third of the panoramas fit. Find the root cause (time offset or rate between the video and the SRT, SRT parsing, the accuracy bound, rig handling), then fix what the evidence supports."

Research note: [docs/research/georef-sync.md](../../docs/research/georef-sync.md). Builds on [002-georef-pano](../002-georef-pano/spec.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Frames spread over the video are georeferenced (Priority: P1)

An operator cut n panoramas spread evenly from the first to the last video frame, then ran the default command, which reads the rate as count (one frame every D/n). The tool finds the time alignment from the data and passes.

**Why this priority**: this is the first real failure.

**Independent Test**: a synthetic fast, level flight with linspace frames, read in count mode, is recovered within 1 % scale.

**Acceptance Scenarios**:

1. **Given** linspace frames read as count, **When** the command runs (sync on by default), **Then** it exits 0. The report gives the rate factor ≈ 1 + 1/(n−1), names span as the nearest model, and the scale is within 1 % of the truth.
2. **Given** a constant offset of 0.6 s, **Then** the offset comes back within 0.1 s and the run passes.

### User Story 2 - Loud failure stays loud (Priority: P1)

**Acceptance Scenarios**:

1. The same linspace input with `--sync off` exits 1, with a horizontal error much larger than the vertical one: the recorded real failure.
2. An offset beyond the window (5 s) fails "time sync minimum inside the search window".
3. Shuffled GPS, a rate 25 % off, and a straight line still exit 1.
4. A track that cannot pin the time (a straight line at constant speed) fails "time sync determined".

### User Story 3 - The owner can tell the causes apart (Priority: P1)

A read-only diagnostic, given in chat and never committed, prints:
- the video and telemetry timing;
- the panorama name-to-time mapping under both models;
- the residual for each time offset, and the best offset and rate.

## Requirements *(mandatory)*

- **FR-001**: `--sync auto|off` (default auto). Estimate the offset τ (window ±2 frame intervals) and the rate factor ρ (window 1 ± 2/(m−1)) jointly with a similarity between the model centres and the track.
- **FR-002**: Robust score: the median residual after one LTS concentration step. The rotation comes from SciPy's Kabsch.
- **FR-003**: New checks:
  - the minimum is not on the window edge;
  - equally good alignments move the georeference by ≤ 1.58 m and change the scale by ≤ 1 %;
  - the search ran (enough frames).
- **FR-004**: A synced time outside the track drops that frame and counts it. Nothing is clamped.
- **FR-005**: `model_aligner` stays the final fit, and every existing check is unchanged.
- **FR-006**: The report's `time.sync` holds the offset, rate, nearest model, scores, windows and uncertainty.

## Success Criteria *(mandatory)*

- **SC-001**: The synthetic known-good cases pass and the known-bad cases exit 1 on COLMAP 4.2.1 in CI. Pure cases run in the main job.
- **SC-002**: The owner's rerun of the real model exits 0, or fails with a named check that points to a different root cause (the note is then rewritten).
