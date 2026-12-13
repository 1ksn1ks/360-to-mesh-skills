# b01 HANDOFF

## 1. Current version .blend

wiki/b01/b01_v3.blend (v1 shell, v2 infill, v3 roof; collection B01)

## 2. Script rebuild order

examples/synthetic_scene/make_scene.py builds v1 -> v2 -> v3 and the photos; run_example.py renders the QA set.

## 3. Locked parameters

- outline (pf_fit.py, all 3 frames PASS, worst edge 1.00 px, min IoU 0.966): yaw -0.036, ox 9.997, oy 5.011, hu 3.993, hv 2.505, ze 3.007, zr 4.610, ov 0.293, og 0.293, rt 0.149
- ov (eave overhang) pinned 0.30 m and rt (roof slab) pinned 0.15 m: measured in qa/section_b01.jpg; the photos barely show the eave line, and the free fit drifted ov to 0.45 m (fit log)
- local ground z = -0.000 m (ground.py: densest height per 2 m cell, robust plane, MAD 0.032)
- exact-camera render accuracy: 0.51 px (max box error over 3 photos)

## 4. Exact next step

None: b01 is DONE (artifact_gate.py exit 0). To try the pipeline on it, delete b01_v2/v3 and rebuild from the photos with the skills.

## 5. QA image list

- qa/closeup_door_v3.jpg
- qa/closeup_gable_e_v3.jpg
- qa/closeup_win_e_v3.jpg
- qa/closeup_win_s1_v3.jpg
- qa/fit_critic_1.jpg
- qa/fit_f0001_fit.jpg
- qa/fit_f0002_fit.jpg
- qa/fit_f0003_fit.jpg
- qa/grid_east_f0001.jpg
- qa/grid_south_f0001.jpg
- qa/grid_west_f0002.jpg
- qa/sbs_f0001_v3.jpg
- qa/sbs_f0002_v3.jpg
- qa/sbs_f0003_v3.jpg
- qa/section_b01.jpg
- qa/walk_sheet_v3.jpg
