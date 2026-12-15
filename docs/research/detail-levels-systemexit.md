# Detail-levels test failure and the SystemExit leak in pflib.load_model

Copy of [TEMPLATE.md](TEMPLATE.md). Two failures found by the reaudit-paths job, diagnosed here. The fix is
recorded in section 5.

Status: fixed (section 5), pending CI
Fix attempts: 1 (after 2 failed attempts, rewrite section 1 before trying again)

## 1. Root cause

Both failures reproduced on `main` (branch `detail-diag` = `origin/main` at `5963b0f`, clean tree).

### (a) `tests/test_detail_levels.py::test_runner_gate_check_is_level_aware` fails on main

Command and output (Python 3.14.4, pytest 9.0.2):

```
$ python3 -m pytest tests/test_detail_levels.py -q
...
FAILED tests/test_detail_levels.py::test_runner_gate_check_is_level_aware - A...
1 failed, 5 passed in 1.37s
```

The failing assertion is `tests/test_detail_levels.py:138`, the second block (empty `detail` cell → config
default `low` → the gate is expected to pass):

```
>           assert rep["ok"] and rep["detail_level"] == "low", rep["missing"]
E           AssertionError: ['fit: no outline-fit metrics.json (pf_fit.py) for this building']
```

Chain, with files and lines:

1. The fixture `scene()` copies the shipped template
   `.claude/skills/360-build-factory/templates/factory.config.json`, whose gate block now contains
   `"require_fit_pass": true` (template line 66).
2. `factory_runner.py:433` lists `require_fit_pass` in `GATE_KEYS`, so `gate_check`
   (`factory_runner.py:613-616`) passes it to `artifact_gate.check_building`.
3. `artifact_gate.py:428-430`: `if require_fit_pass: ok, line = stage_sessions.fit_result(bdir)` and the
   line goes into `missing` → `rep["ok"]` is False.
4. `stage_sessions.py:138-142`: `fit_result` returns
   `"fit: no outline-fit metrics.json (pf_fit.py) for this building"` when no `metrics.json` exists under
   the building folder or `<scene>/work/planefit/<id>/`. The committed example
   `examples/synthetic_scene/` has never contained a `metrics.json`
   (`git log --diff-filter=A -- "examples/synthetic_scene/**/metrics.json"` is empty), and
   `.gitignore` excludes `examples/synthetic_scene/scene/work/`, so a fresh checkout can never have one.

