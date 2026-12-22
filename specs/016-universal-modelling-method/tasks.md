# Tasks: universal modelling method and review checks

## Phase 1: Research

- [x] T001 Research note `docs/research/universal-modelling-method.md`: root cause, prior art with licences, method, tests

## Phase 2: Skill text (US1–US3)

- [x] T002 [US1] `360-staged-modelling/SKILL.md`: "Universal method (every kind of object)" after the title block
- [x] T003 [US2] `360-outline-fit/SKILL.md`: "4b. Per-part fit (every part whose size source is `fit`)" after §4
- [x] T004 [US3] `360-visual-qa/SKILL.md`: "Part table …", "Close-up rule …", "Checks that stop the builder approving its own work"

## Phase 3: Checks and release

- [x] T005 Local check: every `stage_sessions.DEFAULT_STAGES` skill reference resolves; bare summaries unchanged; `edge_gate_mode` still `warn`
- [x] T006 Settings log row 127
- [x] T007 Push, every CI job green, fast-forward `main` (CI run 51117508912 9/9 green, main fast-forwarded to bfb2551)
