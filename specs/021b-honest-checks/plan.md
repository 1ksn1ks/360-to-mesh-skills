# Plan: honest checks

Method and limits: [docs/research/honest-checks.md](../../docs/research/honest-checks.md). Second cut:
[docs/research/repo-cleanup.md](../../docs/research/repo-cleanup.md), section 5.

| Area | Files |
|---|---|
| Edge score | new `360-outline-fit/scripts/displaced.py`; `pf_fit.py`, `metrics_file.py`, `parts_gate.py`, `stage_sessions.py`, `artifact_gate.py` |
| Inputs, .blend against fit | new `360-staged-modelling/scripts/fit_distance.py`; `artifact_gate.py`, `support.py`, `mesh_check.py`, `pf_fit.py` (`corners.json`) |
| Crash is not a pass | `artifact_gate.py`, `stage_sessions.py`; `--python-exit-code` in every Blender call |
| Newest file | new `360-staged-modelling/scripts/newest_blend.py`, used by the gate, the judges, `repair_loop.py`, `exempt.py` and `merge_scene.py` |
| Second cut | contact rules out of `support.py`, `mesh_check.py` and `exempt.py`; 14 scripts with their tests, prompt lines, config keys and skill lines; specs 011-015 and their note |

No new dependency.
