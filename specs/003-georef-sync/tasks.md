# Tasks: Time sync between the extracted frames and the drone's GPS track

**Input**: [spec.md](./spec.md), [plan.md](./plan.md), [docs/research/georef-sync.md](../../docs/research/georef-sync.md)

## Phase 1: Setup

- [x] T001 Research note `docs/research/georef-sync.md`, pushed before code (`3d3e925`)
- [x] T002 Read-only diagnostic for the owner (chat only), tested on a model rebuilt from the same flight's SRT

## Phase 2: Foundational

- [x] T003 [US1] `similarity_fit` (SciPy Kabsch + closed-form scale), `trial_score` (one LTS concentration step)
- [x] T004 [US1] `sync_search`: windows ±2h and 1 ± 2/(m−1), coarse and fine grid, edge flag, band of equally good trials, determination
- [x] T005 [US1] `main`: `--sync auto|off`, synced times, drop frames outside the track, `time.sync`, two checks

## Phase 3: Tests

- [x] T006 [P] [US1] Pure: fence-post and 0.6 s offset recovered; right model unchanged
- [x] T007 [P] [US2] Pure: 5 s offset on the edge, shuffled stays high, straight line not determined, slow orbit determined, 5 frames do not run
- [x] T008 [US1] [US2] COLMAP 4.2.1: rig linspace passes with sync, fails with `--sync off` (recorded real failure), 0.6 s passes, 5 s fails on the edge

## Phase 4: Polish

- [x] T009 Known-bad index row; settings-log row 111; SKILL.md
- [ ] T010 CI green; fast-forward main
- [ ] T011 Owner runs the diagnostic and the rerun on Ubuntu; result recorded against row 111
