# Implementation Plan: Stage budget hygiene

**Branch**: `stage-budget-hygiene` | **Date**: 2026-12-20 | **Spec**: [spec.md](./spec.md)

## Summary

Three fixes, one budget. The Blender bridge drops per-building modules before each script and on reset. `metrics.json` carries `_written_at` and is replaced atomically; a stage scores that stamp, or an earlier PASS whose outline files did not change. The low-detail per-stage building budget becomes the measured sum, 10074 s, and a stage with under 522 s left does not start. A timeout resumes while `max_attempts` remains.

The method and the arithmetic are in [docs/research/stage-budget-hygiene.md](../../docs/research/stage-budget-hygiene.md).

## Technical Context

**Language/Version**: Python 3.8+ (CI 3.12)

**Primary Dependencies**: stdlib for the new helpers. `pf_fit.py` already uses numpy, scipy and OpenCV; the writer it calls does not.

**Testing**: `tests/test_stage_budget.py` (new CI step) and the existing `tests/test_stage_sessions.py`. No Blender.

**Constraints**: no local suite on this PC. No judge. Thresholds are the measured sums in the research note.

## Constitution Check

- I. Prior art: pytest (MIT), CPython (PSF-2.0), python-atomicwrites (MIT), Apache Airflow (Apache-2.0). Licences read from those LICENSE files. No code copied. PASS
- II. Research note is in the branch before the code commit. PASS
- III. 10074 s and 522 s are the sums in the note (stage maxima, shortest finished stage). `max_attempts` and 2400 s are the existing settings. PASS
- IV. Generic names only. PASS
- V. CI only. PASS

## Design

- `360-staged-modelling/scripts/scene_modules.py`: `purge_scene_modules()`. `RESET_CODE` is that function's source plus a call, then the existing bpy reset.
- `blender_bridge_startup._execute`: call the purge before `exec` on `execute_code`.
- `360-outline-fit/scripts/metrics_file.py`: `write_metrics(path, frames)` adds `_written_at` and `os.replace`. `pf_fit.py` uses it for `metrics.json` and `metrics_<tag>.json` only.
- `stage_sessions.fit_result`: stamp, else unchanged-outline PASS, else `no metrics written this attempt` when `since` is set. `critic_log` follows the same chosen file. Fit hint text updated.
- `stage_sessions.building_budget`, `stage_call_seconds`, `timeout_queue_status`, and timeout attempt carry in `run_building`.
- `factory_runner.build_in_stages` uses the budget and the floor. A resumable timeout returns `resume`. `worker_loop` drops that id from its skip set.
- Template `sessions.building_timeout_sec`: 10074. High detail ignores it.
- Settings log row 113. Current timeouts row updated. README "How long" states both clocks.

## Not in this change

- The single-session prompt's "Visual QA after every change" paragraph.
- `repair_timeout_sec`, `max_attempts`, the high-detail `time_factor`.
- `kit_checkers.py`, `roof_kit.py`, `mesh_check.py`. `artifact_gate.py` keeps calling `fit_result` and only its help line changes if the wording would be wrong.
