# b01 HANDOFF

## 1. Current version .blend

wiki/b01/b01_v3.blend (v1 shell, v2 infill, v3 roof; collection B01)

## 2. Script rebuild order

examples/synthetic_scene/make_scene.py builds v1 -> v2 -> v3 and the photos; run_example.py renders the QA set.

## 3. Locked parameters

- footprint 8.0 x 5.0 m, eave 3.0 m, ridge 4.6 m, overhang 0.30 m, roof slab 0.15 m: locked = ground truth of the synthetic scene
- local ground z = -0.00 m (densest z bin of the point cloud), point-cloud top 4.73 m
- exact-camera render accuracy: 0.51 px (max box error over 3 photos)

## 4. Exact next step

None: b01 is DONE (artifact_gate.py exit 0). To try the pipeline on it, delete b01_v2/v3 and rebuild from the photos with the skills.

## 5. QA image list

- qa/closeup_door_v3.jpg
- qa/closeup_gable_e_v3.jpg
- qa/closeup_win_e_v3.jpg
- qa/closeup_win_s1_v3.jpg
- qa/fit_f0001.jpg
- qa/fit_f0002.jpg
- qa/fit_f0003.jpg
- qa/grid_east_f0001.jpg
- qa/grid_south_f0001.jpg
- qa/grid_west_f0002.jpg
- qa/sbs_f0001_v3.jpg
- qa/sbs_f0002_v3.jpg
- qa/sbs_f0003_v3.jpg
- qa/section_cross_x.jpg
- qa/section_plan.jpg
- qa/walk_sheet_v3.jpg
