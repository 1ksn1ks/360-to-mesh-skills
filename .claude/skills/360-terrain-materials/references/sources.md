# sources.md — research for ground-material classification (licences; what was reused, what was not)

Searched 2026-12-14 for existing tools/papers that classify ground surfaces (grass, gravel, asphalt,
concrete, bare soil, paving) from photos or dense point colour, before building anything.
**Finding: no reusable off-the-shelf classifier exists for drone-only RGB dense clouds.** The benchmarks
below segment land cover or semantics, not game-ready material zones, and their licences bar reuse as
training data anyway (AGENTS.md forbids fine-tuning). So: a thin original numpy implementation, nothing
copied, algorithms and reference values cited below. "Verified" = fetched live on 2026-12-14.

## Reused (permissive)

| Source | Licence | What was reused |
|---|---|---|
| AmbientCG (ambientcg.com) | CC0 — verified live | reference ranges for per-class roughness/metallic (values only; no texture projected) |
| Poly Haven (polyhaven.com/license) | CC0 — verified live | same, second reference for the roughness table |
| `360-visual-qa/scripts/sample_materials.py` (this repo) | repo licence | the 5-photo rule itself: linear-light whole-area averages, clipped-pixel drop, px x cos score, median over N frames, MAD warning |
| `360-staged-modelling/scripts/color_mgmt.py` (this repo) | repo licence | sRGB -> linear transfer (`apply_measured_color`), QA view transform |
| `360-outline-fit/scripts/pflib.py` (this repo) | repo licence | `load_frames`, `proj` for the photo measurement |

## Cited, not reused (licence or fitness)

| Source | Licence / status | Why not reused |
|---|---|---|
| Semantic3D (Hackel et al. 2017, semantic3d.ethz.ch) | CC BY-NC-SA 3.0 — verified live | outdoor point-cloud semantic segmentation benchmark; NC-SA bars reuse as training data; classes are semantics, not material zones |
| DeepGlobe Land Cover (IVC 2018 challenge) | terms unverified — repo URL 404 on 2026-12-14 | satellite land-cover classes (water/road/vegetation…), not ground materials; training data either way |
| CSF cloth-simulation filter (Zhang et al. 2016) | MIT claimed, repo 404 on 2026-12-14 — unverified | ground *filtering*, already owned by `360-terrain/scripts/terrain_ground.py`; this skill consumes its output |
| PMF progressive morphological filter (Zhang & Whitman) | paper, algorithm public | same: filtering, not materials |
| Woebbecke et al. 1995, colour indices (ExG) | paper, algorithm public — unverified live | the ExG greenness test in the naming rules is the algorithm, cited not copied |
| Open3D | MIT (verified in `360-scene-classify/references/sources.md`) | no ground-material primitive; not needed |
| sRGB IEC 61966-2-1 | standard | the EOTF in `color_mgmt.py` and in `terrain_materials_classify.srgb_to_lab` |

## The naming rules (own heuristics, generic defaults)

k-means centroids are named by Lab statistics, not by a trained model: grass = `a* <= -6` and
ExG >= 0.04; asphalt = `L* <= 38`; soil = `b* >= 10` and texture >= 4; paving = `b* >= 8`;
concrete = `L* >= 55` and texture <= 10; gravel = texture >= 10. Overridable with `--rules`; a cluster
under `--min-share` of cells stays unclassified. Thresholds are defaults to calibrate per scene, and the
self-test pins them on synthetic ground truth.