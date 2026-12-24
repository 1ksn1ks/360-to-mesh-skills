# Plan: finish the script cleanup

The deletion list in `spec.md` is the contract. Implementation is a fold, not a new checker and not a new threshold.

1. Move each of the thirteen modules' functions into the kept file named in the list. A name that would overwrite the host is prefixed. The old module name stays importable after the host loads, because tests and the gate import those names.
2. Each kept script's command line accepts the old flags: `--wall` and the photo-count flags on `split_frames.py`, `--surface` on `grid.py`, critic flags or a leading image path on `sbs.py`, `judge` / `blind-naming` / `planted` on `review_common.py`, `--village` on `terrain_mesh.py`.
3. Heavy imports stay where they were. `split_frames.py` does not import numpy or OpenCV at load. `grid.py` does not import OpenCV. `sbs.py` does not import OpenCV until a critic row is drawn. `terrain_mesh.py` does not import `bpy` until a mesh or a village append runs. `factory_runner.py` does not import `pf_fit` until a stage scores frames.
4. `sessions.per_stage` stays false. The stage machine, `fit_result`, and the outline-fit path insert move with `stage_sessions.py` because the live gate and the known-bad stage tests call them.
5. Tests of kept behaviour move into a test file the workflow already runs. Tests that only imported a removed entry point are not rewritten into a new file.
6. Skill text, the factory config, CI steps, and the known-bad index stop naming removed files. The third cut is recorded in `docs/research/repo-cleanup.md`. No new research file.

Checks before the push: `py_compile` and `ruff check --select F,E9`. The suite runs on Ubuntu, not on this machine.
