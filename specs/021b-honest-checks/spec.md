# Feature Specification: honest checks

**Feature Branch**: `021b-honest-checks`

**Created**: 2026-12-23

**Status**: Implemented, waiting for the Ubuntu run

**Input**: Red-team findings B1, B2, B3 and the newest-.blend tie. Before spec 022 (parts list and object region). A second cut
before the merge removed the line check of B3 and the contact rules
([docs/research/repo-cleanup.md](../../docs/research/repo-cleanup.md), section 5).

Research note: [docs/research/honest-checks.md](../../docs/research/honest-checks.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A check that did not run never passes (Priority: P1)

1. **Given** a `.ply` cloud, **Then** photo coverage runs.
2. **Given** solved photos and no readable cloud, **Then** the gate reports an `infra_error`: no PASS, and no repair session.
3. **Given** another input that is missing, **Then** a warning names the check that did not run.
4. **Given** a check that crashes in Blender, **Then** the gate reports an `infra_error`, not PASS.
5. **Given** a .blend part that is moved, too long, too short or missing, **Then** the gate names the part and the edges.
6. **Given** a fitted edge that the photos do not place, **Then** it is not compared, and a warning names a part without any.
7. **Given** several fits of one part, **Then** the newest score decides. **Given** none, **Then** a line says "not run".

### User Story 2 - An edge score beats its own displaced copies (Priority: P1)

1. **Given** a correct model on textured photos, **Then** p <= 0.05 for the whole model.
2. **Given** cameras moved 1 m, **Then** the fit fails, although every frame is within 4 px.
3. **Given** a part that its copies match, **Then** a warning names it.
4. **Given** parts without a whole-model score, **Then** they must show the position together.
5. **Given** a score file without the test, **Then** it is "not run", not PASS.

### User Story 3 - No check refuses correct work (Priority: P1)

1. **Given** a wall that leans, carries a beam or stands on a plinth, under a roof that sits on it, **Then** nothing fails.
2. **Given** a part 0.20 m clear of what should hold it, on a building or any other object, **Then** it is a floating part.
3. **Given** a skill text, a config or a CI step, **Then** it names no removed script.

### User Story 4 - The highest version wins a time tie (Priority: P2)

1. **Given** model files with equal times, **Then** every tool picks the highest `_v<N>`.

## Requirements *(mandatory)*

- **FR-001**: No check may turn a missing input or a crash into PASS.
- **FR-002**: Limits come from the research note; none is tuned to pass a scene.
- **FR-003**: `metrics.json` keys stay; keys are only added. The flags of removed scripts are gone. A config that still has their
  keys works.
- **FR-004**: Works for any object; no names, places or per-object exceptions.
