# r01 HANDOFF

## 1. Current version .blend

No blend yet. The room cloud is raw/room.npz (4 m by 3 m by 2.5 m).

## 2. Script rebuild order

1. examples/synthetic_interior/make_room.py writes the frames, the cloud and scale.json.
2. 360-scene-classify/scripts/classify_scene.py tags the frames and fills scene_type.
3. 360-interior/scripts/scale_ref.py then room_planes.py then join_rooms.py.

## 3. Locked parameters and why

- door height 2.03 m — tape recorded in scale.json, measured_units 2.03 because this cloud is already in metres.
- shell thickness 0.25 m — the exterior wall, so the interior shell can be checked against it.
- room box 4 x 3 x 2.5 m — the synthetic cloud, not a GPS measurement.

## 4. Exact next step

Run classify_scene.py --scene on this folder, then room_planes.py on raw/room.npz. Status: not built.

## 5. QA images

None yet. Interior QA uses views.py --mode room (24 looks plus ceiling and floor) once a blend exists.
