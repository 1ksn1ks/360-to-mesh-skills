# A model that does not load is an infra_error, never a building verdict

Copy of [TEMPLATE.md](TEMPLATE.md). Owner decision, 2026-12-15: a model that fails to load is an infrastructure
problem, not a judge fail. Log it as status `infra_error` with the reason, leave the building's status unchanged,
do not send it to repair, retry next run. This applies to every model-load failure, not only the re-audit.

Status: implemented (settings log row 97)
Fix attempts: 1

## 1. Root cause

"Model" here means either of the two models a check loads before it can judge a building:

- the building's outline-fit model (`model.py`, its `params.json` and the camera file), loaded by
  `pflib.load_model` inside `line_edges.audit_building`;
- the visual judge's own model behind its OpenAI-compatible endpoint (no server, or a server that answers that
  its model is not loaded).

Each had a path where the failure became a verdict on the building (line numbers at `000f79f`):

1. **Re-audit demotion.** `line_edges.py:1119` catches the load error and returns the same report as a view
   with no overlay. `judge_gpu.py:587` (`if not edge.get("overlay_ok"):`) then records `judge_fail`
   "no edge overlay", and `_mark_queue` sets a DONE row to `NEEDS_REVIEW reaudit`, which `--pass2` rebuilds.
   This was left open in `detail-levels-systemexit.md` section 5.
2. **Gate, then repair.** `line_edges.apply_to_report` (`:1226`) turns the same report into a `missing` line,
   so the factory gate fails. `factory_runner.py:1450` hands the failed gate to `repair_loop.record`: a
   FAILURE.md, an attempt counted, and in the end `NEEDS_REVIEW gate-miss` or `needs-human`.
3. **Per-stage sessions.** `stage_sessions.py:232` treats every check that is not ok as a stage failure and
   opens a repair session with it.
4. **Pass 2.** `factory_runner.py:803`: a DONE row whose gate now fails becomes a pass-2 rebuild candidate.
5. **Judge model not loaded.** `visual_judge.py:234`, `:272` and `:160` turn every non-2xx answer into
   `RuntimeError("HTTP <code> ...")`. The frame is then a "judge error" FAIL and the gate fails
   (`visual_judge.py:449`), so the building goes to repair. llama.cpp answers 503 "Loading model" for every
   request while its model loads, so a judge restarted during a run failed every building it saw. Only a
   refused connection was `Unreachable`, and in the gate that also failed the building.

Measured: the code paths above. Not measured: how often each happened on a real run (no factory log was read).

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| llama.cpp server | https://github.com/ggml-org/llama.cpp (`tools/server/server-http.cpp:404-410`) | MIT ("MIT License, Copyright (c) 2023-2026 The ggml authors") | While the model loads, every endpoint answers HTTP 503 `{"message": "Loading model", "type": "unavailable_error"}`; `ERROR_TYPE_UNAVAILABLE` maps to 503 (`server-common.cpp:128-131`) | 503 means "model not loaded", not "the judge said FAIL". Code copied: no |
| vLLM OpenAI server | https://github.com/vllm-project/vllm (`vllm/entrypoints/serve/engine/serving.py:81-85`) | Apache-2.0 (LICENSE) | A request for a model the server does not serve gets 404 NOT_FOUND "The model `x` does not exist." | 404 from the judge endpoint = the judge model is not available. Code copied: no |
| RFC 9110, HTTP Semantics, section 15.6.4 (and 15.6.3, 15.6.5) | https://www.rfc-editor.org/rfc/rfc9110#section-15.6.4 | IETF Trust (document text; no code) | 503: "the server is currently unable to handle the request due to a temporary overload or scheduled maintenance, which will likely be alleviated after some delay"; 502/504: a gateway got no valid or timely answer upstream | These codes are temporary and say nothing about the request, so retry later. 500 is not in the set: a loaded model that crashed on this request is an answer about the request |
| pytest | https://github.com/pytest-dev/pytest | MIT (LICENSE) | Reports an exception in fixture setup as an *error*, apart from a *failed* test | The rule: a check that could not run is not a failed check. Code copied: no |

