# Stage budget hygiene

Copy of [TEMPLATE.md](TEMPLATE.md). Line numbers are from `4944e87` (origin/main when this note was written), unless a later section says the code has moved.

Status: implemented
Fix attempts: 3

## 1. Root cause

A low-detail per-stage run (template `sessions.per_stage` true, `timeout_sec` 5400) was observed on three buildings. Every building that was given a full slot passed card, shell, infill and roof. One also passed ends and attachments. All three then hit the 90-minute building cap with 4.6–12.9 minutes still showing on the stage that was in progress. Stage wall clocks from that run:

| Stage | Minutes | Sample |
|---|---|---|
| card | 10–21 | 3 |
| shell | 13.5–43.3 | 3. One building failed the fit at 37.4, then passed on attempt 2 in 5.8. 37.4 + 5.8 = 43.2, so 43.3 is the stage wall, not one call |
| infill | 11–17 | 3 |
| roof | 8.7–15.3 | 3. One attempt failed at 9.5 because of a stale `metrics.json`, then passed in 5.8. 9.5 + 5.8 = 15.3 |
| ends | 12.3 | 1 |
| attachments | 15.7 | 1 |
| final | not finished | killed while 4.6–12.9 min of that stage was still unused |

Two hygiene bugs were in the same logs. Both are in the code below. The times are the operator's measurements from that run, not a new stopwatch pass for this note.

### (a) `parts_lib` stays in `sys.modules`

The factory resets Blender before each building (`factory_runner.py` `reset_blender`, called from `build_one` at 1419). The reset payload is `blender_client.RESET_CODE` (lines 37–59). It loads an empty file, deletes data blocks and purges orphans. It never touches `sys.modules` or `sys.path`.

The bridge runs each script in a new dict:

```python
# .claude/skills/360-staged-modelling/scripts/blender_bridge_startup.py:140
exec(compile(code, "<bridge>", "exec"), {"__name__": "__main__", "bpy": bpy})
```

