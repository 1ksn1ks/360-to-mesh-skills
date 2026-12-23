# Feature Specification: honest checks

**Feature Branch**: `021b-honest-checks`

**Created**: 2026-12-23

**Status**: In progress

**Input**: Red-team findings B1, B2, B3 and the newest-.blend tie. Before spec 022 (parts list and object region).
`edge_gate_mode` stays `warn`.

Research note: [docs/research/honest-checks.md](../../docs/research/honest-checks.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A check without its input never passes (Priority: P1)

1. **Given** a `.ply` cloud, **Then** photo coverage runs.
2. **Given** photos and no readable cloud, **Then** the gate reports "not run" and fails.
3. **Given** a .blend part away from its fitted edges, **Then** the gate names the part and the distance.

### User Story 2 - An edge score beats its own displaced copies (Priority: P1)

1. **Given** a correct model on textured photos, **Then** p <= 0.05 for its parts.
2. **Given** cameras moved 1 m, **Then** a part does not pass on texture.
3. **Given** a score file without the test, **Then** it is "not run", not PASS.

### User Story 3 - The line check sees missing parts and says when it is blind (Priority: P1)

1. **Given** a missing volume or cameras moved 1 m, at 8 and 24 views, **Then** unexplained lines are reported.
2. **Given** a correct model or a separate neighbour, **Then** none are.
3. **Given** no verified photo line, **Then** the result is "not tested".

### User Story 4 - The highest version wins a time tie (Priority: P2)

1. **Given** model files with equal times, **Then** every tool picks the highest `_v<N>`.

## Requirements *(mandatory)*

- **FR-001**: No check may turn a missing input into PASS.
- **FR-002**: Limits come from the research note; none is tuned to pass a scene.
- **FR-003**: Existing CLI flags and `metrics.json` keys stay; keys are only added.
- **FR-004**: Works for any object; no names, places or per-object exceptions.
