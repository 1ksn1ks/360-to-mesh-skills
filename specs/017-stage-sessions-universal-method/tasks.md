# Tasks: stage sessions carry the universal method and the review checks

## Phase 1: Research

- [x] T001 Research note `docs/research/stage-sessions-universal-method.md`: measured root cause, prior art with licences, method, tests

## Phase 2: Code (US1–US4)

- [x] T002 [US1–US3] `stage_sessions.py`: roles, `REQUIRED_SECTIONS`, general goals, new sections in `DEFAULT_STAGES`, `stage_prompt` adds missing ones
- [x] T003 [US4] `missing_sections`; tests known-good and known-bad in `tests/test_stage_sessions.py`; known-bad index row

## Phase 3: Checks and release

- [x] T004 Local: compile, tests, `research_first.py` self-test and range, prompt sizes in the research note; `edge_gate_mode` still `warn`
- [x] T005 Settings log row 128
- [x] T006 Push, every CI job green, fast-forward `main` (CI run 51132028585 9/9 green, main fast-forwarded to c51f54c)
