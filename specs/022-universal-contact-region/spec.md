# Feature Specification: universal contact check, universal object region, no cage

**Feature Branch**: `022-universal-contact-region`

**Created**: 2026-12-23

**Status**: Implemented; the full suite on Ubuntu is open

**Input**: The builder models freely in `bpy`. Checks must work for any object: a building, a gate, a statue, a vehicle, a
bench, a room, a tree. Shrink first: no new script file, and scripts, tests and docs each end below `fa4d876`.

Research note: [docs/research/022-universal-contact-region.md](../../docs/research/022-universal-contact-region.md).

## Deletion list (written before the code)

Baseline `fa4d876`: 71 scripts with 23,603 lines, 35 test files with 11,031 lines, 157 documents with 17,210 lines.

| Removed | Lines | Why |
|---|---|---|
| `structure_card.py`, `card_outline.py`, `card_model.py` | 1,896 | Know only vertical walls and roof planes. `region.json` and PARTS.md take over |
| `card_check.py`, `kit_checkers.py` | 332 | Compare the .blend with that card |
| `roof_logic.py` | 631 | Roof rules by part name |
| `exempt.py` and every waiver (`logic_exempt`, `EXEMPT` lines) | 127 | Waived roof rules. A limit that needs a waiver is wrong |
| `roof_kit.py`, `kit_shapes.py` | 756 | See below |
| In kept scripts: name-based contact, gutter and seating helpers, card inputs, the approval stop for the card | about 700 | No caller left |
| `test_structure_card.py`, `test_roof_kit_primitives.py`, card and roof cases in nine other test files | about 1,700 | Their subject is gone |
| Research notes and specs of the card and the roof kit | about 2,300 | Their subject is gone. In git at `fa4d876` |

**Why the roof kits go too.** They are not pure geometry: they import the seating helpers of `support.py`, and `from_card` needs the
card. They would keep about 230 lines alive that spec 023 must remove, and they help one kind of object only. The builder
writes the same roof in plain `bpy`, and the fit measures it against the photos.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Every part is held by something real (Priority: P1)

1. **Given** a gate, a vehicle, a statue on a plinth, a bench or a house whose parts meet, **Then** nothing fails.
2. **Given** a gap of 3, 5 or 9 cm to the part that `held by` names, **Then** the check fails and names both parts.
3. **Given** a part on one corner, or a part sunk into its holder, **Then** the check fails with the place or the depth.
4. **Given** a post set into the ground and `in ground` in its row, **Then** it passes at any depth. Without `in` it fails, and a part of
   which nothing shows fails always.
5. **Given** a whole object above or under the terrain, or doors and wheels in it, **Then** the check fails.
6. **Given** no ground file, **Then** a line says that the height above the ground was not checked.
7. **Given** `held by` that is empty, unknown or a circle, **Then** the parts gate fails before any session builds on it.

### User Story 2 - The photos say which points are the object (Priority: P1)

1. **Given** boxes around the object in four solved photos, **Then** its points are known before a model exists.
2. **Given** a neighbour in the same boxes, **Then** `not` boxes take it out.
3. **Given** a box on the wrong object, fewer than four photos or photos from one side, **Then** the region is refused, and the
   message names the photo.
4. **Given** one side of the object missing in the model, **Then** coverage fails and names the place, a photo and a box.
5. **Given** a capture whose first photos do not show the object, **Then** the result is the same.

### User Story 3 - Any object goes through the stages (Priority: P1)

1. **Given** an object without a roof, **Then** no stage asks for a structure card or for a person's approval of one.
2. **Given** a skill text, a prompt, a config or a CI step, **Then** it names no removed script.
3. **Given** an old config that still has the removed keys, **Then** it works.

## Requirements *(mandatory)*

- **FR-001**: No new script file. Scripts, test files, test lines and document lines each end below the baseline.
- **FR-002**: The checks read geometry, PARTS.md and region.json. No rule depends on the word in a part's name.
- **FR-003**: Every limit has its source in the research note. None is tuned to pass a scene.
- **FR-004**: A missing input is "not run", never PASS.
- **FR-005**: Every new check has known-good and known-bad cases on an object that is no building and on a building.

## Success Criteria

- **SC-001**: At most 62 scripts, fewer than 35 test files.
- **SC-002**: All known-good and known-bad cases of the research note, section 4, are tests.
- **SC-003**: The full suite passes once on Ubuntu before `main` moves.
