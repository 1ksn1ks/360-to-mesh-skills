# Plan: universal contact check, universal object region, no cage

Method, limits and measurements: [docs/research/022-universal-contact-region.md](../../docs/research/022-universal-contact-region.md).

| Area | Files |
|---|---|
| Contact | `mesh_check.py` (joints, loose pieces, ground), `parts_gate.py` (`held by`), `artifact_gate.py` (passes PARTS.md and the ground file) |
| Region and coverage | `sil_ref.py`: a check in `mesh_check.py`, a hint in `pf_fit.py` and `fit_diag.py`, an input test in `parts_gate.py` |
| Shrunk | `support.py` keeps the evidence rule only |
| Stages | `stage_sessions.py`: the first stage writes PARTS.md and region.json; `factory_runner.py`, `repair_loop.py` and the config template lose the card |
| Texts | SKILL.md files, `AGENTS.md`, `README.md`, `SCHEMA.md`, `model-format.md`, known-bad index, settings log |

Contact is numpy only, because `mesh_check.py` runs in Blender's Python. No new dependency.
