# Plan: one row session in `factory_runner.py`, seven scripts out

Method, limits and sources: [docs/research/024-clean-session-loop.md](../../docs/research/024-clean-session-loop.md).

| Area | Files |
|---|---|
| The loop | `factory_runner.py`: `session_step`, one prompt, `FAILURE.md`, `per_stage` false in the template |
| Save check | `save_new.py` only. The `bpy.ops` proxy goes with `session_guard.py` |
| Reset | `blender_client.py` holds the purge string. The bridge calls it |
| Queue | `merge_scene.py` uses `factory_runner.Queue` |
| Judge | `visual_judge.py` posts HTTP. No slot |
| Texts | skill docs, `AGENTS.md`, `SCHEMA.md`, the example, the settings log |

No new script. No new dependency. The stage machine stays in `stage_sessions.py` and is off unless `sessions.per_stage` is set true.
