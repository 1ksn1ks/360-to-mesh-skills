# One session per queue row

Rules: [AGENTS.md, Research first](../../AGENTS.md#research-first).

Status: method chosen
Fix attempts: 0

Line numbers are at `c9c0643`. Paths are inside `.claude/skills/` unless noted. No test was run for this note. The loop is for any object. It does not read a part name, a place, or a scene class.

## 1. Root cause

A row should be one session: model in `bpy`, render one photo-versus-render sheet, run the geometric checks, and on a mismatch do it again. Seven scripts keep a second copy of that state, or send the row down a different pipeline before the loop starts.

### A. The repair memory is a second program

`360-build-factory/scripts/factory_runner.py` `build_one`:

```python
1331  if stage_sessions.enabled(cfg):                         # pass 2 rebuilds through the same stages
1332      return build_in_stages(...)
1342      backup = repair_loop.backup_blends(bdir, worker["tmp"] / f"{bid}_backup")
1361      observed = repair_loop.after_attempt(bdir, blender, backup)
1372      decision = repair_loop.record(bdir, gate, ...)
```

The template turns the first branch on (`factory.config.json` `"per_stage": true`). The row never reaches the attempt loop. It becomes seven stage sessions, each with its own prompt and its own `stage_state.json`.

When that flag is off, the loop still does not remember the mismatch itself. `repair_loop.py` keeps another file (`repair_state.json`), copies every `.blend` before the attempt, opens Blender to hash vertices, and reverts a part a check named as passing (`repair_loop.py:49-80`, `:337-416`). The factory lease is already `.claim.json`. The note the next attempt needs is `FAILURE.md`. The locks, the backup and the vertex hash are a second session.

### B. A class picks the pipeline before anyone models

```python
1016  st = scene_route.route_type(scene_route.cell(row))
1024  elif st == "interior":
1025      mode = "This building is new (todo): start with 360-interior ..."
1035  skill_line = ", ".join(s for s in scene_route.skills(st) if s != "360-scene-merge")
```

`scene_route.py:62-78` returns a different skill list for `interior`, `mixed` and everything else. An empty cell is exterior (`scene_route.py:65-66`). `classify_scene.py:64-66` asks a vision model whether the photo is a room, a building exterior, or a doorway, and writes that label onto the queue (`classify_scene.py:442-459`). A gate, a vehicle or a statue has no honest class. It is sent down the building path, or, if the label is wrong, down the room path, and the prompt then forbids GPS or requires `room_planes.py` (`factory_runner.py:1037-1048`).

### C. One judge request waits in a second queue

`vlm_slot.py` writes a ticket file, holds a lock file, and shuts the socket if a lower number appears (`vlm_slot.py:2-9`). `visual_judge.py:165-179` imports it whenever `slot_dir` is set. The photo-versus-render question is one HTTP POST. The slot can drop that POST (`Preempted`) and the gate then has no sheet. The endpoint URL is already the only address the judge needs (`visual_judge.py:244`).

### D. Blender carries another claim, and another module cache

`session_guard.py:158-204` replaces `bpy.ops` so `wm.save_as_mainfile` raises, and arms `save_pre` / `save_post` (`session_guard.py:230-253`). `blender_client.py:66-77` installs that claim after the factory has already taken `.claim.json`. A save the agent makes in `bpy` is no longer a save: it is a second lease. `save_new.py:38-42` asks the same function again.

`scene_modules.py:17-68` exists because one Blender process serves every row and `import parts_lib` returns the previous row's file. `blender_client.py:41` pastes that function into `RESET_CODE` with `inspect.getsource`, so the purge has no reason to be its own script. The reset already wipes the scene (`blender_client.py:35-40`).

### E. A linter repeats the queue and the router

`wiki_lint.py:38-68` parses the same markdown table as `factory_runner.Queue` (`factory_runner.py:584-613`). `merge_scene.py:62-65` imports it only for that parser. The rest of the linter checks `scene_type`, a missing `scale.json` on an interior row, and HANDOFF headings (`wiki_lint.py:7-10`, `:71-79`). Those rules are the router again. The artifact gate already says whether the row is done.

## 2. Prior art

Licences read from each project's own licence file on 2026-12-23. `https://raw.githubusercontent.com/SWE-agent/mini-swe-agent/main/LICENSE` returned 404; the file that is there is `LICENSE.md`. No code was copied.

| Source | Link | Licence | What it does | What we take |
|---|---|---|---|---|
| mini-swe-agent | [LICENSE.md](https://raw.githubusercontent.com/SWE-agent/mini-swe-agent/main/LICENSE.md) | MIT | One short loop. The project says the large agent it replaces is the part that was not needed | one loop in the runner, not a harness of routers |
| SWE-agent | [LICENSE](https://raw.githubusercontent.com/SWE-agent/SWE-agent/main/LICENSE) | MIT | An agent edits, runs, reads the result, and repeats, inside one session | the session is the row; the next attempt reads the last result |
| Agentless | [LICENSE](https://raw.githubusercontent.com/OpenAutoCoder/Agentless/main/LICENSE) | MIT | Localise, repair, check. Three steps, no tool-using side agent | model, then the factory's own check, then fix |
| Blender | [GPL-2.0 text](https://raw.githubusercontent.com/blender/blender/main/doc/license/GPL-license.txt) | GPL-2.0 (Blender is GPL-2.0-or-later) | A scene is modeled and rendered in `bpy` in one process | the idea only: model and render in the open scene. No GPL code is copied. This repo stays MIT |

## 3. Method

`session_step` in `factory_runner.py` is the loop. For every queue row, up to `max_attempts`:

1. One prompt, for a vehicle and for a house and for anything else. Model freely in `bpy`. If `scale.json` is in the folder, scale from it; otherwise scale from the drone GPS. Render one photo | render | blend sheet with the `sbs.py` already copied into `scripts/ref/`. Save with `save_new.py`.
2. The factory runs `artifact_gate.py`. That is the geometric check (contact, size, coverage, the mesh) and it already requires the critic sheet. A missing input stays `not run` or `infra_error`, never a pass. `infra_error` does not start a repair.
3. A failing gate writes `FAILURE.md` (`EXPECTED`, `SAW`, `DEAD ENDS`). A passing gate deletes it. The next attempt reads that file.
4. The same normalised `SAW` on the next attempt stops the row (`NEEDS_REVIEW needs-human repeat`). Attempt `max_attempts` stops it (`needs-human budget`). Numbers, file names and case do not make a new `SAW`. That is the comparison key already in `repair_loop.normalise` (`repair_loop.py:87-94`). It is not retuned.

`sessions.per_stage` in the template becomes false, so a run uses this loop. The stage machine stays in `stage_sessions.py` and runs only when that key is set true.

What is deleted, and where a few lines go because a caller still needs them:

| Removed | What replaces the one piece a caller still needs |
|---|---|
| `repair_loop.py` | `session_step` in `factory_runner.py`. No locks, no `.blend` backup, no `--unlock`, no `repair.lock_checks` |
| `vlm_slot.py` | the judge's existing HTTP POST. `--vlm-slot-dir` is dropped. An old config key is ignored |
| `session_guard.py` | `save_new.check_save` refuses a foreign scene at the one save path. No `bpy.ops` proxy |
| `scene_modules.py` | the same purge function, pasted into `blender_client.RESET_CODE` from `blender_client.py` |
| `classify_scene.py`, `scene_route.py` | nothing. The prompt does not read `scene_type` |
| `wiki_lint.py` | `merge_scene` reads the queue with `factory_runner.Queue` |

`save_new.check_save` keeps the rules already measured for object names: a leading id, then a non-alphanumeric (`b02_wall`, `B02.roof`; `b10_wall` is not `b1`). No new number.

| Number | Value | Where it comes from |
|---|---|---|
| attempts | 3 | already `max_attempts` in the config. Not retuned |
| same mismatch | the normalised `SAW` | the comparison key at `repair_loop.py:87-94`. Not retuned |

**Why not:** a class, then a skill list (section 1 B). A part lock that reopens Blender to hash vertices (section 1 A): the next attempt is told what failed, and a repeated `SAW` stops the row. A ticket queue in front of one POST (section 1 C). Wrapping `bpy.ops` (section 1 D): the factory lease is `.claim.json`, and `save_new.py` is the save.

### What it will not handle

- A model that is wrong in a way no check names. The reviewer still looks.
- Two different faults whose text is the same once numbers and file names are removed. They count as one repeated mismatch.
- `sessions.per_stage` true. That is the old stage machine, off in the template.
- A save that does not go through `save_new.py`. The `bpy.ops` proxy is gone on purpose.

## 4. Tests

`tests/test_session_loop.py`. Every case runs on an object that is no building and on a building. No Blender.

Known-good (must pass):
- A vehicle and a house whose gate report is ok: the note is removed, the step does not stop, and the prompt is the same loop (model in `bpy`, one photo-versus-render sheet, no scene class).
- `save_new.check_save` allows a vehicle's own objects and a house's own objects.

Known-bad (must fail; rows in `tests/known_bad/README.md`):
- The same `SAW` on the next attempt, for a gate and for a house: stop `repeat`, not done.
- A third attempt that still fails, with a different `SAW`: stop `budget`.
- A report that is not ok, including one whose line says the check was `not run`: not a pass.
- A prompt that names `classify_scene`, `scene_route`, `repair_loop` or `wiki_lint`.

Where the heavy runs go: `HANDOFF.md` is not in git. The open task is the full suite on Ubuntu, including the example. Pass rule: every suite ends with its own pass line, and no step names a removed file.
