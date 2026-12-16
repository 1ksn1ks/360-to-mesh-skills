# Feature Specification: Georeference a 360 panorama rig model from drone GPS

**Feature Branch**: `georef-pano`

**Created**: 2026-12-16

**Status**: Draft

**Input**: User description: "Make the panorama rig model (one equirectangular 360 video, frames at about 1 fps, COLMAP panorama_sfm with 12 virtual views per panorama) the default georeference path, and keep single cut frames as a second mode."

Research note: [docs/research/georef-pano.md](../../docs/research/georef-pano.md). Builds on [001-georef-sparse](../001-georef-sparse/spec.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Georeference the panorama rig model (Priority: P1)

An operator has `sparse/0` from `panorama_sfm`, the 360 video and the drone's telemetry. They run one command, and the model comes out in metres in a recorded local ENU frame, together with its equirectangular export and a point-cloud PLY.

**Why this priority**: this is the workflow users run.

**Independent Test**: a synthetic rig model (12 zero-baseline views per frame) under a known similarity is recovered within 1 % scale.

**Acceptance Scenarios**:

1. **Given** a rig model, the video duration and the telemetry, **When** the command runs with the rate from the frame count, **Then** it exits 0, the scale is within 1 % of the truth, and the reference file has one line per panorama.
2. **Given** a parent `sparse/` with a stray 2-panorama model, **Then** the largest model is used and the stray is reported.
3. **Given** several telemetry files, **Then** the one whose span matches the video is used and named.

### User Story 2 - Cut frames still work (Priority: P2)

The single-image path of 001 keeps working, chosen automatically when the model has no multi-view frames.

**Independent Test**: the 001 known-good and known-bad cases still pass and fail.

### User Story 3 - Loud failure (Priority: P1)

**Acceptance Scenarios**:

1. Shuffled GPS, 2 panoramas, a straight track, and a wrong rate: exit 1.
2. A video whose length does not match the telemetry: refused.
3. The rate from the count with fewer than 100 frames: refused.
4. A chosen model smaller than a sibling: exit 1.

### Edge Cases

- Unregistered panoramas still count toward the extraction count (read from the frame folder or `database.db`).
- An export with no SRT of its own: the original clip's SRT is used only if the lengths match.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Detect the mode from the model's `rigs.txt`/`frames.txt` (`--mode auto|rig|single`).
- **FR-002**: In rig mode, write one reference per frame, on the reference-sensor image.
- **FR-003**: Derive the rate from the frame count and the video duration (`ffprobe`) when it is not given, with the bound from the research note.
- **FR-004**: Check that the video and the telemetry belong together. Choose among several telemetry files.
- **FR-005**: Pick the largest of several models and report the others.
- **FR-006**: Apply the same similarity to `sparse_equirectangular/<n>` and write `sparse_points.ply`.
- **FR-007**: Report the scale, the inliers (in panoramas), and the median and max error in metres. Exit 1 on any failed bound.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Rig known-good: scale error ≤ 1 % and exit 0, on COLMAP 4.2.1 in CI.
- **SC-002**: Every known-bad case exits 1.
- **SC-003**: The single-frame cases are unchanged on COLMAP 3.9.1 and 4.2.1.

## Assumptions

- Frames were cut at a constant rate from the start of the video (`ffmpeg -vf fps=R`).
- Panorama file names carry the frame number.
- The telemetry SRT is the drone's sidecar of the same clip.
