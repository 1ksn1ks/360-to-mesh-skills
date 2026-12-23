# Plan: honest checks

Method and limits: [docs/research/honest-checks.md](../../docs/research/honest-checks.md).

| Area | Files |
|---|---|
| Lines | `360-outline-fit/scripts/line_edges.py`, `360-build-factory/scripts/stage_sessions.py` |
| Edge score | `pf_fit.py`, `metrics_file.py`, `parts_gate.py`, `stage_sessions.py`, `artifact_gate.py` |
| Inputs, .blend against fit | `artifact_gate.py`, `support.py`, `mesh_check.py`, `pf_fit.py` (`corners.json`) |
| Newest file | one helper in `360-staged-modelling/scripts/`, used by every picker |

No new dependency.
