# Synthetic interior

Three original frames (room, doorway, exterior), a 4 m × 3 m × 2.5 m room cloud, and a recorded door height in `wiki/r01/scale.json`. No GPS and no place names. `make_room.py` rewrites the folder.

```bash
python3 examples/synthetic_interior/make_room.py
python3 .claude/skills/360-scene-classify/scripts/classify_scene.py --scene examples/synthetic_interior/scene
python3 .claude/skills/360-interior/scripts/room_planes.py --points examples/synthetic_interior/scene/raw/room.npz --json
```

`tests/test_scene_classify.py` rebuilds this scene in a temp directory and checks classify, queue routing, scale, planes and the interior checklist. It does not render a Blender interior.
