# Known-bad cases

A known-bad case is a real failure, kept so that it can never pass again. Every real failure becomes one (see [AGENTS.md, Research first](../../AGENTS.md#research-first)).

What counts as real: something that went wrong in a CI run, a pipeline run or a finished building, such as a wrong report line, a colour that passed but the photos disagree, or a race that lost jobs. A case made up to exercise the code is a unit test, not a known-bad case.

## How to add one

1. Write down the failure in the research note of the fix (`docs/research/<topic>.md`, section 4), as a general rule: "a report must name the highest version on disk", not "b07's report said v9".
2. Keep the smallest input that still shows it. Prefer a generated input (a script that builds the folder, the mesh or the image) over a copy of real data. Never commit photos, scans, personal paths, place names or hostnames.
3. Add it to the test that guards that rule, with an assertion that it **fails** the check. Name the case after the rule it breaks, and link the research note in a comment.
4. Show that the old code fails the case and the fixed code catches it. Heavy runs (Blender, simulations, the pipeline) go in `HANDOFF.md` under "Run on Ubuntu" as ready-to-paste bash with the pass rule; GitHub CI runs the rest.

## Rules

- A known-bad case is never deleted or relaxed to make CI green. If the rule itself was wrong, say so in the research note and replace the case with a better one.
- A threshold is never tuned until a known-bad case fails. It comes from a cited source or from the full test set, known-good and known-bad together.
- One case per failure mode, not per building.
- Inputs that need large or private data stay out of the repository: describe how to rebuild them in the research note.

## Index

One row per known-bad case: the rule it breaks, its research note and the test that holds it.

| Rule broken | Research note | Test |
|---|---|---|
| A roof that meets its support at one triangle, and sits above it everywhere else, still fails the gap | [contact-by-construction.md](../../docs/research/contact-by-construction.md) | `tests/test_support.py` `test_float_pattern`, `test_example_profile` |
| A wall or post whose base is above the terrain fails, including when one corner touches the ground | [contact-by-construction.md](../../docs/research/contact-by-construction.md) | `tests/test_support.py` `test_float_pattern`, `test_terrain_seat` |
| Roof or wall structure in the photos that the model silhouette does not cover fails | [contact-by-construction.md](../../docs/research/contact-by-construction.md) | `tests/test_support.py` `test_cover_and_near` |
| A detail with evidence in fewer than two photos fails when evidence is on | [contact-by-construction.md](../../docs/research/contact-by-construction.md) | `tests/test_support.py` `test_evidence` |
| An open front (scout type `opening`, not a door) that the model fills in two photos fails | [contact-by-construction.md](../../docs/research/contact-by-construction.md) | `tests/test_support.py` `test_evidence` |
| A sign seen in fewer than 3 frames is not a clean measure | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_sign_two_frames` |
| Three frames whose cameras all lie within 2 m do not place a sign | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_sign_cameras_too_close` |
| A sign with no vote share is not a clean measure | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_sign_missing_share` |
| A CC-BY-SA sign face is rejected | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_sign_cc_by_sa_rejected` |
| A bollard with no frames is not placed | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_bollard_without_frames` |
| A bench with no frames is not placed | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_bench_without_frames` |
| A constant kerb is not a kerb ramp | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_constant_kerb_is_not_a_ramp` |
| A flat cloud with no kerb step is not a kerb ramp | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_flat_cloud_is_not_a_ramp` |
| Views that share a file basename (the 12 views of one panorama) must not collapse into one frame: a repeated frame name raises in `frame.load_frames`, and `--link none` with shared basenames is refused | [pano-downstream.md](../../docs/research/pano-downstream.md) | `tests/test_sparse_to_frames.py` `test_known_bad` |
| A wall whose base is 0.20 m above its support fails the gap check | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_wall_gap_above_support` |
| A wall 4 m high is not a low wall | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_wall_taller_than_a_low_wall` |
| A wall with one face keeps a null thickness | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_wall_one_face` |
| 0.20 m of clear air between a seated bollard and a seated bench is not a support gap | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_horizontal_separation_is_not_a_support_gap` |
| The re-audit finds the outline-fit model where pf_fit writes it (`work/planefit/<ID>`, case-insensitive), never skips a building that has one | [outline-model-lookup](../../docs/research/outline-model-lookup.md) | [test_line_edges.py](../test_line_edges.py) `test_model_found_in_work_planefit` |
| A malformed outline-fit model (`model.py` defining none of NAMES/X0/LO/HI/build/pose) is caught by every `except Exception` guard and never ends the judge-gpu thread | [detail-levels-systemexit](../../docs/research/detail-levels-systemexit.md) | [test_line_edges.py](../test_line_edges.py) `test_malformed_model_is_caught_by_the_guards` |
| The detail-level gate test holds whatever the template's `require_fit_pass` says | [detail-levels-systemexit](../../docs/research/detail-levels-systemexit.md) | [test_detail_levels.py](../test_detail_levels.py) `test_runner_gate_check_is_level_aware` |
| A model that does not load (outline-fit model or the judge's own) never changes a building's status: the re-audit records INFRA_ERROR and keeps DONE | [model-load-infra-error](../../docs/research/model-load-infra-error.md) | [test_line_edges.py](../test_line_edges.py) `test_model_load_failure_never_changes_status` |
| A gate that could not run because a model did not load is not a build failure: no repair, no FAILURE.md, status kept, no pass-2 rebuild | [model-load-infra-error](../../docs/research/model-load-infra-error.md) | [test_repair_loop.py](../test_repair_loop.py) `test_model_load_failure_is_not_a_build_failure` |
| A stage check that could not run because a model did not load opens no repair session | [model-load-infra-error](../../docs/research/model-load-infra-error.md) | [test_stage_sessions.py](../test_stage_sessions.py) `test_model_load_failure_stops_the_stage_without_repair` |
| A judge server still loading its model (HTTP 503 "Loading model") is INFRA_ERROR, not a frame FAIL | [model-load-infra-error](../../docs/research/model-load-infra-error.md) | [test_visual_judge.py](../test_visual_judge.py) `test_judge_model_not_loaded_is_infra_error` |
| `install()` reports success when the save operators cannot be intercepted | [session-guard-fix](../../docs/research/session-guard-fix.md) | [test_gate_owned.py](../test_gate_owned.py) `test_install_fails_loudly_when_save_ops_stay_unwrapped` |
| An operator save of a scene that holds another id's objects writes the file | [session-guard-fix](../../docs/research/session-guard-fix.md) | [test_gate_owned.py](../test_gate_owned.py) `test_live_save_refused` and `test_guarded_ops_save_is_refused` |
| A `save_pre` raise leaves the new blend on disk | [session-guard-fix](../../docs/research/session-guard-fix.md) | [test_gate_owned.py](../test_gate_owned.py) `test_save_post_drops_a_foreign_blend_and_keeps_the_claimed_one` |
| The lowest vertex in a plan cell is the base, so a seated gable's ridge is a terrain gap | [support-contact-fix.md](../../docs/research/support-contact-fix.md) | `tests/test_support.py` `test_seated_gable_ridge_is_not_a_base_gap` |
| A part whose whole base sits 0.20 m above its support passes the gap check | [support-contact-fix.md](../../docs/research/support-contact-fix.md) | `tests/test_support.py` `test_base_clear_of_its_support` |
| A sparse model reported as aligned (COLMAP 3.9.1 `model_aligner` says "succeeded") whose camera centres are still in model units fails the georeference gate | [georef-sparse.md](../../docs/research/georef-sparse.md) | `tests/test_georef_sparse.py` `test_line_and_gate` |
| Frames spread from the first to the last video frame, read as one every D/n (count), must fail without time sync; a fast level flight shows it as a large horizontal and small vertical error (first real panorama-rig run) | [georef-sync.md](../../docs/research/georef-sync.md) | `tests/test_georef_sparse.py` `test_rig_sync` (`--sync off`), `test_sync_pure` |
| A `parts_lib` already loaded from another building's `wiki/<id>/scripts` is the module the next scene imports | [stage-budget-hygiene.md](../../docs/research/stage-budget-hygiene.md) | `tests/test_stage_budget.py` `test_stale_parts_lib_must_not_leak` |
| A pre-existing failing `metrics.json`, with a fresh mtime and no new stamp, fails the new attempt by its old frame names | [stage-budget-hygiene.md](../../docs/research/stage-budget-hygiene.md) | `tests/test_stage_budget.py` `test_stale_metrics_must_not_fail_by_old_names` |
| A PASS whose `model.py` is newer than the metrics stamp still passes the fit check | [stage-budget-hygiene.md](../../docs/research/stage-budget-hygiene.md) | `tests/test_stage_budget.py` `test_newer_outline_must_not_pass` |
| A stage starts when 276 s of the building budget is left | [stage-budget-hygiene.md](../../docs/research/stage-budget-hygiene.md) | `tests/test_stage_budget.py` `test_budget_is_the_measured_sum` |
| A cloud with no plane, sampled at about 0.35 pts/m² (a wave of amplitude 1.5 m), is not a roof | [sparse-card-density.md](../../docs/research/sparse-card-density.md) | `tests/test_structure_card.py` `test_sparse_wave_is_not_a_roof` |
| A coordinate list that starts with `-` is a value, not an argparse flag (the old parse exited 2) | [sparse-card-density.md](../../docs/research/sparse-card-density.md) | `tests/test_structure_card.py` `test_negative_box_is_a_value` |
| 300 views of one building make `line_edges` read every image and match every view pair in Python (36+ min at 100 % CPU) | [line-edges-view-budget.md](../../docs/research/line-edges-view-budget.md) | `tests/test_view_budget.py` `test_dense_scene_audits_24_views_in_seconds` |
| Two views from one camera centre (rig views of one panorama) are triangulated with F = 0 | [line-edges-view-budget.md](../../docs/research/line-edges-view-budget.md) | `tests/test_view_budget.py` `test_zero_baseline_pair_is_not_triangulated` |
| A cached 90-frame `frames_used.json` keeps 90 frames on a dense scene | [line-edges-view-budget.md](../../docs/research/line-edges-view-budget.md) | `tests/test_view_budget.py` `test_pf_fit_small_list_matches_old_selection_and_cache_is_capped` |
| A stage call cut at the 2400 s call cap with building time left ends the building as a timeout | [line-edges-view-budget.md](../../docs/research/line-edges-view-budget.md) | `tests/test_stage_budget.py` `test_stage_cap_with_building_time_left_is_checked_not_ended` |
| A fit that fails every frame, with the model 40 px too tall, gives a line with no numbers and no direction | [shell-fit-and-infill-support.md](../../docs/research/shell-fit-and-infill-support.md) | `tests/test_fit_diag.py` `test_known_bad_too_tall` |
| An empty photo-side silhouette (IoU 0 on every frame) reads as a wrong model | [shell-fit-and-infill-support.md](../../docs/research/shell-fit-and-infill-support.md) | `tests/test_fit_diag.py` `test_known_bad_empty_mask`; `examples/synthetic_scene/run_example.py` `eval_only_checks` |
| Edges on the photo lines with IoU failing are repaired by moving the model, not by checking the mask | [shell-fit-and-infill-support.md](../../docs/research/shell-fit-and-infill-support.md) | `tests/test_fit_diag.py` `test_known_bad_edges_pass_iou_fails` |
| A re-score with `pf_fit --eval-only` writes no `metrics.json`, and a `work/planefit/<ID>` folder in other letter case is not found: "no metrics written this attempt" | [shell-fit-and-infill-support.md](../../docs/research/shell-fit-and-infill-support.md) | `tests/test_fit_diag.py` `test_stage_line_and_lookup`; `run_example.py` `eval_only_checks` |
| A recessed opening pocket under the wall top reads as a gap to the roof (pocket head taken as the wall top) | [shell-fit-and-infill-support.md](../../docs/research/shell-fit-and-infill-support.md) | `tests/test_support.py` `test_opening_pockets_are_not_roof_gaps` |
| A support waiver on the walls drops them from the photo cover; one on a door frame or panel skips the two-photo rule | [shell-fit-and-infill-support.md](../../docs/research/shell-fit-and-infill-support.md) | `tests/test_support.py` `test_waiver_scope` |
| The gate's mesh line puts applied waivers before the FAIL, and the cut stage log loses the FAIL | [shell-fit-and-infill-support.md](../../docs/research/shell-fit-and-infill-support.md) | `tests/test_support.py` `test_gate_line_names_the_failure_first` |
| A frame 0.30 m out from its wall, or a panel hanging 0.20 m clear inside an opening, is supported | [shell-fit-and-infill-support.md](../../docs/research/shell-fit-and-infill-support.md) | `tests/test_support.py` `test_contact_graph_recessed_vs_floating` |
| A correct shell fails IoU (< 0.9) on a sparse cloud: the photo-side silhouette grows by a full splat radius on every side (too short + base above + too narrow at once) | [shell-fit-rootcause.md](../../docs/research/shell-fit-rootcause.md) | `tests/test_shell_fit_rootcause.py` `test_splat_growth` |
| A flat silhouette cut-off at centre ground + 0.3 m keeps the uphill ground ring on a sloped site | [shell-fit-rootcause.md](../../docs/research/shell-fit-rootcause.md) | `tests/test_shell_fit_rootcause.py` `test_slope_cut`, `test_summary_3d_first` |
| A wing missing from the model is invisible: the photo-side silhouette is cut to the model's own hull + 0.3 m | [shell-fit-rootcause.md](../../docs/research/shell-fit-rootcause.md) | `tests/test_shell_fit_rootcause.py` `test_card_selection_and_audit` |
| Pixel directions contradict between camera groups (top +72 / bottom -33 in one, top -13 / right -26 in another), so the repair session gets no direction | [shell-fit-rootcause.md](../../docs/research/shell-fit-rootcause.md) | `tests/test_shell_fit_rootcause.py` `test_summary_3d_first` |
| The outline model is typed by hand with other numbers or fewer volumes than the card the shell is built from; a card part with kit null is modelled from a guess | [shell-fit-rootcause.md](../../docs/research/shell-fit-rootcause.md) | `tests/test_shell_fit_rootcause.py` `test_card_model`; `run_example.py` `card_round_trip` |
