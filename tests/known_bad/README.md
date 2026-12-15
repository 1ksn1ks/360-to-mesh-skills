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
| A sign seen in fewer than 3 frames is not a clean measure | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_sign_two_frames` |
| Three frames whose cameras all lie within 2 m do not place a sign | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_sign_cameras_too_close` |
| A sign with no vote share is not a clean measure | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_sign_missing_share` |
| A CC-BY-SA sign face is rejected | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_sign_cc_by_sa_rejected` |
| A bollard with no frames is not placed | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_bollard_without_frames` |
| A bench with no frames is not placed | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_bench_without_frames` |
| A constant kerb is not a kerb ramp | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_constant_kerb_is_not_a_ramp` |
| A flat cloud with no kerb step is not a kerb ramp | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_flat_cloud_is_not_a_ramp` |
| A wall whose base is 0.20 m above its support fails the gap check | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_wall_gap_above_support` |
| A wall 4 m high is not a low wall | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_wall_taller_than_a_low_wall` |
| A wall with one face keeps a null thickness | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_wall_one_face` |
| 0.20 m of clear air between a seated bollard and a seated bench is not a support gap | [street-measure.md](../../docs/research/street-measure.md) | `tests/test_street_measure.py` `test_horizontal_separation_is_not_a_support_gap` |
| Noise above a fixed residual limit must not silence the plane finder | [plane-detection-open3d.md](../../docs/research/plane-detection-open3d.md) B1 | `test_known_bad_noise_above_fixed_limit_finds_planes` |
| A level eave ring is never a flat volume | [plane-detection-open3d.md](../../docs/research/plane-detection-open3d.md) B2 | `test_hip_and_flat` |
| One slope split in two is never a third shed | [plane-detection-open3d.md](../../docs/research/plane-detection-open3d.md) B3 | `test_opposed_sheds_are_flagged` |
| The eave stays part of its slope | [plane-detection-open3d.md](../../docs/research/plane-detection-open3d.md) B4 | `test_gable_numbers` |
| A fixture built without its own generator raises TypeError | [plane-detection-rootcause.md](../../docs/research/plane-detection-rootcause.md) B5 | `test_known_bad_fixture_without_generator` |
| A symmetric fold is two sloped planes and one ridge, never a flat | [plane-detection-rootcause.md](../../docs/research/plane-detection-rootcause.md) B6 | `test_known_bad_fold_is_not_one_plane` |
| No plane is thinner than min_edge; a gable has one ridge; a hip has one ridge and four hips | [plane-detection-rootcause.md](../../docs/research/plane-detection-rootcause.md) B7 | `test_known_bad_no_ridge_strip` |
| A chimney lid of at most 1.5 m² stays a minor patch and the gable kit stays | [plane-detection-rootcause.md](../../docs/research/plane-detection-rootcause.md) B8 | `test_known_bad_chimney_is_not_a_part` |
| The re-audit finds the outline-fit model where pf_fit writes it (`work/planefit/<ID>`, case-insensitive), never skips a building that has one | [outline-model-lookup](../../docs/research/outline-model-lookup.md) | [test_line_edges.py](../test_line_edges.py) `test_model_found_in_work_planefit` |
| A malformed outline-fit model (`model.py` defining none of NAMES/X0/LO/HI/build/pose) is caught by every `except Exception` guard and never ends the judge-gpu thread | [detail-levels-systemexit](../../docs/research/detail-levels-systemexit.md) | [test_line_edges.py](../test_line_edges.py) `test_malformed_model_is_caught_by_the_guards` |
| The detail-level gate test holds whatever the template's `require_fit_pass` says | [detail-levels-systemexit](../../docs/research/detail-levels-systemexit.md) | [test_detail_levels.py](../test_detail_levels.py) `test_runner_gate_check_is_level_aware` |