What changed and when: commit `4ea3a80` (2026-12-14 17:44 +0100, "Run one fresh agent session per build
stage, with the factory's checks between stages.") added `"require_fit_pass": true` to the template and
wired the check, and touched `tests/test_stage_sessions.py` but not `tests/test_detail_levels.py` (last
edited in `f595853`, 2026-12-14 17:04, forty minutes earlier). Verified causality by exporting both
commits to `/tmp` with `git archive` and running the test there:

```
$ git archive 4ea3a80^ | tar -x -C /tmp/pre4ea && cd /tmp/pre4ea && python3 -m pytest tests/test_detail_levels.py -q
6 passed in 1.63s
$ git archive 4ea3a80   | tar -x -C /tmp/pre4ea && cd /tmp/pre4ea && python3 -m pytest tests/test_detail_levels.py -q
FAILED tests/test_detail_levels.py::test_runner_gate_check_is_level_aware - A...
1 failed, 5 passed in 1.43s
```

So `4ea3a80` broke the test on main; the failure is independent of any branch change. Measured: the pytest
runs, the template diff, the empty metrics.json history. No inference needed beyond the chain above.
Note the first block of the test still passes because it only asserts `not rep["ok"]` plus the blend/QA
strings; only the low-detail "passes" expectation is broken.

### (b) `pflib.py:123` raises `SystemExit`, which `except Exception` does not catch

`pflib.load_model` validates a parametric model and raises `SystemExit` for a malformed one:

```python
# .claude/skills/360-outline-fit/scripts/pflib.py:121-123
for k in ("NAMES", "X0", "LO", "HI", "build", "pose"):
    if not hasattr(M, k):
        raise SystemExit(f"{path}: the model must define {k} (or PARAMS = [(name, init, lo, hi), ...])")
```

`SystemExit` derives from `BaseException`, not `Exception` (CPython docs, section 2), so every guard that
means "a malformed model must not kill the run" misses it:

- `line_edges.py:1088-1091` — `audit_building` wraps `load_model` in `except Exception` and would return a
  missing-overlay report (infra) for a malformed model.
- `line_edges.py:1196-1198` — `apply_to_report` (the gate path, `factory_runner.py:576-589`
  `with_line_edges`) wraps `audit_building` in `except Exception`.
- `judge_gpu.py:520-522` — `_edge_overlay` wraps `audit_building` in `except Exception` and records
  `{"overlay_ok": False, "infra": ...}`.
- `judge_gpu.py:763-766` — `_run`, the judge-gpu daemon thread, wraps `loop.step()` in `except Exception`.

Reproduced with one malformed building (`scripts/planefit/model.py` containing only `# model`, plus a
`frames.json` so `find_frames` succeeds), script inlined in section 4:

```
== 1. pflib.load_model on the malformed model ==
SystemExit raised: .../model.py: the model must define NAMES (or PARAMS = [(name, init, lo, hi), ...])
== 2. line_edges.audit_building (its `except Exception` at line_edges.py:1091) ==
SystemExit ESCAPED audit_building: ...
== 3. judge_gpu.Loop._edge_overlay (its `except Exception` at judge_gpu.py:522) ==
SystemExit ESCAPED _edge_overlay: ...
== 4. threading: SystemExit in the judge-gpu daemon thread ==
thread finished (dead): not alive = True
```

Consequence in production: during a reaudit pass (`judge_gpu.py:581` `_reaudit_one` → `_edge_overlay`), one
malformed `model.py` kills the judge-gpu daemon thread silently — no infra record, no `NEEDS_REVIEW`
handling, no backoff — and the same leak reaches the gate CLI process through `apply_to_report` when
`edge_gate_mode` is `warn` or `block`. Measured: levels 1-4 above. What changed and when: the `SystemExit`
line dates from `4e26cdc` (2026-12-13 11:49 +0100, "Ship site-agnostic outline-fit tools and exercise them
in the example"); the `except Exception` guards were written later in `ff3bcc8` (2026-12-14 11:48) and
`d3ec809` (2026-12-14 12:14). The two halves were never connected: `SystemExit` is the right idiom for a
script's top level (`pf_fit.py`, `pf_critic.py`, `line_edges.py` `__main__` exit with the message and
status 1), but `load_model` is library code and every library caller treats a malformed model as
recoverable.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| CPython built-in exceptions docs | https://docs.python.org/3/builtins/exceptions.html | PSF-2.0 (stated in the page footer; CPython LICENSE) | Defines the hierarchy: `SystemExit` derives from `BaseException` "so that it is not accidentally caught by code that catches `Exception`" | The rule: library code raises `Exception` subclasses; `sys.exit()`/`SystemExit` belongs to script top levels. Code copied: no |
| Invoke (`pyinvoke/invoke`) | https://github.com/pyinvoke/invoke | BSD-2-Clause (LICENSE) | `invoke/exceptions.py` defines `Exit(Exception)` — "Simple custom stand-in for SystemExit" — so callers' `except Exception` sees it | The pattern for fix (b)1: a library-level "stop" signal as an `Exception` subclass, with the CLI translating it to `sys.exit`. Code copied: no |
| pytest fixtures docs | https://docs.pytest.org/en/stable/how-to/fixtures.html | MIT (pytest LICENSE) | "making sure tests aren't affected by each other ... each test gets its own fresh batch of data ... starting from a clean state" | The rule for fix (a): a test scene must be self-contained and must not silently depend on a mutable shipped default (the template); when a test isolates itself from an unrelated option, the isolation must be asserted, not assumed |
| laxy#300 (Fabric `Abort` escapes a Celery task) | https://github.com/MonashBioinformaticsPlatform/laxy/issues/300 | not read (issue, no code) | A library raising `SystemExit` broke a downstream consumer that could not encode it | Evidence that library-raised `SystemExit` bites real callers; no code taken |

## 3. Method

Diagnosis only — no code changed. Two universal fixes per failure, with trade-offs; the fix commit picks
one and records the choice here.

(a) `test_runner_gate_check_is_level_aware` vs `require_fit_pass: true`:

1. **Fixture writes a passing `metrics.json`.** `scene()` creates `wiki/b01/fit/metrics.json` with every
   frame `"pass": true` (the format `stage_sessions.fit_result` reads: `{frame: {"pass": bool}}`). The test
   keeps exercising the real gate with the template's options untouched. Trade-off: the fixture now pins
   the metrics format; a format change breaks the test loudly (acceptable — that is the point).
2. **Fixture pins the option off.** `scene()` replaces `"require_fit_pass": true` with `false` in the
   copied config, the same spirit as `3e406ce` ("fake mesh_check in the test scene, so they hold with
   mesh_check on or off in the template"). Trade-off: the test stops covering the `require_fit_pass` path
   (covered by `tests/test_stage_sessions.py`), and the replace must assert it matched, or a template
   rename would silently re-break the test.

Not an option: flipping the template default to `false` — the default is a deliberate product decision
(log entry 60); a test must not move product defaults.

(b) `SystemExit` from `pflib.load_model`:

1. **Raise `ValueError` (or a `ModelError(Exception)` subclass) in the library; CLIs translate.**
   `load_model` raises an `Exception` subclass; `pf_fit.py`, `pf_critic.py`, `line_edges.py __main__` and
   any other script entry catch it and `sys.exit(str(exc))` so the message and exit status 1 stay
   identical. Matches the CPython rule and the Invoke `Exit` pattern; fixes the leak once, at the source,
   for all four guard sites. Trade-off: every caller that relied on `SystemExit` for a clean CLI exit must
   keep the translation, and the message text is part of the contract (tests quote it).
2. **Widen the guards: `except (Exception, SystemExit)`.** Minimal diff, zero CLI behaviour change.
   Trade-off: repeats at 4+ sites (`line_edges.py:1091`, `line_edges.py:1197`, `judge_gpu.py:522`,
   `judge_gpu.py:766`), and the next guard written with plain `except Exception` re-opens the leak; it
   treats the symptom, not the library misuse.

Belt-and-braces (1 + 2 at the judge-gpu sites) is also viable; 1 alone is preferred because it removes
the class of failure instead of patching instances. Thresholds: none — no number is introduced or tuned.
What this will not handle: other `BaseException` subclasses (`KeyboardInterrupt` must keep propagating —
that is correct), models that define the attributes but crash inside `build()` (real exceptions, already
caught), and the CLI exit-code contract itself (preserved, not changed).

## 4. Tests

General rules, never one building/file/machine.

Known-good (must pass after the fix):

- All six `tests/test_detail_levels.py` tests pass with the template's `require_fit_pass` either `true`
  or `false` (rule: the detail-level tests hold whatever the shipped gate defaults say).
- `line_edges.audit_building` on a well-formed model returns a report and never raises.
- `judge_gpu.Loop._edge_overlay` on a building with a malformed model returns
  `{"overlay_ok": False, "infra": ...}` and logs; the reaudit row is recorded as infra, status unchanged.
- `pf_fit.py` / `line_edges.py` CLIs on a malformed model still exit non-zero printing
  "the model must define ..." (rule: the fix changes the exception type, not the CLI contract).

Known-bad (real failures, must fail on current main; each also goes in `tests/known_bad/`):

- A building folder whose `scripts/planefit/model.py` defines none of `NAMES/X0/LO/HI/build/pose`, with a
  `frames.json` present: `audit_building` must not raise — current main raises `SystemExit` (repro level 2).
- The same building through `Loop._edge_overlay`: must return the infra dict — current main raises
  `SystemExit` (repro level 3), which kills the judge-gpu thread (repro level 4).
- `test_runner_gate_check_is_level_aware`'s low-detail block on current main fails with
  `['fit: no outline-fit metrics.json (pf_fit.py) for this building']` (the recorded pytest output).

Reproducer used for (b) (generated input, no real data; kept in `/tmp` during diagnosis, rebuild from
here): build a temp tree `wiki/e01/scripts/planefit/model.py` containing `# model` and
`wiki/e01/frames.json` containing `{}`, then call, in order: `pflib.load_model(model_path)`,
`line_edges.audit_building(bdir, "warn")`, and `judge_gpu.Loop(cfg, fr.Queue(queue_path), None, None,
log=...).Loop._edge_overlay(bdir)` with `cfg = {"_wiki": ..., "_root": ..., "_logs": ..., "gate": {},
"judge_gpu": {"enabled": True, "url": "http://127.0.0.1:9/v1/chat/completions"}, "_workers": [{"qualities": ["sharp"]}]}`;
each call must show `SystemExit` escaping on current main. A fourth step runs the same raise inside a
`threading.Thread` to show the daemon-thread death.

Where the heavy runs go: none — both reproducers are offline Python; GitHub CI runs
`tests/test_detail_levels.py`, `tests/test_line_edges.py` and `tests/test_judge_gpu.py`. No Blender, no
GPU, no port 8082/9876/9877 involved.

## 5. Fix (chosen methods)

(a) Method 1: the fixture writes a passing outline-fit result. `tests/test_detail_levels.py` `scene()` writes
`work/planefit/b01/metrics.json` (where pf_fit writes it by default; three frames, each `"pass": true`, the
format `stage_sessions.fit_result` reads). The template and the gate are unchanged. The low-detail block now
also asserts `checks["fit_pass"]` is `True` when the template has `require_fit_pass` on and `None` when it is
off, so a skipped check cannot pass the test by accident. Method 2 was not taken because it would stop the test
from covering the template's real gate options.

Why GitHub CI stayed green: in the `compile, lint, gate` job, `examples/synthetic_scene/run_example.py` runs
before `tests/test_detail_levels.py` and runs pf_fit with `--out-dir <example>/scene/work/planefit/b01`
(`run_example.py:92-96`). `scene()` copies the example with that file inside, so the test passed only
because of step order (CI run 128 on `5197a4c`, before this fix, was green). On a fresh checkout or under
pytest alone it fails as section 1 shows. The fixture now writes its own file over the same path, so the
order no longer matters.

(b) Method 1: `pflib.load_model` raises `pflib.ModelError(ValueError)` with the same message. The three
scripts that call it from `main` (`pf_fit.py`, `pf_critic.py`, `photo_index.py`) catch `ModelError` at the
`__main__` entry and call `sys.exit(str(exc))`, so the message and exit status 1 are unchanged.
`line_edges.py` needs no translation: `audit_building` already catches it. `photo_tag.py` calls it as
a library and gets a normal exception. The guards were not widened (method 2).

Correction to section 4: the note expected `judge_gpu.Loop._edge_overlay` to return an `infra` dict for a
malformed model. In fact `audit_building`'s own guard (`line_edges.py`, `except Exception` around
`load_model`) catches the error first and returns a missing-overlay report, so `_edge_overlay` returns that
report and the re-audit records `no edge overlay` (judge_fail, the row goes back for repair). That is the
existing path for every model that fails to load (an import error, a bad params file), and this fix keeps it.
Whether a model that cannot load should count as infra instead was a policy question; the owner decided it
on 2026-12-15: it is an `infra_error` everywhere ([model-load-infra-error.md](model-load-infra-error.md)).

Tests: `tests/test_line_edges.py` `test_malformed_model_is_caught_by_the_guards` (known-bad: on the old code
steps 1-4 fail because `SystemExit` escapes, and the thread ends without a result): load_model raises a
`ValueError`, `audit_building` and `apply_to_report` report a missing overlay, `_edge_overlay` on a thread
returns a result, and `pf_critic.py` on the model exits 1 printing "must define NAMES" without a traceback.
`tests/test_detail_levels.py` covers (a). Not run on this PC; GitHub CI is the check (runs 128 and 129 on
`merge-overnight`). The fresh-tree re-run is section 6.

## 6. Run on Ubuntu
```bash
REPO=${REPO:-$HOME/360-to-mesh-skills}   # your clone of this repository
BLENDER=${BLENDER:-$HOME/blender/blender}
cd "$REPO" && git fetch origin
# a fresh tree: no example run first, so no work/planefit/b01/metrics.json is lying around
rm -rf "$HOME/dl-fresh" && git worktree prune && git worktree add -f "$HOME/dl-fresh" origin/main
cd "$HOME/dl-fresh"
python3.12 -m venv "$HOME/venv-dl" && . "$HOME/venv-dl/bin/activate"
pip install -q -r requirements.txt pytest
python tests/test_detail_levels.py 2>&1 | tee "$HOME/dl-script.txt"
python -m pytest tests/test_detail_levels.py -q 2>&1 | tee "$HOME/dl-pytest.txt"
python tests/test_line_edges.py 2>&1 | tee "$HOME/line-edges.txt"
python tests/test_gate_owned.py --blender "$BLENDER" 2>&1 | tee "$HOME/gate-owned-blender.txt"
# Pass: ALL PASSED in dl-script.txt, line-edges.txt and gate-owned-blender.txt; "6 passed" in dl-pytest.txt.
deactivate
cd "$REPO" && git worktree remove --force "$HOME/dl-fresh"
```
Send back: the four .txt files.
