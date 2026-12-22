# Implementation Plan: held-out frames and the proof-frame spread

**Branch**: `019-held-out-frames` | **Spec**: [spec.md](./spec.md) | **Research**: [docs/research/held-out-frames.md](../../docs/research/held-out-frames.md)

## Summary

A stdlib helper splits the frames that see a part into proof and held-out sets and writes `split.json` next to the
part's fit. The gate reads the solved cameras, the split and `metrics_heldout.json`. There are no new tuned
thresholds.

## Changes

| File | Change |
|---|---|
| `docs/research/held-out-frames.md` (new) | Root cause, prior art with licences, method, tests |
| `.claude/skills/360-outline-fit/scripts/split_frames.py` (new) | Candidates, groups, ray angles, split, `split.json` |
| `.claude/skills/360-build-factory/scripts/parts_gate.py` | Proof spread from `raw/frames.json`; held-out check in `part_fit` |
| `.claude/skills/360-build-factory/scripts/stage_sessions.py` | No change: `fit_check` reaches the held-out check through `part_fits` |
| `.claude/skills/360-outline-fit/SKILL.md` | Section 4b: `split_frames.py`, `--tag heldout` |
| `.claude/skills/360-staged-modelling/SKILL.md` | Proof frames from `split_frames.py`; angle definition |
| `.claude/skills/360-visual-qa/SKILL.md` | Check 2 names what the gate reads |
| `tests/test_held_out_frames.py` (new), `.github/workflows/ci.yml` | Known-good and known-bad tests |
| `tests/test_parts_gate.py` | Fixture carries a split and a held-out score (`test_detail_levels` needs no change: its `cloud` row passes the spread check through the optical-axis centre) |
| `tests/known_bad/README.md`, `docs/SETTINGS_AND_EXPERIMENTS_LOG.md` | Index rows, row 131 |

## Constitution Check

- **Research note first.** It is committed before the code.
- **Universal.** No place, building or object names. The angle works for any part and any camera layout.
- **Drone data only.** Solved cameras from the drone frames; no city, GIS or OSM data; no SAM; no photo textures.
- **Thresholds.** 30 deg (the method; = view_budget sector), 4 px / 10 samples (pf_fit), 1 mm (view_budget). None new.
- **Merge.** Branch pushed; testing and merging run on Ubuntu. No CI wait, no `main` change here.

## Later steps (not in this change)

1. Planted defects and blind naming.
2. Thin-part width tool, unrolled grid for curved parents, curved-edge matching in `pf_fit.py`.
3. Edge-gate calibration, then block mode.