## 3. Method

- One status, `infra_error`, with a reason string, for any model that does not load:
  - `line_edges.audit_building`: a load error (model, params or cameras) returns `infra_error: <reason>`.
    `apply_to_report` adds it to the gate report's `infra_errors`, leaves `checks.line_edges` at None, and
    the gate cannot pass.
  - `visual_judge`: HTTP 404, 502, 503 and 504 raise `ModelUnavailable` (a subclass of `Unreachable`), like
    a refused connection. `judge_sheets` stops at the first one and sets `infra_error`, and `apply_to_report`
    (block mode) adds it to `infra_errors`. The re-audit's walk judge does the same.
- Every consumer keeps the status and never repairs:
  - **Re-audit**: verdict `infra_error`, logged in `reaudit_report.json` and `reaudit_queue.md` with the
    reason. `_mark_queue` never acts on it. The building is not re-audited again this run. A real judge FAIL
    in the other judged set still counts.
  - **Factory build**: `gate_infra(rep)` non-empty -> `infra_back`. No failure note, no `repair_loop.record`,
    the row's old status is written back, the reason goes to `<logs>/infra_errors.jsonl`
    (`"status": "infra_error"`), and the worker keeps the row in its skip set until the next run.
  - **Stages**: a check returns ok None for an infra_error. `run_building` stops with status `infra_error`,
    with no repair session and no attempt counted, and the factory calls `infra_back`.
  - **Pass 2**: an infra_error gate is logged and is not a rebuild reason.
  - **CLIs**: `artifact_gate.py` prints `INFRA_ERROR:` lines and `result: INFRA_ERROR`; `line_edges.py`
    prints the reason. The exit code stays 1 (the gate did not pass).
- Why this beats the alternatives: widening "infra" to every judge error would also hide a broken reply from a
  loaded model, which the re-audit already treats as `infra` and the gate as a frame failure (out of scope
  here). Retrying inside the same run would spin on a server that is still loading.
- Thresholds: none. The HTTP code set comes from RFC 9110 and the two servers above.
- Not handled: a model that loads and then times out (`no answer within`) stays a frame failure in the gate,
  because a slow answer is not a load failure. The builder's own LLM server going down already has its own
  path (`llm_down`, `give_back`) with the same effect: row status unchanged.

## 4. Tests

Known-good (must pass):
- A gate failure with a real verdict (judge FAIL) still writes FAILURE.md and is still a pass-2 candidate.
- A 500 from a loaded judge model stays a frame failure ("judge error: HTTP 500").
- A judge FAIL in one judged set plus an infra_error in the other is still `judge_fail`.

Known-bad (real failures, must never change a building's status):
- A building whose outline-fit model does not load: the re-audit records INFRA_ERROR with the reason, the DONE
  row stays DONE, and no second re-audit runs that run (`tests/test_line_edges.py`
  `test_model_load_failure_never_changes_status`).
- The same failure in the factory gate: no repair attempt, no FAILURE.md, the queue row keeps its status, the
  infra_error is logged with the reason, and pass 2 does not take the row (`tests/test_repair_loop.py`
  `test_model_load_failure_is_not_a_build_failure`).
- The same failure in a stage check: the stage stops with no repair session and no attempt counted
  (`tests/test_stage_sessions.py` `test_model_load_failure_stops_the_stage_without_repair`).
- A judge server answering 503 "Loading model": one request, INFRA_ERROR, not a frame FAIL
  (`tests/test_visual_judge.py` `test_judge_model_not_loaded_is_infra_error`). An unreachable judge also
  prints INFRA_ERROR (`test_unreachable_endpoint`).

Not run on this PC. GitHub CI is the check.