`blender_client.WRAP` (lines 22–30) does the same for a script file. A new globals dict does not clear the process cache. CPython returns the module already stored under that name. The attachments stage tells the agent to import `scripts/parts_lib.py` (`360-staged-modelling/SKILL.md` lines 23 and 50–53). That name is not `parts_library` (the factory's local library). Nothing in this repo deletes `sys.modules["parts_lib"]`. A later building's `import parts_lib` therefore binds the previous building's module until a person deletes the cache entry. That matches the log: a worker had to purge `parts_lib` by hand during attachments.

`parts_library.py` is a different module and lives under the skill tree. It must stay loaded.

### (b) A stale `metrics.json` is this attempt's verdict

`pf_fit.py` writes the score with a plain `open()` at the end of a real fit (lines 799–800) and, for `--init` / `--eval-only`, only `metrics_<tag>.json` (line 754). The document has no write time. `stage_sessions.fit_metrics_files` (lines 128–135) collects every `metrics.json` under the building folder and `<scene>/work/planefit/<id>/metrics.json`. `newest` (lines 115–117) keeps the greatest mtime.

`fit_result` (lines 138–155) then:

1. Fails with "older than this stage" when `since` is set and that mtime is older, without reading the frames.
2. Otherwise scores whatever file won the mtime sort.

`since` is `t0` taken in `run_building` (line 227) before the agent runs. Roof's checks include `fit` (`DEFAULT_STAGES`, lines 49–52), so a shell-era file is "older than this stage" even when every frame passed. A file that was copied or touched can also win `newest` while its frames are an old FAIL, and those names become the stage failure. The roof attempt that died at 9.5 minutes is this check: the factory, not the fit's own runtime, rejected the attempt. Attempt 2 wrote a file the check would accept and passed in 5.8 minutes.

`artifact_gate.py` `--require-fit-pass` (lines 496–501) calls `fit_result` with no `since`. A touched FAIL can beat an older real PASS there too, because both readers share `newest`.

### (c) The building clock, not the stage clock, killed the last stage

`detail_levels.timeout` (lines 104–106) multiplies `timeout_sec` by `time_factor`. The low preset is empty (line 31), so low stays 5400 s. High is 4× and its repair cap is 5400 s (lines 32–33). That 4× was not remeasured here and stays.

`build_in_stages` (lines 1547–1563): the per-call limit is `sessions.stage_timeout_sec` or `repair_timeout_sec` (2400 s). Time left is `timeout_sec` minus elapsed. The agent is refused only when less than 60 s remains. Otherwise the call gets `min(2400, left)`. A last stage can therefore run until the building cap fires while its own 40-minute allowance still has time left. 4.6–12.9 minutes matches that remainder. 60 s is not a measured stage length. The shortest stage that finished in this run was the roof low end, 8.7 minutes (522 s). 4.6 minutes (276 s) is under that. 12.9 minutes (774 s) is over it, so a floor of 522 s would still have started that one. The cap itself is what ran out.

Passed stages are already skipped (`run_building` lines 217–218) and `stage_state.json` is saved on timeout (lines 229–232). The queue status is `NEEDS_REVIEW timeout stage-<name>` (`build_in_stages` lines 1572–1575). `order_candidates` (line 812) claims `todo`, `IN PROGRESS`, and a recovered `RUNNING` only. `NEEDS_REVIEW` is not claimed, so the saved passes are not resumed until a person edits the row. `worker_loop` (line 1331) also keeps the id in its skip set for the rest of the process.

Sum of the six measured stage maxima: 21 + 43.3 + 17 + 15.3 + 12.3 + 15.7 = 124.6 minutes = 7476 s. That already includes one failed shell attempt and one failed roof attempt. It is more than 5400 s, and final is not in it. No completed final time was recorded. The longest measured stage is shell at 43.3 minutes, so one more stage of the same kind is bounded by 43.3 minutes, not by a new guess. 124.6 + 43.3 = 167.9 minutes = 10074 s.

One shell call of 37.4 minutes is under the 2400 s stage cap. The 43.3 minute shell figure is two calls. The stage cap stays 2400 s.

### What is not a second vision loop

`build_prompt` (lines 1166 and 1188) tells a single-session builder to run up to 3 critic rounds and to render sbs, close-ups and a walk after every change. `build_in_stages` does not use that prompt. `stage_prompt` (lines 159–183) names one sbs path and the critic log. It does not attach a second set of images and it has no image count. `photo_reads_per_part` 16 is the high preset only (`detail_levels.py` line 33). Low detail does not add it.

The repeated work on the path that actually ran is roof's `fit` check. `pf_fit.evaluate` writes one overlay JPEG per frame (lines 647–671). Roof includes `fit`, so a session whose `model.py` and `params.json` did not change is still told to re-fit, and an older PASS fails the stage. The shell stage already ran that fit. Card-roof, mesh and edges still check the Blender roof. The fit check stays for a session that does edit the outline. It must not fail, and must not demand a new fit, when those two files are unchanged.

The blind judge stays off. Nothing in this note turns it on.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| pytest 8.3.4 | https://github.com/pytest-dev/pytest `src/_pytest/monkeypatch.py` (`syspath_prepend`, `undo`) | MIT. LICENSE: "The MIT License (MIT)", "Copyright (c) 2004 Holger Krekel and others" | A long-lived process saves `sys.path`, calls `importlib.invalidate_caches`, and `undo` puts the path and dict entries back | Drop `parts_lib` and any module loaded from `wiki/<id>/scripts`, then invalidate the import caches. Code copied: no |
| CPython 3.12.7 | https://github.com/python/cpython | PSF License Version 2. LICENSE: "Python software and documentation are licensed under the Python Software Foundation License Version 2." Copyright line in clause 2 runs through 2023 | `import` returns the module already in `sys.modules` (The Python Language Reference, The import system) | A fresh globals dict does not isolate a long-lived Blender. Delete the cache entry. Code copied: no |
| python-atomicwrites 1.4.1 | https://github.com/untitaker/python-atomicwrites | MIT. LICENSE: "Copyright (c) 2015-2016 Markus Unterwaditzer" and the MIT permission grant | Write a temporary file and `os.replace` it into place so a reader never sees a half-written file | `metrics.json` is replaced whole and carries `_written_at`. A later copy keeps the old stamp. `stage_sessions.save_state` already uses `Path.replace`. Code copied: no |
| Apache Airflow 2.10.4 | https://github.com/apache/airflow | Apache-2.0. LICENSE begins "Apache License Version 2.0, January 2004" | The DAG controls order, retries and timeouts (docs, Core Concepts, DAGs, 2.10.4). A task runs when the tasks it depends on have succeeded. `BaseOperator.execution_timeout` is the per-task limit | The 2400 s call cap stays. The building budget is separate. A passed stage is not run again. A timed-out stage stays claimable until `max_attempts`. Code copied: no |

## 3. Method

- **Modules.** `purge_scene_modules()` drops `parts_lib`, `parts_lib.*`, any module whose `__file__` is `parts_lib.py`, and any module loaded from `wiki/<id>/scripts`. It removes those directories from `sys.path` and calls `importlib.invalidate_caches`. It does not drop `bpy`, the standard library, or `parts_library`. A module whose `__file__` cannot be read is left in place. The bridge puts its own script directory on `sys.path` before the import: Blender does not always do that, and the ping handler swallows a failed sibling import, so a missing `scene_modules` would still answer a ping and then fail the first `execute_code`. CI of `a771de5` did that: the checks job passed, and the Blender job failed on the bridge round trip (the log itself needs admin rights, so this is the unguarded new import on that step). `RESET_CODE` includes the same function, so a reset that arrives through the blender-mcp add-on purges too.
- **Metrics.** `write_metrics` stamps `_written_at` (time at the write) and replaces the file atomically. The stamp is a float, not a frame. `frames_of` drops it. `pf_critic.pick` and the example's HANDOFF numbers use that, because both walk every value. The first CI run of this change (commit `c65b874`, checks job and the Blender example job) died there: `pick` subscripted the float. `fit_result(since)` scores a file stamped at or after `since`. Otherwise it accepts the newest stamped file (mtime only when nothing is stamped) when every frame passed and `model.py` / `params.json` beside the metrics and under `scripts/planefit/` are not newer than that stamp. Any other pre-existing file, including a FAIL whose mtime was touched, yields `fit: no metrics written this attempt` and does not name the old frames. With no `since` (the gate), a stamp beats a touched mtime, and a PASS older than the outline files fails with that reason rather than as a pass. A real FAIL stamped during this attempt still names its frames.
- **Clock.** Low-detail per-stage building budget is 10074 s, the sum in section 1. `sessions.building_timeout_sec` 0 means that constant. A configured low timeout that is already longer is kept (`max`). High detail keeps `timeout_sec * time_factor` and does not use 10074. The single-session path keeps 5400 s. A stage starts only when at least 522 s remain (8.7 min, the shortest stage that finished). The per-call cap stays 2400 s. `max_attempts` stays 3 and is counted across runs for a stage whose saved result is `timeout`. While attempts remain, the queue cell is `IN PROGRESS` (claimable) and the worker takes the id back out of its skip set, so the same process can continue. Passed stages stay passed. At `max_attempts` the cell is `NEEDS_REVIEW timeout stage-<name>`.
- **Roof fit.** The check hint tells the agent to re-run `pf_fit.py` only after a change to `model.py` or `params.json`. The factory accepts the earlier PASS in that case, so it does not open a repair session and does not require another overlay render. The single-session "after every change" paragraph is left in place: this run did not use it.
- **Why this and not the alternatives.** Reloading by name inside the agent script does not run if the agent imports once and trusts the cache. Deleting every non-stdlib module would drop `bpy` and the skill modules. Ignoring mtime entirely and requiring a new fit on every roof attempt is the behaviour that spent the 9.5 minutes. Raising only the 60 s floor to 522 s would still have started the stage that had 12.9 minutes left; the building budget has to move. Multiplying 10074 by the high-detail 4× would change a preset this run did not measure.
- **Limits.** n = 3 buildings, detail low, vision on, one slot each. Ends and attachments were seen once. Final has no completed time; 43.3 minutes is an upper bound taken from the longest measured stage, not a measurement of final. A stage that runs longer than its measured maximum can still hit the building budget and resume. `max_attempts` can then spend three full budgets on a stage that keeps timing out. The judge stays off. This does not change mesh, roof-kit or support checks.

## 4. Tests

Known-good (must pass):

- Two building script folders each define `parts_lib.MARK`. After the purge, `import parts_lib` from the second folder sees the second module. `json` is still the standard module. `RESET_CODE` contains the purge, and a bridge `execute_code` (bpy stubbed, no Blender process) prints the second module's mark.
- A `metrics.json` stamped during this attempt with every frame passing is a pass. One failing frame stamped during this attempt names that frame.
- An earlier all-PASS file, with `model.py` and `params.json` not newer than its stamp, passes a later stage.
- The low building budget is 10074 s and the start floor is 522 s. 276 s left does not start a stage. 774 s left starts and is capped by the remaining time. A high-detail run keeps the multiplied run timeout. A timeout with attempts still left is queue status `IN PROGRESS`. The same stage, resumed, does not repeat a passed stage, and a third timeout at `max_attempts` 2 does not start another session.

Known-bad (real failures, must fail; each one also goes in `tests/known_bad/`):

- A `parts_lib` already in `sys.modules` from another `wiki/<id>/scripts` must not be the module the next scene imports.
- A pre-existing `metrics.json` whose frames FAIL, with a fresh mtime and no new `_written_at`, must not pass and must not report those frame names (`fit: no metrics written this attempt`).
- A PASS whose `model.py` is newer than the stamp must not pass the fit check.
- A stage call with 276 s of building time left (the 4.6 minute remainder) must not start.

Where the heavy runs go: none. These tests do not start Blender. GitHub CI runs `tests/test_stage_budget.py` and `tests/test_stage_sessions.py`.
