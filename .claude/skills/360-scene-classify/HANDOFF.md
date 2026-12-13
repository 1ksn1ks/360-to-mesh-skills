# HANDOFF — scene classify and interior branch

## 1. Current version .blend

No building blend. The code is `360-scene-classify` and `360-interior`. The synthetic room is `examples/synthetic_interior` (regenerate with `make_room.py`).

## 2. Script rebuild order

1. `360-scene-classify/scripts/classify_scene.py` writes `wiki/frame_scene.json` and the queue `scene_type`.
2. `360-interior/scripts/scale_ref.py` applies a recorded reference (refuses GPS and assumed sizes).
3. `360-interior/scripts/room_planes.py` fits the inward shell.
4. `360-interior/scripts/join_rooms.py` joins rooms through closed doorways.
5. `360-interior/scripts/interior_qa.py` checks the recorded checklist.

## 3. Locked parameters and why

- Empty `scene_type` stays exterior, so existing queues do not change path.
- Confidence below 0.70, or an unknown label, is `mixed/needs-review`. The guess is stored and not used for routing.
- VLM mode does not fall back to cues when the endpoint is down.
- Cue backend is the CI local fallback. It is not Places365 and not CLIP. `--backend clip` is optional OpenCLIP and is not installed here.
- `raw/` is not written. Scale and planes go under `wiki/<id>/`.

## 4. Exact next step

Local tests passed (`tests/test_scene_classify.py` plus the exterior queue, detail, judge and repair tests). Next: PR, CI, squash-merge. Real footage is still untested. Running without `--vlm-url` prints the cue-backend warning and abstains unless the sky or ceiling cue is strong. Status: tests green locally.

## 5. QA images

None. The synthetic frames are painted PNGs in `examples/synthetic_interior/scene/raw/frames/`. The room walk rig is `views.py --mode room` (24 looks plus ceiling and floor), checked as JSON, not rendered.
