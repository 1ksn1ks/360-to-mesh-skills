# Feature Specification: stage sessions carry the universal method and the review checks

**Feature Branch**: `017-stage-sessions-universal-method`

**Created**: 2026-12-22

**Status**: In progress

**Input**: Every stage session that the local worker receives must include the universal method and the review
checks for that stage. Spec 016 added them as SKILL.md sections, but `stage_sessions.py` does not pass them on yet
(settings-log row 127, open item 1). Do these four things:
- general stage goals;
- the new sections in every stage prompt that needs them;
- a known-good test;
- a known-bad test.

`edge_gate_mode` stays `warn`. This step adds none of the gate checks in `artifact_gate.py`, the held-out frame
split, planted defects or blind naming.

Research note: [docs/research/stage-sessions-universal-method.md](../../docs/research/stage-sessions-universal-method.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The inventory stage writes PARTS.md (Priority: P1)

**Independent Test**: `stage_prompt` for the `card` stage holds the "Universal method (every kind of object)"
section, and its goal names PARTS.md.

1. **Given** any object, **Then** stage 0 writes `wiki/<id>/PARTS.md` under the universal method before any geometry.
2. **Given** an object with roofed volumes, **Then** the structure card holds them. **Given** an object without
   any, **Then** the card has no parts and is not the inventory.

### User Story 2 - Build stages get the method, the per-part fit and the review checks (Priority: P1)

**Independent Test**: the prompts of `shell, infill, roof, ends, attachments` each hold these sections:
- Universal method;
- 4b. Per-part fit;
- Part table;
- Close-up rule;
- Checks that stop the builder.

1. **Given** a build stage, **Then** its goal uses the general name and builds only the PARTS.md rows of its kind:
   - main volumes;
   - openings and recesses;
   - covers and caps;
   - secondary volumes;
   - attachments and thin parts.

### User Story 3 - The walk-around reviewer gets the review checks (Priority: P1)

**Independent Test**: the `final` prompt holds these sections:
- Universal method;
- Part table;
- Close-up rule;
- Checks that stop the builder;
- Mandatory views.

### User Story 4 - A missing section is a test failure (Priority: P1)

**Independent Test**: `missing_sections` names each required section that a stage leaves out, including every
stage as it was on c9cb388.

### Edge Cases

- An older config with its own `sessions.stages` and no new sections: the prompt still gets every required section,
  once each.
- A stage with no `role` field: the role is read from its checks (`card` -> inventory, `gate` -> review, else build).
- A renamed heading in a SKILL.md: the section is reported missing, not passed as "(no section)" text.
- Stage names do not change (resume state, `STAGE_MAX_TENTHS` and the tests key on them).

## Requirements *(mandatory)*

- **FR-001** `DEFAULT_STAGES` goals use the general wording. Each build goal names PARTS.md and its kind.
- **FR-002** `REQUIRED_SECTIONS` per role. Default stages list them, and `stage_prompt` adds any that a stage leaves out.
- **FR-003** `missing_sections(stage, prompt=None)` reports required sections that are not listed, not resolved or
  not in the prompt.
- **FR-004** No change to the checks per stage, `CHECKS`, the runner loop or `edge_gate_mode` (`warn`).
- **FR-005** Known-good and known-bad tests are in `tests/test_stage_sessions.py`. The existing tests pass.
- **FR-006** Settings-log row 128. Known-bad index row in `tests/known_bad/README.md`.

## Success Criteria *(mandatory)*

- **SC-001** Every GitHub CI job is green on the branch head, and `main` is fast-forwarded to it.
- **SC-002** Locally, every stage prompt holds the sections its role requires, and every c9cb388 stage is reported
  missing them.
