# Plan: one check of size and coverage, `support.py` out

Method, limits and sources: [docs/research/023-universal-sil-coverage.md](../../docs/research/023-universal-sil-coverage.md).

| Area | Files |
|---|---|
| Size, coverage, `not` boxes | `sil_ref.py`: a check in `mesh_check.py`, a hint in `pf_fit.py` and `fit_diag.py`, the same ground cut in `parts_gate.py` |
| Outline of the fit | `pf_fit.py`: true masks only. `pf_critic.py` and `judge_evidence.py` rank frames without an IoU |
| Gone | `support.py`, its flags in `mesh_check.py` and `artifact_gate.py`, its key in `factory_runner.py`, `stage_sessions.py` and the config template |
| Texts | SKILL.md files, `AGENTS.md`, `model-format.md`, known-bad index, settings log, note 022 |

numpy only, because `mesh_check.py` runs in Blender's Python. No new dependency.
