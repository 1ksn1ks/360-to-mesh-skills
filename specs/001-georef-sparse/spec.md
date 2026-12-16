# Feature Specification: Georeference the sparse model from drone GPS

**Feature Branch**: `georef-sparse`

**Created**: 2026-12-16

**Status**: Draft

**Input**: User description: "Georeference a sparse COLMAP/GLOMAP model (single PINHOLE camera, cut frames from 360 video, no EXIF GPS) to metric scale and real position using the drone's own GPS telemetry."

Research note: [docs/research/georef-sparse.md](../../docs/research/georef-sparse.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Metric, georeferenced sparse model (Priority: P1)

An operator has a sparse model aligned from cut 360 frames, the frame folder, and the drone's telemetry file. They run one command and get a model in metres, in a local east-north-up frame whose origin is recorded in latitude, longitude and height.

**Why this priority**: every later step (outline fit, grid, terrain) assumes metres from the drone's GPS. Without this step the scale comes from somewhere else.

**Independent Test**: synthetic track plus a model under a known similarity; the scale, rotation and translation are recovered.

**Acceptance Scenarios**:

1. **Given** a telemetry track and a model whose camera centres are the track under a known similarity, **When** the command runs, **Then** the reported scale is within 1 % of the truth and the command exits 0.
2. **Given** the same input, **When** the command runs, **Then** it writes the reference file, the ENU origin, the aligned model and a JSON report.

### User Story 2 - Loud failure on a bad georeference (Priority: P1)

The command must never hand on a model whose GPS fit is wrong.

**Independent Test**: each known-bad input exits 1 with the failed check named.

**Acceptance Scenarios**:

1. **Given** GPS given to the wrong frames (shuffled), **Then** exit 1.
2. **Given** a wrong frame rate, **Then** exit 1.
3. **Given** fewer than 3 reference images, **Then** exit 1.
4. **Given** a straight-line track, **Then** exit 1.

### Edge Cases

- A frame time outside the telemetry track is refused, not clamped.
- Telemetry cues without a position are skipped. Fewer than 2 fixes is refused.
- Rig cuts (several views per position) share one time and one position.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Read the drone's DJI SRT telemetry (time, latitude, longitude, altitude) with an existing parser.
- **FR-002**: Map each frame name to a video time from a time map CSV, or from a declared extraction rate and the index in the name.
- **FR-003**: Convert the fixes to a local ENU frame (WGS84) with an existing library and record the origin.
- **FR-004**: Write a `name E N U` reference file and call `colmap model_aligner` with robust alignment.
- **FR-005**: Report the scale, the inlier count and ratio, and the median and max position error in metres (3D, horizontal, vertical).
- **FR-006**: Exit 1 when any bound in the research note fails. Every bound is cited there.
- **FR-007**: No city/GIS/OSM data, no dense step, no generated views.

### Key Entities

- **Telemetry fix**: video time (s), latitude, longitude, altitude.
- **Reference file**: image name and ENU position (m).
- **Georef report**: scale, counts, errors, checks, inputs used.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: On the synthetic known-good case, the scale error is ≤ 1 % and the command exits 0.
- **SC-002**: All four known-bad cases exit 1.
- **SC-003**: GitHub CI runs both, with COLMAP installed from the Ubuntu archive.

## Assumptions

- The model's image names are the cut frame file names.
- The telemetry cue times are on the video timeline (true for DJI SRT sidecars).
- COLMAP is on PATH where the command runs. CI uses the Ubuntu archive build.
