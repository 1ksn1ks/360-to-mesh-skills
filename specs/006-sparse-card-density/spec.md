# Feature Specification: Sparse-cloud structure card

**Feature Branch**: `sparse-card-density`

**Created**: 2026-12-20

**Status**: Draft

**Input**: User description: "A structure card on a sparse cloud at about 0.35 points per square metre must name a planar roof, must refuse a cloud that has no plane, and must accept a box whose first coordinate is negative. Dense clouds keep the cards they already produce."

Research note: [docs/research/sparse-card-density.md](../../docs/research/sparse-card-density.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A sparse planar roof gets a card (Priority: P1)

An operator runs the structure card on a roof sampled at about 0.35 points per square metre. A level roof comes back as one flat part. A two-slope roof whose faces are wide enough to sample comes back as one gable, with two planes and a pitch within 2 degrees of the slope that was sampled.

**Why this priority**: the measured run returned no planes on every elevated cluster. The cloud had hundreds to thousands of roof points in each box. The card stopped because its vote assumed a dense cell.

**Independent Test**: two synthetic lattices at 0.35 points per square metre, one level and one gable, each large enough that the roof covers more than 6 square metres. Each card has the matching part, and the parts explain at least 60% of the roof points.

**Acceptance Scenarios**:

1. **Given** a level roof on a square lattice at 0.35 points per square metre, with the same 0.02 m noise the dense fixture uses, **When** the card is built, **Then** the only part is a flat roof and the explained share is at least 60%.
2. **Given** a gable on the same lattice, length 20 m and width 16 m, pitch 35 degrees, **When** the card is built, **Then** the only part is a gable, the graph has at least two planes, and the pitch is within 2 degrees of 35.

### User Story 2 - A cloud with no plane is not a roof (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a surface that sags by 1.5 m over a few metres, sampled at the same plan density, **When** the card is built, **Then** it has no part, no plane, and an explained share of 0.
2. **Given** a real cluster whose points are not within 0.12 m of a plane, **When** the card is built on the owner's machine, **Then** that cluster still has no part. A count of zero planes on that cluster is a correct refusal.

### User Story 3 - A box may start with a minus (Priority: P1)

**Acceptance Scenarios**:

1. **Given** `--box` followed by a coordinate list whose first number is negative, **When** the card runs, **Then** the process does not exit 2.
2. **Given** the same list written as `--box=<list>`, **When** the card runs, **Then** the process does not exit 2 either.
3. **Given** a positive coordinate list, **When** it is parsed, **Then** it stays a separate value, as it does today.

### User Story 4 - Dense roofs stay as they are (Priority: P1)

**Acceptance Scenarios**:

1. **Given** the existing dense houses (gable, hip, flat, gable plus outshot, stepped flats, an L-plan, a chimney, opposed sheds), **When** the card is built, **Then** the kits and the review flags are unchanged.

## Requirements *(mandatory)*

- **FR-001**: A roof whose typical 0.5 m cell holds fewer than 6 points still yields a part when those points lie on a plane within the existing 0.12 m band, and the roof is large enough to be a part (over 6 square metres).
- **FR-002**: The explained share uses the existing 60% rule. A card under that share stays needs-review.
- **FR-003**: A cloud with no plane within that band yields no part and an explained share of 0.
- **FR-004**: A dense roof, one whose typical cell holds at least 6 points, keeps the card the current tests already require.
- **FR-005**: A coordinate list that starts with `-` is accepted as the box. The same list in `--box=<list>` form is accepted. A positive list is unchanged.
- **FR-006**: The real sparse cloud is not stored in the repo. The owner's rerun records plane counts. A cluster that is not a plane stays without a kit.

## Success Criteria *(mandatory)*

- **SC-001**: The dense structure-card checks and the two sparse lattices pass in CI. The sagging surface does not receive a part.
- **SC-002**: A box whose first number is negative does not end as a usage error (exit 2).
- **SC-003**: Existing CI jobs stay green.
- **SC-004**: On the owner's rerun, every box finishes with a code other than 2. Plane counts are recorded. A box with no plane within 0.12 m stays at 0 planes.

## Key Entities

- **Structure card**: the per-object description (parts, planes, explained share, needs-review). One rule for every object.
- **Box**: the plan rectangle the card reads, as `x0,y0,x1,y1` in metres. Any corner may be negative.

## Assumptions

- "About 0.35 points per square metre" is the measured density of the failing cloud (0.353). The synthetic lattices use 0.35.
- The 0.12 m band, the 0.05 m flatness gate, the 6-point sample and the 40-point dense floor stay as they are. None is widened to make a cluster pass.
- Faces too narrow to hold a 6-point neighbourhood, and any cue that would have to come from the photos, stay needs-review. This change does not read cameras.
- A volume or a wave is the generated stand-in for "not a plane". The eight real clusters stay out of the repo because the failure note names a machine path.
