# Feature Specification: universal modelling method and review checks

**Feature Branch**: `016-universal-modelling-method`

**Created**: 2026-12-22

**Status**: In progress

**Input**: Write down the image-based modelling method that produced the earlier detailed models, as text in the
skills, so local workers can follow it on every kind of object:
- the general reading of the six stages;
- a `PARTS.md` inventory;
- one part per session;
- shape kinds;
- per-part fits with `pf_fit.py`;
- a short HANDOFF;
- review checks that stop the builder approving its own work.

Text only. No `.py` change, and `edge_gate_mode` stays `warn`. The branch `016-udecomp-open-items` is cancelled and
is not used.

Research note: [docs/research/universal-modelling-method.md](../../docs/research/universal-modelling-method.md).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Any object, one method (Priority: P1)

**Independent Test**: read `.claude/skills/360-staged-modelling/SKILL.md`. Section "Universal method (every kind of
object)" sits right after the title block.

1. **Given** a worker with any object (a building, a dome, a gate, a bridge, a statue, a vehicle, furniture, a room,
   a plant), **Then** the skill tells it:
   - how to read the six stages for that object;
   - to write `PARTS.md` first, with at least 2 proof frames per row;
   - to pick one family per part by a written test;
   - to take every size from `fit`, `cloud` or `ratio`.
2. **Given** a part no frame shows, **Then** the text says it is not built.

### User Story 2 - Sizes from the fitter, per part (Priority: P1)

**Independent Test**: read `.claude/skills/360-outline-fit/SKILL.md`. Section "4b. Per-part fit (every part whose
size source is `fit`)" follows "4. Parametric outline fit".

1. **Given** a part whose size source is `fit`, **Then** the text gives:
   - the model file;
   - the `pf_fit.py` command with existing options only;
   - the per-part pass in proof and held-out frames;
   - what a `BOUND` hit means.

### User Story 3 - A review that does not approve its own mistakes (Priority: P1)

**Independent Test**: read `.claude/skills/360-visual-qa/SKILL.md`. Sections "Part table (every part, before any
verdict)", "Close-up rule for every part" and "Checks that stop the builder approving its own work" follow "The
two-question rule".

1. **Given** a finished part, **Then** the reviewer fills a table whose rows cite frames.
2. **Given** that table, **Then** the nine checks apply: numbers first, held-out frames, blind naming, planted defects,
   negative words, the registry, fresh re-review, never editing the judge, and the edge gate in its configured mode.

### Edge Cases

- A stage prompt that names a skill heading must still find it. No existing heading is renamed or moved.
- A bare-skill summary that a stage uses must not change.
- The edge gate keeps its configured mode (`warn`). Block mode waits for calibration.

## Requirements *(mandatory)*

- **FR-001** Add the three texts exactly as given in the owner's request, with one change: the edge-gate line reads
  "Run the edge gate in its configured mode".
- **FR-002** Change no `.py` file and no setting. `factory.config.json` keeps `"edge_gate_mode": "warn"`.
- **FR-003** Every `skill#Heading` in `stage_sessions.DEFAULT_STAGES` still resolves.
- **FR-004** Settings log row 127 records the change, and records the edge-gate calibration and the later code steps
  as open items.

## Success Criteria *(mandatory)*

- **SC-001** Every GitHub CI job is green on the branch head, and `main` is fast-forwarded to it.
- **SC-002** A local check shows every stage skill reference resolves, and the bare summaries are unchanged.
