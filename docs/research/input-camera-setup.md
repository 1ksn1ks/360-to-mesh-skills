# Input camera setup: inspect the input before alignment

Status: implemented. `.claude/skills/360-scene-classify/scripts/inspect_input.py` (inspect_input, derive_colmap_flags, check_cameras) and `tests/test_inspect_input.py` (generated frames only) exist; the rule and pipeline step are in AGENTS.md, README.md and the skill guides. Local run of the test passed; GitHub CI is the check. The heavy alignment run stays with the operator.
Fix attempts: 0

## 1. Root cause

**What failed (measured, reported 2026-12-16).** A COLMAP 4 \`global_mapper\` (GLOMAP) alignment was run on 1502 cut drone frames, 1999x1999, with no EXIF, using the tool defaults: per-image \`SIMPLE_RADIAL\` cameras and \`exhaustive_matcher\`. It registered 1502/1502 images at 0.88 px mean reprojection error, but every image got its own focal length, ranging from 913 to 2055 px, and the scene came out with the same building about 7 times and a doubled ground sheet. A low reprojection error did not mean a correct model. An existing \`cameras.txt\` from another reconstruction tool showed the true camera: one shared \`PINHOLE\` with f = 577.245, cx = cy = 999.5, i.e. 120° field-of-view cuts. The fixed run used \`ImageReader.single_camera 1\`, \`ImageReader.camera_model PINHOLE\` with those params, \`sequential_matcher\` (overlap 10, quadratic_overlap 1, loop_detection 1), no rig flags (each frame is a separate drone position, checked from the poses file), and \`global_mapper\` with \`GlobalMapper.ba_refine_focal_length 0\`.

**Cause in the tools (read from COLMAP source at \`main\`, commit 3062d18, and the COLMAP docs).**
- \`feature_extractor\` default camera model is \`SIMPLE_RADIAL\` (\`doc/cli.rst\`: \`--ImageReader.camera_model arg (=SIMPLE_RADIAL)\`).
- Default camera sharing is AUTO (\`src/colmap/exe/feature.h\`): a camera is identified by EXIF Make, Model, Focal Length, Width and Height, and "If any of the tags is missing then a camera model is considered invalid and a new camera is created similar to the PER_IMAGE mode." Frames with no EXIF therefore each get their own camera, and bundle adjustment can give each one its own focal length.
- With no EXIF focal length and no \`camera_params\`, the start focal is \`default_focal_length_factor * max(width, height)\` with the factor 1.2 (\`src/colmap/controllers/image_reader.h\`), i.e. 2398.8 px for 1999 px frames, far from the true 577 px of a 120° cut.
- Focal length is refined by default: \`BundleAdjustmentOptions::refine_focal_length = true\` (\`src/colmap/estimators/bundle_adjustment.h\`), exposed as \`GlobalMapper.ba_refine_focal_length\`.
- The global mapper "depends on reasonably good focal length priors to perform well" (\`doc/cli.rst\`, \`global_mapper\`).
- \`sequential_matcher\` defaults: overlap 10, quadratic_overlap true, loop_detection false (\`src/colmap/controllers/pairing.h\`). Sequential matching needs file names in capture order (\`doc/tutorial.rst\`).
- By default each camera is its own rig with one image per frame (\`doc/rigs.rst\`), so rig flags are only right when several views were taken at the same position.

So a run left on defaults makes three silent choices that were wrong for this input: one camera per image, a \`SIMPLE_RADIAL\` start focal guessed from image size, and a free focal length. The reprojection error could not show it, because each image's own focal length can absorb the error.

**Cause in this repo (grep of all tracked files for \`feature_extractor\`, \`exhaustive_matcher\`, \`sequential_matcher\`, \`global_mapper\`, \`mapper\`, \`camera_model\`, \`SIMPLE_RADIAL\`, \`single_camera\`).** No script in the repo calls \`feature_extractor\`, any matcher or any mapper, so no code line sets a default. The gap is in the docs, which hand alignment to the user or agent without saying that the camera setup must come from the input:

| File:line | What it says | Gap |
|---|---|---|
| \`README.md:9\` | "You cut perspective frames and align them (COLMAP or GLOMAP, which you run yourself)." | No input check and no camera setup before alignment |
| \`README.md:24\` | COLMAP or GLOMAP "turn the flight into poses and a sparse point cloud"; names \`global_mapper\` | No camera setup |
| \`README.md:78\` | Alignment is done by the user; skills start from \`raw/frames.json\` and \`raw/reconstruction/\` | No input check |
| \`README.md:105\` | Pipeline diagram: "Drone 360 video and GPS" → "Frames and cloud" | No inspect step between them |
| \`README.md:115\` | "Frames and the cloud come from COLMAP or GLOMAP." | No inspect step |
| \`README.md:200\` | "Nothing in this repo extracts 360 frames or calls COLMAP/GLOMAP." | Alignment left to the user's own settings |
| \`SCHEMA.md:12\` | \`reconstruction/\`: COLMAP/GLOMAP poses and sparse cloud | No record of the camera setup used |
| \`SCHEMA.md:54\` | Ingest: "Reconstruct from the drone's own data" | No input check before reconstruction |
| \`.claude/skills/360-outline-fit/SKILL.md:43\` | "Poses and cloud: COLMAP or GLOMAP alignment → GPS-scaled sparse point cloud" | No camera setup |
| \`.claude/skills/360-outline-fit/SKILL.md:45\` | "360 (equirectangular) footage: cut perspective frames first" | Does not say the cut FOV must be carried into the alignment |
| \`.claude/skills/360-interior/SKILL.md:109\` | Suggests undistorting 360 frames into pinhole views as a rig | Rig only when views share a position; no check |
| \`.claude/skills/360-scene-classify/references/sources.md:32\` | Notes COLMAP \`panorama_sfm.py\` virtual pinhole rig | Reference only |
| \`docs/SETTINGS_AND_EXPERIMENTS_LOG.md:161\` | Row 106: input cloud is the GPS-scaled sparse GLOMAP cloud | No camera setup recorded |

Grep hits for \`.claude/skills/360-build-factory/scripts/facade_grid.py:5\`, \`frame.py\`, \`pflib.py\`, \`support.py\`, \`render_cams.py\` and the terrain self-test only describe pinhole projection maths; they do not run alignment.

## 2. Prior art

Licences were read from each project's own LICENSE / COPYING file on 2026-12-16. No code is copied from any of them.

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| COLMAP 4 | https://github.com/colmap/colmap (\`doc/cli.rst\`, \`doc/faq.rst\`, \`doc/tutorial.rst\`, \`doc/rigs.rst\`, \`src/colmap/exe/feature.h\`, \`src/colmap/controllers/image_reader.h\`, \`src/colmap/controllers/pairing.h\`) | BSD-3-Clause (\`LICENSE\`: "The COLMAP library is licensed under the new BSD license", three-clause text) | \`ImageReader.camera_model\`, \`single_camera\`, \`single_camera_per_folder\`, \`single_camera_per_image\`, \`camera_params\`; AUTO falls back to one camera per image when EXIF is missing; camera \`source\` is USER / GUESS / EXIF (\`src/colmap/scene/camera.h\`); known calibration is given with \`single_camera 1\` + \`camera_params\`; sequential matching for ordered frames with vocab-tree loop detection; rigs via \`rig_configurator\`; global mapper needs good focal priors | The flags themselves, and the fact that its defaults are wrong for EXIF-less cuts; code copied: no |
| COLMAP panorama example (\`python/examples/panorama_sfm.py\`, \`python/pycolmap/panorama.py\`) | https://github.com/colmap/colmap/blob/main/python/examples/panorama_sfm.py | BSD-3-Clause (same \`LICENSE\`) | Renders virtual pinhole views from 360° panoramas with known intrinsics \`focal = image_width / (2 * tan(hfov/2))\`, extracts with those \`camera_params\`, and applies a rig config because the views of one panorama share a position | Cutter-known intrinsics as the best focal source, the FOV→focal formula, and "rig only when views share a position"; code copied: no |
| nerfstudio \`ns-process-data\` | https://github.com/nerfstudio-project/nerfstudio (\`nerfstudio/process_data/colmap_utils.py\`, \`video_to_nerfstudio_dataset.py\`, \`equirect_utils.py\`) | Apache-2.0 (\`LICENSE\`) | Always runs \`--ImageReader.single_camera 1\`; video input defaults to \`sequential\` matching, image input to \`vocab_tree\`; equirectangular input is cut into perspective views at a fixed 120° FOV (8 or 14 per panorama) | One shared camera for one capture device; matching chosen from input type (ordered video vs unordered images); code copied: no |
| Meshroom / AliceVision CameraInit | https://github.com/alicevision/Meshroom, https://github.com/alicevision/AliceVision (\`src/software/pipeline/main_cameraInit.cpp\`, \`src/aliceVision/cameraInit/focal/FocalSources.cpp\`, \`serial/SerialSources.cpp\`) | MPL-2.0 (\`COPYING.md\`: "Meshroom is licensed under the MPL2 license"; AliceVision the same) | Resolves each view's focal from sources in order (user value, EXIF + sensor database, user FOV with \`focal = 0.5 / tan(fov/2) * sensor width\`), records the origin of each value, and when there is no serial number chooses a grouping fallback: GLOBAL, FOLDER or IMAGE | Ordered focal sources with a recorded origin, and an explicit grouping choice when metadata is missing instead of a silent default; code copied: no |
| OpenSfM | https://github.com/mapillary/OpenSfM (\`opensfm/exif.py\`, \`opensfm/dataset.py\`, \`opensfm/config.py\`) | BSD-2-Clause (\`LICENSE\`) | Builds a camera id from make, model, width, height, projection type and focal ratio; \`camera_models_overrides.json\` replaces the camera model per camera id; with no EXIF focal it uses \`default_focal_prior\` 0.85 | Grouping by camera id, and a per-camera override file as a place to declare known intrinsics; the default focal prior is what we avoid as a silent guess; code copied: no |
| Pillow (EXIF reading) | https://github.com/python-pillow/Pillow | MIT-CMU (\`LICENSE\`: "Pillow is licensed under the open source MIT-CMU License") | \`Image.open(p).getexif()\` reads EXIF; image size from \`Image.size\`. Already in \`requirements.txt\` | Reading size and EXIF; code copied: no |
| ExifTool | https://github.com/exiftool/exiftool | Perl Artistic License or GPL, same terms as Perl (\`README\`, "Copyright and License") | Reads EXIF and maker notes from images and video | Optional cross-check of EXIF; not required; code copied: no |

**Reinventing check.** Image size and EXIF are read with Pillow (already a dependency) or ExifTool. Camera model, sharing, matching and focal refinement are set with COLMAP's own \`ImageReader\`, matcher and \`GlobalMapper\` options. The only new code is thin glue that inspects the input, records where each value came from, and writes the COLMAP flags; no new feature extraction, matching or calibration.

## 3. Method

**Rule.** Before any alignment or modelling step, the pipeline inspects the input the user gave and sets the camera setup from it. It never runs alignment on COLMAP defaults.

**Step: inspect input.** Write \`raw/input_profile.json\` with:

| Field | How it is found |
|---|---|
| \`image_width\`, \`image_height\`, \`sizes_uniform\` | Pillow \`Image.size\` on every frame (or a sample plus a check that all match) |
| \`exif_present\` | Pillow \`getexif()\` non-empty on the frames; record which of Make, Model, FocalLength, FocalLengthIn35mmFilm exist |
| \`view_type\` | \`equirect_360\`, \`cut_perspective\`, \`perspective_photo\` or \`fisheye\`: from cutter metadata, else from the 2:1 aspect ratio of equirectangular frames, else declared by the user |
| \`fov_deg\` / \`focal_px\`, \`principal_point\`, \`focal_source\` | In priority order: (1) cutter metadata (manifest / rig config written by the cutter), (2) EXIF focal length with sensor size, (3) a known-tool export such as an existing \`cameras.txt\`, (4) asked / declared by the user. If none gives a value, stop and ask. Never a silent guess. Focal from FOV: \`f = (W/2) / tan(FOV/2)\` |
| \`camera_sharing\` | \`single\` when all frames come from one physical camera with the same settings (same size, same cut FOV); \`per_folder\` when each sub-folder is one camera; \`per_image\` only when declared |
| \`rig\` | \`rig\` when several views are taken at the same position (e.g. several cuts of one panorama, checked from the cutter's rig config or the poses file), else \`single_per_position\` |
| \`ordering\` | \`sequential\` when file names follow capture order (video frames), else \`unordered\` |
| \`colmap_flags\` | The flags derived below, so the alignment command is reproducible from the profile |

**Derived COLMAP flags.**
- \`feature_extractor\`: \`--ImageReader.camera_model\` = \`PINHOLE\` for rectilinear cuts and undistorted views (COLMAP FAQ: PINHOLE "if your images have negligible lens distortion (e.g., already undistorted images)"), the declared model otherwise; \`--ImageReader.camera_params\` from the known focal and principal point (cx = W/2, cy = H/2 unless a source says otherwise); \`--ImageReader.single_camera 1\` for \`camera_sharing = single\`, \`single_camera_per_folder 1\` for \`per_folder\`.
- Matcher: \`sequential_matcher --SequentialMatching.overlap 10 --SequentialMatching.quadratic_overlap 1 --SequentialMatching.loop_detection 1\` for \`ordering = sequential\` (overlap 10 and quadratic overlap are COLMAP defaults; loop detection is off by default and is turned on so revisits of the same place are matched); \`exhaustive_matcher\` only for small unordered sets, \`vocab_tree_matcher\` for large unordered sets (COLMAP tutorial).
- Rigs: rig config only for \`rig\`; none for \`single_per_position\`.
- \`global_mapper\`: \`--GlobalMapper.ba_refine_focal_length 0\` when the focal comes from cutter metadata, a known-tool export or a declared FOV. When the focal comes only from EXIF, refinement may stay on, recorded in the profile.

**Why this beats the alternatives.** Leaving defaults is the known-bad case. Running \`view_graph_calibrator\` (COLMAP's advice when no reliable intrinsics exist) or a learned single-view calibration estimates the focal from the images, which is less reliable than a focal the cutter already knows, and learned models may carry weight licences. Using the known value and fixing it is simpler and exact.

**Thresholds.**
- Focal drift when the focal is fixed (\`ba_refine_focal_length 0\`): the output focal must equal the input focal within the precision the model is written with. This is not a tuned number: with refinement off the value cannot change except by text rounding.
- One physical camera, many focals: when \`camera_sharing = single\`, the reconstruction must contain exactly one camera (or all cameras with the same parameters). COLMAP's own sharing modes define this, so no numeric tolerance is introduced.
- Registration count and reprojection error are reported but never used alone as a pass: the known-bad run had 1502/1502 registered at 0.88 px.

**What it will not handle.**
- Fisheye or dual-fisheye input that has not been cut to perspective views: it records the view type and asks for the model; it does not calibrate.
- Zoom changes or mixed cameras in one folder: it can only flag mixed sizes or mixed EXIF; grouping then needs a declaration.
- Deciding whether file names follow capture order when names carry no numbers: it asks.
- Judging the geometry of the result beyond the camera checks (duplicated structures need a separate check).

## 4. Tests

Known-good (must pass):
- 1502 cut frames, 1999x1999, no EXIF, 120° cuts, one view per drone position, ordered file names, with an existing \`cameras.txt\` giving one shared PINHOLE f = 577.245, cx = cy = 999.5: the profile records \`cut_perspective\`, \`focal_source = known_tool_export\` (or \`cutter_metadata\`), \`single\`, \`single_per_position\`, \`sequential\`, \`exif_present = false\`, and derives \`single_camera 1\`, \`PINHOLE\`, those params, \`sequential_matcher\` with loop detection, no rig, \`GlobalMapper.ba_refine_focal_length 0\`. The resulting model has one camera whose focal equals 577.245, and each building appears once.
- Frames with EXIF focal length and sensor size: the profile takes the focal from EXIF and records that source.
- Equirectangular input: the profile says \`equirect_360\` and asks for cutting before alignment.
- Several cuts of one panorama: the profile says \`rig\`.

Known-bad (real failures, must fail; each one also goes in \`tests/known_bad/\`):
- The default run above: EXIF-less cut frames aligned with per-image \`SIMPLE_RADIAL\` and \`exhaustive_matcher\`, registered 1502/1502 at 0.88 px, per-image focals from 913 to 2055, the same building about 7 times, doubled ground sheet. The camera check must fail it even though registration and reprojection error look good.
- A reconstruction in which one physical camera (\`camera_sharing = single\`) ends up with more than one camera or many different focal lengths.
- A reconstruction whose focal moved away from the known value while \`ba_refine_focal_length\` was 0.
- A profile whose focal has no source (no cutter metadata, no EXIF, no known-tool export, nothing declared): alignment must not start.

Where the heavy runs go: \`HANDOFF.md\`, "Run on Ubuntu", with the pass rule.

Tests (\`tests/test_inspect_input.py\`, generated frames only): known-good — \`test_known_good_cut_frames_with_cameras_export\`, \`test_known_good_exif_focal\`, \`test_known_good_equirect_asks_for_cutting\`, \`test_known_good_rig_and_cutter_focal\`, \`test_declared_fov_and_focal\`; known-bad — \`test_known_bad_default_run_fails_camera_check\` (the default run and the many-cameras case), \`test_known_bad_moved_focal_fails\`, \`test_known_bad_missing_focal_asks\`; plus \`test_sharing_detection_and_mixed_sizes\`, \`test_ordering_asks_when_names_carry_no_order\`, \`test_cameras_bin_and_images_bin_readers\`, \`test_derive_flags_matcher_and_refine\`, \`test_cli_check_exit_codes\`.

## Implementation tasks

For a later coding agent. Push this note first if it changes; do not tune thresholds.

1. Add \`.claude/skills/360-scene-classify/scripts/inspect_input.py\` (or a new small skill folder if that one does not fit): \`inspect_input(frames_dir, cutter_dir=None, known_cameras=None, declared=None) -> dict\` reads image sizes with Pillow, checks EXIF with \`Image.getexif()\`, detects view type, resolves focal in the order cutter metadata > EXIF > known-tool export (\`cameras.txt\`) > declared, detects rig vs single position and file-name ordering, and writes \`raw/input_profile.json\`. Missing focal source: exit non-zero with a message asking for the value; never fill a guess.
2. Add \`derive_colmap_flags(profile) -> dict\` in the same file, returning the \`feature_extractor\`, matcher and \`global_mapper\` flags from section 3, and store them in the profile as \`colmap_flags\`.
3. Add \`check_cameras(model_dir, profile) -> report\`: reads \`cameras.bin\`/\`cameras.txt\` (COLMAP text or binary; pycolmap if installed, else a small stdlib reader), fails when \`camera_sharing = single\` and the model has more than one distinct set of intrinsics, and fails when the focal was fixed and differs from the profile focal beyond written precision. Print registered count and reprojection error as information only.
4. Tests in \`tests/test_inspect_input.py\`: generated frames (small blank JPEGs) with and without EXIF, a generated cutter \`manifest.json\` / \`rig_config.json\`, a generated \`cameras.txt\`; known-good cases from section 4 pass; known-bad cases fail: default-style output with per-image focals 913..2055 for one physical camera, a moved focal with refinement off, and a missing focal source. Add the known-bad rows to \`tests/known_bad/README.md\`.
5. Optional: document the profile in \`SCHEMA.md\` under \`raw/\`.
