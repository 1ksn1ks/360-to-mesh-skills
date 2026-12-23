#!/usr/bin/env python3
"""Interior scale, room planes, and the one factory prompt. No Blender, no network.

    python tests/test_scene_classify.py

Covers reference scale, inward room planes, the room camera rig, and one prompt for a
building row and for another row. The prompt does not branch on a scene class.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INTERIOR = ROOT / ".claude" / "skills" / "360-interior" / "scripts"
FACTORY = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
GRID = ROOT / ".claude" / "skills" / "360-metric-grid" / "scripts"
EXAMPLE = ROOT / "examples" / "synthetic_interior"
sys.path.insert(0, str(INTERIOR))
sys.path.insert(0, str(FACTORY))
sys.path.insert(0, str(GRID))
sys.path.insert(0, str(EXAMPLE))
import factory_runner as fr  # noqa: E402
import make_room  # noqa: E402
import room_planes  # noqa: E402
import scale_ref  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    FAILS.append(name) if not ok else None
    print(("  ok   " if ok else "  FAIL ") + name + ((" — " + detail) if detail and not ok else ""))


def test_scale_planes_join_qa():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        scene = td / "scene"
        make_room.write_scene(str(scene))
        ref = json.loads((scene / "wiki" / "r01" / "scale.json").read_text(encoding="utf-8"))
        factor, note = scale_ref.factor_of(ref)
        check("identity scale", abs(factor - 1.0) < 1e-9 and "recorded" in note)
        check("gps refused", _raises(lambda: scale_ref.factor_of({"method": "gps", "nominal_m": 1, "measured_units": 1})))
        check("assumed refused", _raises(lambda: scale_ref.factor_of(
            {"method": "door_height", "nominal_m": 2.0, "measured_units": 1.0, "assumed": True})))
        unscaled = td / "unit.npz"
        import numpy as np
        np.savez(unscaled, points=np.array([[0.0, 0.0, 1.0], [1.0, 0.0, 1.0]]))
        door = {"method": "door_height", "nominal_m": 2.03, "measured_units": 1.0, "assumed": False, "source": "tape"}
        (td / "door.json").write_text(json.dumps(door), encoding="utf-8")
        frames = json.loads((scene / "raw" / "frames.json").read_text(encoding="utf-8"))
        rc = subprocess.run([sys.executable, str(INTERIOR / "scale_ref.py"), "--ref", str(td / "door.json"),
                             "--points", str(unscaled), "--out-points", str(td / "scaled.npz"),
                             "--frames", str(scene / "raw" / "frames.json"), "--out-frames", str(td / "frames.json"),
                             "--json"], capture_output=True, text=True)
        check("scale cli", rc.returncode == 0 and abs(json.loads(rc.stdout)["factor"] - 2.03) < 1e-9, rc.stderr)
        got = np.load(td / "scaled.npz")["points"]
        check("points scaled", abs(float(got[0, 2]) - 2.03) < 1e-6)
        cam = json.loads((td / "frames.json").read_text(encoding="utf-8"))["frames"][0]["c2w"][0][3]
        check("cameras scaled", abs(cam - frames["frames"][0]["c2w"][0][3] * 2.03) < 1e-6)
        rc = subprocess.run([sys.executable, str(INTERIOR / "scale_ref.py"), "--ref", str(td / "door.json"),
                             "--out-frames", str(scene / "raw" / "nope.json"), "--frames", str(scene / "raw" / "frames.json")],
                            capture_output=True, text=True)
        check("scale refuses raw", rc.returncode == 2)

        body = room_planes.extract(make_room.room_points(), seed=0)
        check("floor and ceiling", body["floor"] and body["ceiling"] and not body["needs_review"], body["reason"])
        check("floor points up", body["floor"]["normal"][2] > 0.9)
        check("ceiling points down", body["ceiling"]["normal"][2] < -0.9)
        normals = [w["normal"] for w in body["walls"]]
        check("four inward walls", len(body["walls"]) == 4
              and any(n[0] > 0.9 for n in normals) and any(n[0] < -0.9 for n in normals)
              and any(n[1] > 0.9 for n in normals) and any(n[1] < -0.9 for n in normals),
              str(normals))
        check("floor area", abs(body["floor_area_m2"] - 12.0) < 0.5, str(body["floor_area_m2"]))
        check("ceiling height", abs(body["ceiling_height_m"] - 2.5) < 0.02, str(body["ceiling_height_m"]))
        test_room_shapes(np, td)

        multi = {"refs": [{"method": "tape", "nominal_m": 3.0, "measured_units": 1.5},
                          {"method": "door_height", "nominal_m": 2.0, "a_units": [0, 0, 0], "b_units": [0, 0, 1.0]}]}
        rep = scale_ref.combine(multi)
        check("two refs agree", abs(rep["factor"] - 2.0) < 1e-9 and not rep["needs_review"], rep["note"])
        multi["refs"][1]["nominal_m"] = 2.3
        rep = scale_ref.combine(multi)
        check("refs that disagree need review", rep["needs_review"] and "disagree" in rep["note"], rep["note"])
        (td / "multi.json").write_text(json.dumps(multi), encoding="utf-8")
        rc = subprocess.run([sys.executable, str(INTERIOR / "scale_ref.py"), "--ref", str(td / "multi.json")],
                            capture_output=True, text=True)
        check("scale cli exits 1 on spread", rc.returncode == 1, rc.stdout + rc.stderr)
        rc = subprocess.run([sys.executable, str(INTERIOR / "scale_ref.py"), "--ref", str(td / "door.json"),
                             "--expect-factor", "1.0", "--json"], capture_output=True, text=True)
        check("mixed: factor far from the GPS scale needs review", rc.returncode == 1
              and json.loads(rc.stdout)["needs_review"], rc.stdout + rc.stderr)


def _room_cloud(np, walls, inside, bbox, h=2.6, n=700, noise=0.004, seed=3):
    rng = np.random.default_rng(seed)
    out = []
    for z in (0.0, h):
        x, y = rng.uniform(bbox[0], bbox[1], 6 * n), rng.uniform(bbox[2], bbox[3], 6 * n)
        m = inside(x, y)
        out.append(np.stack([x[m], y[m], rng.normal(z, noise, int(m.sum()))], 1))
    for a, b in walls:
        t = rng.uniform(0, 1, n)
        out.append(np.stack([a[0] + t * (b[0] - a[0]) + rng.normal(0, noise, n),
                             a[1] + t * (b[1] - a[1]) + rng.normal(0, noise, n), rng.uniform(0, h, n)], 1))
    return np.vstack(out)


L_WALLS = [((0, 0), (6, 0)), ((6, 0), (6, 2)), ((6, 2), (3, 2)), ((3, 2), (3, 4)), ((3, 4), (0, 4)), ((0, 4), (0, 0))]


def test_room_shapes(np, td):
    lroom = _room_cloud(np, L_WALLS, lambda x, y: ~((x > 3) & (y > 2)), (0, 6, 0, 4))
    body = room_planes.extract(lroom)
    check("L-shaped room area", body["floor_polygon_closed"] and abs(body["floor_area_m2"] - 18.0) < 0.3,
          "%s %s" % (body["floor_area_m2"], body["reason"]))
    body = room_planes.extract(lroom, cameras=np.array([[1.5, 1.0, 1.6], [4.5, 1.0, 1.6]]))
    check("L room, walls face the cameras", not body["needs_review"] and body["normals_from"] == "cameras", body["reason"])
    (td / "planes_L.json").write_text(json.dumps(body), encoding="utf-8")
    u_walls = [((0, 0), (6, 0)), ((6, 0), (6, 4)), ((6, 4), (4, 4)), ((4, 4), (4, 2)), ((4, 2), (2, 2)),
               ((2, 2), (2, 4)), ((2, 4), (0, 4)), ((0, 4), (0, 0))]
    uroom = _room_cloud(np, u_walls, lambda x, y: ~((x > 2) & (x < 4) & (y > 2)), (0, 6, 0, 4))
    body = room_planes.extract(uroom, cameras=np.array([[3.0, 1.0, 1.6]]))
    check("U-shaped room area", body["floor_polygon_closed"] and abs(body["floor_area_m2"] - 20.0) < 0.3,
          "%s %s" % (body["floor_area_m2"], body["reason"]))
    box = [((0, 0), (4, 0)), ((4, 0), (4, 3)), ((4, 3), (0, 3)), ((0, 3), (0, 0))]
    three = _room_cloud(np, box[:3], lambda x, y: np.ones_like(x, bool), (0, 4, 0, 3), h=2.5)
    body = room_planes.extract(three)
    check("missing wall does not close", body["needs_review"] and not body["floor_polygon_closed"]
          and body["floor_area_m2"] is None, body["reason"])
    noisy = _room_cloud(np, box, lambda x, y: np.ones_like(x, bool), (0, 4, 0, 3), h=2.5, noise=0.03)
    body = room_planes.extract(noisy)
    check("noisy walls merge", len(body["walls"]) == 4 and not body["needs_review"], body["reason"])
    ang = np.radians(30)
    rot = np.array([[1, 0, 0], [0, np.cos(ang), -np.sin(ang)], [0, np.sin(ang), np.cos(ang)]])
    tilted = make_room.room_points() @ rot.T
    body = room_planes.extract(tilted)
    check("tilted cloud flagged", body["needs_review"] and "levelled" in body["reason"], body["reason"])
    body = room_planes.extract(tilted, up=list(rot @ np.array([0, 0, 1.0])))
    check("--up levels it", not body["needs_review"] and abs(body["floor_area_m2"] - 12.0) < 0.3, body["reason"])
    cams_r = np.array([rot @ np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], float)] * 3)  # upright OpenCV cameras
    body = room_planes.extract(tilted, up="cameras", camera_rotations=cams_r)
    check("--up cameras levels it", not body["needs_review"], body["reason"])
    body = room_planes.extract(make_room.room_points() * 0.4, thresh=0.008)
    check("unscaled cloud flagged by ceiling height", body["needs_review"] and "ceiling height" in body["reason"],
          body["reason"])


def test_prompt_views_lint():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        wiki = td / "wiki"
        wiki.mkdir()
        (wiki / "index.md").write_text("| id | status |\n|---|---|\n| r01 | todo |\n", encoding="utf-8")
        cfg = {"_wiki": wiki, "_root": td, "_queue": wiki / "index.md", "min_blends": 3, "min_qa_images": 12, "gate": {}}
        worker = {"id": "1", "blender_port": None, "tmp": str(td)}
        exterior = {"id": "b01", "name": "shell", "photos": "3", "status": "todo"}
        interior = {"id": "r01", "name": "room", "photos": "1", "scene_type": "interior", "status": "todo"}
        kept = dict(cfg)
        ep = fr.build_prompt(cfg, worker, exterior, False)
        ip = fr.build_prompt(cfg, worker, interior, False)
        banned = ("classify_scene", "scene_route", "repair_loop", "wiki_lint", "session_guard", "vlm_slot", "scene_modules")
        for label, prompt in (("building", ep), ("room", ip)):
            check(label + " prompt is the one loop",
                  "bpy" in prompt and "sbs.py" in prompt and "not a pass" in prompt and "scene_type" not in prompt)
            for word in banned:
                check(label + " prompt does not name " + word, word not in prompt)
        check("prompt does not mutate cfg", cfg == kept)

        rig = td / "rig.json"
        rc = subprocess.run([sys.executable, str(GRID / "views.py"), "--mode", "room", "--center", "0,0,0",
                             "--radius", "2", "--height", "2.5", "--out", str(rig)], capture_output=True, text=True)
        cams = json.loads(rig.read_text(encoding="utf-8"))["cameras"]
        wall = [c for c in cams if c["name"].startswith("room_") and c["name"] not in ("room_ceiling", "room_floor")]
        check("room rig", rc.returncode == 0 and len(wall) == 24 and any(c["name"] == "room_ceiling" for c in cams)
              and any(c["name"] == "room_floor" for c in cams), rc.stderr)
        outward = all((c["target"][0] ** 2 + c["target"][1] ** 2) > (c["location"][0] ** 2 + c["location"][1] ** 2) + 0.1 for c in wall)
        inside = all((c["location"][0] ** 2 + c["location"][1] ** 2) < 4.0 for c in wall)
        check("room cameras look outward from inside", outward and inside)

        lroom = _room_cloud(__import__("numpy"), L_WALLS, lambda x, y: ~((x > 3) & (y > 2)), (0, 6, 0, 4))
        (td / "planes_L.json").write_text(json.dumps(room_planes.extract(lroom)), encoding="utf-8")
        rc = subprocess.run([sys.executable, str(GRID / "views.py"), "--mode", "room", "--planes", str(td / "planes_L.json"),
                             "--out", str(td / "rigL.json")], capture_output=True, text=True)
        cams = json.loads((td / "rigL.json").read_text(encoding="utf-8"))["cameras"] if rc.returncode == 0 else []
        ring = [c for c in cams if c["name"] not in ("room_ceiling", "room_floor")]
        in_l = all(0 < c["location"][0] < 6 and 0 < c["location"][1] < 4
                   and not (c["location"][0] > 3 and c["location"][1] > 2) for c in ring)
        on_wall = all(abs(c["target"][0]) < 0.05 or abs(c["target"][0] - 6) < 0.05 or abs(c["target"][1]) < 0.05
                      or abs(c["target"][1] - 4) < 0.05 or abs(c["target"][0] - 3) < 0.05 or abs(c["target"][1] - 2) < 0.05
                      for c in ring)
        check("room rig from planes stays in an L room and targets walls", len(ring) == 24 and in_l and on_wall,
              rc.stderr + str(ring[:2]))

def _raises(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


def main():
    test_scale_planes_join_qa()
    test_prompt_views_lint()
    print("ALL PASSED" if not FAILS else "FAILED: " + ", ".join(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
