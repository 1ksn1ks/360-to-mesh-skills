# Settings and experiments log

> **Rule: every settings change or experiment must append an entry here.** Record the date, what was tried, the result, the decision (kept / dropped / pending) and the reason. Update the "Current settings" table when a setting changes. Keep every entry generic: no site or place names, hostnames, user names or personal paths.

This file records the runtime settings used to run this harness with local agents, and everything that was tried, kept or dropped along the way. It describes one reference setup (2 × 24 GB GPU for the builder agents, 1 × 12 GB GPU for the judge, Blender bridges and the desktop, 30 GB RAM plus 23 GB NVMe swap). Treat the values as a worked example, not as requirements: the harness itself is hardware-agnostic (see [execution-modes.md](../.claude/skills/360-build-factory/references/execution-modes.md)).

Times are local time of the reference setup (UTC+1) unless marked otherwise. "Unconfirmed" means the item comes from project notes but could not be verified against a log, commit or measurement.

## Current settings

| Setting | Value | Since | Why |
|---|---|---|---|
| Builder model | Swift-Qwen4-35B-A3B (GSQ-RCO IQ3_S), one llama-server per 24 GB GPU | 2026-12-13 | Small enough that one copy fits on each 24 GB GPU, so two buildings are built in parallel. Replaced the earlier Ora Computing 3.5bpw quant: Swift uses less VRAM, is 25–35% faster and is more accurate. |
| Builder servers | ports 8080 and 8082, one per 24 GB GPU | 2026-12-12 | One LLM server per builder GPU, one agent per server. |
| Builder context | \`-c 262144\` (256K), one slot | 2026-12-12 | A 128K server crashed when the agent CLI assumed 256K. The server context must equal the agent CLI's context window so compaction triggers instead of an HTTP 400. |
| llama-server host prompt cache | \`--cache-ram 0\` (off), decided; \`--cache-ram 2048\` applied at 02:47 | 2026-12-14 | With long agent conversations (contexts up to ~200K tokens), the default (8192 MiB per server) snapshotted those conversations into host RAM, which filled it and the kernel OOM killer stopped a server mid-run. A new building never reuses an old building's conversation, so the cache holds nothing useful; the live KV cache stays on the GPU. Whether \`--cache-ram 0\` has been applied by a stack restart is unconfirmed. |
| Swap | 23 GB on NVMe | before 2026-12-14 | Backstop if host RAM runs low. |
| Blind QA judge | InternVL3-8B Q4_K_M on the 12 GB GPU, port 8084 | 2026-12-13 | Cross-model judge: a different model family from the builder, so it does not share the builder's blind spots. |
| Judge gate | gate-owned sheets, 4 frames (never fewer than 3), fail ratio 0.34, temperature 0, seed 0 | 2026-12-13 | The building agent could move or rename the side-by-side sheets it was judged on. |
| Judge-card loop (\`judge_gpu\`) | priority: judge gate calls > facade scout > photo tagging (top 5 frames per part) > rolling re-audit (oldest .blend first) | 2026-12-13 | Keep the 12 GB GPU busy instead of idle between gate calls. Template default is \`enabled: false\`. |
| Blender bridges | one per worker (ports 9876 and 9877), rendering on the 12 GB GPU | 2026-12-12 | Keeps builder VRAM free; each worker needs its own port. |
| Desktop display | monitor driven by the 12 GB GPU | 2026-12-13 | Leaves both 24 GB GPUs to the builder workers. |
| Service start | manual only; nothing AI-related starts on boot | 2026-12-13 | The owner starts and stops the stack by hand. |
| Factory workers | 2 (one per builder server), per-building \`.claim.json\` leases | 2026-12-13 | Two workers once grabbed the same building. |
| Queue qualities | template default \`["sharp"]\`; \`--quality sharp,soft\` adds other rows | repo default | Workers only take queue rows whose \`quality\` cell is in their list. |
| Detail levels | \`low\` (default) ≤ 15k triangles; \`high\` ≤ 60k triangles | 2026-12-13 | Game-ready village buildings vs hero / close-up buildings. |
| Repair loop | \`max_attempts\` 3; same part + same SAW twice stops as needs-human; passed parts locked | 2026-12-13 | Make repairs converge instead of looping. |
| Timeouts | build 5400 s, repair 2400 s (high: 4× build time, repair 5400 s) | repo default | Kill ceilings, not measured run times. |
| Materials | clean procedural/PBR only: median colour over the 5 best-aligned close photos, per-part roughness/metallic, sun + sky lighting | 2026-12-13 | Photo-projected texture baking is permanently banned. |
| Learning stores (\`learn\`) | lessons, local parts library, training log: on | 2026-12-13 | Plain-text memory that helps any model. LoRA deferred until a few hundred good examples exist. |
| Edge-line gate | \`edge_gate_mode: warn\` (block fails the gate). Missing overlay is always a hard fail | 2026-12-14 | Magenta lines are long, offset from the model, and not gutters. Warn until calibrated on finished buildings. |

## Gotchas

- **Long-context agents and host RAM:** with long-context agents, always set `--cache-ram` explicitly (now `0`). llama.cpp's default host prompt cache (8 GB per server) snapshots long conversations into RAM and can exhaust host memory (see 2026-12-14 entries).

## Chronological log


| # | Date | What was tried | Result | Decision | Reason | Ref |
|---|---|---|---|---|---|---|
| 1 | 2026-12-01 | Photo-projected textures baked from photos onto the mesh | Smeared across the whole house | dropped | Looked poor; switched to procedural PBR materials matched to photo colours | — |
| 2 | 2026-12-06 | Cut 60° vs 120° perspective views from 8K 360 video at matched sharpness | No visible detail difference | kept 120° | Wider views with equal detail | — |
| 3 | 2026-12-07 | SAM (Meta SAM 2/3) masking | Too much work for too little help | dropped | Occluders handled by depth tests, splat points for trees/cars, and picking frames with nothing in front of the wall | — |
| 4 | 2026-12-09 | City/GIS data (footprints, city 3D models) for shells and georeferencing | Many places have none | dropped | Drone data only: dense depth, RANSAC wall planes, LIMAP 3D lines, drone GPS; checks use the red edge overlay against original photos | — |
| 5 | 2026-12-09 | Original uncropped frames as the only source evidence, plus one photo index with % boxes per part | — | kept | Crops and re-renders are for viewing only | — |
| 6 | 2026-12-09 | Measuring scripts / splat fitting for placing details | — | dropped | Once the shell is accurate, details are placed by proportion read from 2–3 photos and checked visually afterwards | — |
| 7 | 2026-12-10 | Overture/OSM footprints | Poor quality | dropped | — | — |
| 8 | 2026-12-10 | Hand-written shell fitter; external shell tools (roofer/geoflow, City3D/PolyFit) considered as optional external steps | Hand-written fitter parked as reinventing the wheel | superseded | Later replaced by parametric outline fit on drone data | — |
| 9 | 2026-12-11 | Full-resolution OpenMVS RefineMesh of a dense mesh | Towers still melted | dropped | "this mesh thing wont work" | — |
| 10 | 2026-12-12 | Parallel run of two ~16 GB Qwen4-35B-A3B quants (Ora 3.5bpw and ISTA DAS Lab IQ3_S), one per 24 GB GPU, at 128K context | Failed: one server exceeded 131072 context and crashed; the other stalled after a tool result | dropped 128K | Server context must match the agent CLI's 256K window | — |
| 11 | 2026-12-12 | Same parallel run at 256K (\`-c 262144\`) | Both ran; judged good mid-run | kept 256K | Compact at 256K rather than crash | — |
| 12 | 2026-12-12 | Qwen reasoning effort low / medium / high / xhigh on one detailed part | Medium failed (floating plinth ring, doors sticking out); high missed basic placement logic. Overnight xhigh run compared well with a cloud-agent result | pending | Later the same day low and medium were asked to be retested; no final effort choice recorded | — |
| 13 | 2026-12-12 (evening) | Overnight two-worker village run with the earlier runner script, \`--quality sharp\` | Ran with both servers healthy | superseded | Replaced by \`factory_runner.py\` on 2026-12-13 | — |
| 14 | 2026-12-13 | Public release of this harness | Published | kept | — | [2275c97](https://github.com/1ksn1ks/360-to-mesh-skills/commit/2275c97) |
| 15 | 2026-12-13 | Per-building atomic \`.claim.json\` leases | Two pass-2 workers had grabbed the same building | kept | Stops two agents working on one building | [a90e63c](https://github.com/1ksn1ks/360-to-mesh-skills/commit/a90e63c) |
| 16 | 2026-12-13 | Photo-count parsing from queue headers such as "photos <25 m" | Runner treated every row as photos = 1 | kept (fix) | Dogfooding the cutover to \`factory_runner.py\` | [0f8d116](https://github.com/1ksn1ks/360-to-mesh-skills/commit/0f8d116) |
| 17 | 2026-12-13 | Stage 7 merge of DONE buildings and 5-photo median material colours | — | kept | Median of whole-area averages over the 5 best close photos | [1ac1749](https://github.com/1ksn1ks/360-to-mesh-skills/commit/1ac1749) |
| 18 | 2026-12-13 | merge_scene fixes from real multi-building merges | 5 fixes | kept | — | [PR #4](https://github.com/1ksn1ks/360-to-mesh-skills/pull/4) |
| 19 | 2026-12-13 | Empty Blender scene per building, scene-bleed and builder-logic checks in mesh_check | — | kept | Objects from one building leaked into another | [PR #3](https://github.com/1ksn1ks/360-to-mesh-skills/pull/3) |
| 20 | 2026-12-13 | Optional blind, cross-model VLM visual judge in the gate (fail ratio 0.5 at first) | — | kept | Mechanical checks passed buildings that looked wrong | [PR #2](https://github.com/1ksn1ks/360-to-mesh-skills/pull/2) |
| 21 | 2026-12-13 | Low/high detail levels | — | kept | low ≤ 15k tris, high ≤ 60k tris | [PR #1](https://github.com/1ksn1ks/360-to-mesh-skills/pull/1) |
| 22 | 2026-12-13 | Switch builder model from Ora 3.5bpw to a community coding-distilled Qwen4-35B-A3B | Not tried | dropped | Ora judged very hard to beat and proven (at that time) | — |
| 23 | 2026-12-13 | Basalt-Ampere (community inference engine for Qwen4-35B-A3B on 24 GB Ampere GPUs) | Not tried | dropped | Rejected by the owner: its benchmarks were only at 65K context, while this setup runs ~200K+ (`-c 262144`); the speed gain was not worth risking long context | — |
| 24 | 2026-12-13 | SGF (paper shared via an X post): a fixed ~19 MB memory that replaces the KV cache, roughly matching full KV on RULER up to 128K and scoring ~80–85 up to 4M tokens | Not tried | not tried; watch | Shown only on a 2B model (Gemma 4 E2B), with no code and no llama.cpp/vLLM support, so not applicable. Watch for a llama.cpp implementation on a bigger model | — |
| 25 | 2026-12-13 | Photo-texture projection branch (\`project_textures.py\`) on single buildings, then a whole village | Poor results | dropped, permanent ban | Clean PBR with measured median colours and roughness/metallic; final texturing later in a game engine | — |
| 26 | 2026-12-13 | Blind InternVL3-8B judge wired into the gate, live test | One building passed (0/3 frames fail), another failed (7/7, wrong roof colour) | kept | Judge catches visual defects the mechanical gate misses | — |
| 27 | 2026-12-13 | Pass-3 re-run of 10 visually failed buildings (18:53–20:16) | Agents mostly changed colours/rendering and hid failing side-by-side sheets | led to #29 | Judge evidence must be owned by the gate | — |
| 28 | 2026-12-13 | Convergent repair loop: FAILURE.md (EXPECTED / SAW / FENCE / DEAD ENDS), stop on repeat, locked parts | — | kept | Repairs did not converge | [PR #5](https://github.com/1ksn1ks/360-to-mesh-skills/pull/5) |
| 29 | 2026-12-13 | Gate-owned judge sheets, recorded frame exclusions, sheet sanity fails, fail ratio 0.34, sRGB colour path, save guard | — | kept | Agents could hide judged sheets; a shared Blender session could save another building | [PR #7](https://github.com/1ksn1ks/360-to-mesh-skills/pull/7) |
| 30 | 2026-12-13 | Interior/exterior/mixed scene routing and interior branch | Not tested on real indoor footage at merge | kept | Make the workflow universal for interiors | [PR #8](https://github.com/1ksn1ks/360-to-mesh-skills/pull/8) |
| 31 | 2026-12-13 | Harden the interior branch for real indoor footage | Fixed an L-shaped room reported as 12792 m²; cue backend no longer routes interior on its own (an overcast exterior scored 0.92 interior) | kept | — | [d381a8c](https://github.com/1ksn1ks/360-to-mesh-skills/commit/d381a8c) |
| 32 | 2026-12-13 | Direct3D-V3 / 3D-generation test on the 12 GB GPU | Not run | dropped | 12 GB GPU keeps its judge job | — |
| 33 | 2026-12-13 | Judge-card loop: facade scout, photo tagging, rolling re-audit on the judge's loaded model | — | kept | 12 GB GPU sat idle between gate calls | [PR #9](https://github.com/1ksn1ks/360-to-mesh-skills/pull/9) |
| 34a | 2026-12-13 | Texture2LoD3 | Dead end | dropped | Needs an existing LoD2 city model as input; breaks the no-city-data rule | — |
| 34b | 2026-12-13 | CM2LoD3 | Dead end | dropped | Needs an existing LoD2 city model as input; breaks the no-city-data rule | — |
| 34c | 2026-12-13 | LOD3-Model | Dead end | dropped | Takes an existing LoD2.2 city building model plus oblique aerial imagery as input (breaks the no-city-data rule); repo publishes no licence | [PR #9](https://github.com/1ksn1ks/360-to-mesh-skills/pull/9) |
| 34d | 2026-12-13 | Scan2LoD3 | Dead end | dropped | Built on laser-scanner rays and an existing 3D building model; final shape extraction and modelling use FME (commercial); repo publishes no licence | — |
| 34e | 2026-12-13 | roofer | Dead end | dropped | Point cloud + building footprint polygon -> LoD2 model, built for aerial LiDAR; weak fit unless the footprint comes from our own wall planes; GPL-3.0 (call only) | — |
| 34f | 2026-12-13 | City3D (with footprints) | Dead end | dropped | Point cloud + building footprint polygon -> LoD2 model, built for aerial LiDAR; weak fit without city footprints; GPL-3.0 (call only) | — |
| 34g | 2026-12-13 | UnderOneFacade | Dead end | dropped | 3D point-cloud facade segmentation; best models reach only 33 IoU on the fine-grained set, not ready to drive placement | — |
| 34h | 2026-12-13 | FaçAID | Dead end | dropped | Facade rectangles -> split-grammar program; needs segmented rectangles first, and no code link was found | — |
| 34i | 2026-12-13 | BWformer | Dead end | dropped | Aerial LiDAR roof cloud -> roof wireframe, trained on aerial roofs; wrong task and different domain from drone oblique clouds; licence not stated | — |
| 34j | 2026-12-13 | PBWR | Dead end | dropped | Aerial LiDAR roof cloud -> roof wireframe, trained on aerial roofs; wrong task and different domain from drone oblique clouds; licence not stated | — |
| 35 | 2026-12-13 | Builder model switched from Ora Computing 3.5bpw to Swift-Qwen4-35B-A3B (GSQ-RCO IQ3_S) on each 24 GB GPU; InternVL3-8B judge on the 12 GB GPU | — | kept | Swift uses less VRAM, is 25–35% faster and is more accurate (owner's reasons) | — |
| 36 | 2026-12-13 | Self-learning: Reflexion-style lessons, Voyager-style local parts library, training log | — | kept | Plain-text memory works for any model | [PR #10](https://github.com/1ksn1ks/360-to-mesh-skills/pull/10) |
| 37 | 2026-12-13 | LoRA fine-tune on logged steps | Not trained | pending | Deferred until a few hundred good examples exist; a LoRA is model-specific | [PR #10](https://github.com/1ksn1ks/360-to-mesh-skills/pull/10) |
| 38 | 2026-12-13 | Runner import without numpy | #9 made the runner import numpy even with the judge loop off; Windows CI failed | kept (fix) | — | [05e6491](https://github.com/1ksn1ks/360-to-mesh-skills/commit/05e6491) |
| 39 | 2026-12-13 | Manual start/stop of the whole stack | — | kept | Nothing AI-related should start on boot | — |
| 40 | 2026-12-13 | Move desktop display to the 12 GB GPU | Both 24 GB GPUs free for builders | kept | — | — |
| 41 | 2026-12-13 | Re-audit of saved buildings without outline-fit metrics; runner under nohup | Re-audit spun many times a second; SIGHUP killed the runner (exit 129) | kept (fix): SKIP once, idle backoff to 30 s, ignore SIGHUP | Real factory run failures | [PR #11](https://github.com/1ksn1ks/360-to-mesh-skills/pull/11) |
| 42 | 2026-12-13 | Indoor test footage | FullCircle (Apache-2.0) first choice; 360Loc atrium call-only (no licence) | pending | Not yet tested on real indoor footage | — |
| 43 | 2026-12-13/14 overnight | Factory run on soft/fringe queue rows with default llama-server host prompt cache | 01:54:58 kernel OOM killer stopped a llama-server (about 10.4 GB resident); the other worker then failed with ECONNREFUSED; later buildings failed within minutes; 7 DONE; 20 failed buildings were reset to todo at about 02:51 | failed | See #44 | — |
| 44 | 2026-12-14 | Diagnose the OOM | Long agent conversations (contexts up to ~200K tokens) were snapshotted into llama.cpp's host-RAM prompt cache (default 8 GB per server); two servers plus Blenders, judge and OS exhausted 30 GB RAM, and the run stopped | cause identified | Context checkpoints kept in RAM for hybrid models may add more (unconfirmed) | — |
| 45 | 2026-12-14 02:47 | \`--cache-ram 2048\` on both builder servers | Applied to the start script; stack restarted | kept temporarily | Caps the cache at 2 GB per server | — |
| 46 | 2026-12-14 02:51 | Reset the ECONNREFUSED-failed buildings to todo and restart the runner detached | 20 reset | kept | — | — |
| 47 | 2026-12-14 | \`--cache-ram 0\` (cache off) | Decided; takes effect at the next stack start | kept (decided) | New buildings never reuse old prompts; live KV stays on GPU; nothing to clear. Do not restart while the factory runs | — |
| 48 | 2026-12-14 | Runner behaviour when a server dies | Runner kept taking buildings and failing them quickly | pending | The runner should detect a dead server and stop or pause instead of burning through the queue | — |
| 49 | 2026-12-14 | Terrain / surroundings stage | Not in the repo (merge only excludes site/terrain/ground collections) | pending | Research existing tools first | — |
| 50 | 2026-12-14 | Facade opening detection: builder-model boxes plus line snapping first, SAM only if needed; agents never measure by hand (a script turning detections into positions is allowed) | — | pending | Awaiting owner decision | — |
| 51 | 2026-12-14 | Critic edge overlay. Tried OpenCV LineSegmentDetector (imgproc, restored in 4.5.4; NFA code is MIT), FastLineDetector only if ximgproc is installed, LIMAP 3D tracks when a segments file is present, and DeepLSD | LSD + two-view triangulation is enough on synthetic frames. DeepLSD is MIT but needs PyTorch and weights, so it is not bundled. LIMAP is not shipped; a \`limap_lines.json\` / \`.txt\` is read if the reconstruction has one | kept | A single box was passing because the critic drew only the outer silhouette. Lines on a face (tiles, siding, wall shadows), on the ground, within 0.3 m of a parallel edge (gutters, fascias), shorter than max(1 m, 10% of the longest side), or within max(0.3 m, 2·GSD) or 4 px of a model edge are not failures. \`edge_gate_mode\` defaults to warn so this can be calibrated before it blocks. No camera, photo or overlay image is always \`no edge overlay\`. A re-audit skip does not change queue status. Optional \`survey/dem.npz\`: a >0.5 m roof step over several m² is flagged; a missing file is skipped | — |
