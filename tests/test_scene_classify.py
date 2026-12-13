#!/usr/bin/env python3
"""Classify + interior routing. No Blender, no network, no model download.

    python tests/test_scene_classify.py

Covers the cue fallback and a mock OpenAI-compatible VLM, the abstain rule, queue scene_type,
skill routing, the factory prompt, reference scale, inward room planes, doorway joins and the
interior checklist. The exterior queue with no scene_type column stays exterior.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
CLASSIFY = ROOT / ".claude" / "skills" / "360-scene-classify" / "scripts"
INTERIOR = ROOT / ".claude" / "skills" / "360-interior" / "scripts"
FACTORY = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
GRID = ROOT / ".claude" / "skills" / "360-metric-grid" / "scripts"
WIKI = ROOT / ".claude" / "skills" / "360-scene-wiki" / "scripts"
EXAMPLE = ROOT / "examples" / "synthetic_interior"
sys.path.insert(0, str(CLASSIFY))
sys.path.insert(0, str(INTERIOR))
sys.path.insert(0, str(FACTORY))
sys.path.insert(0, str(GRID))
sys.path.insert(0, str(EXAMPLE))
import classify_scene as cs  # noqa: E402
import factory_runner as fr  # noqa: E402
import interior_qa  # noqa: E402
import join_rooms  # noqa: E402
import make_room  # noqa: E402
import room_planes  # noqa: E402
import scale_ref  # noqa: E402
import scene_route  # noqa: E402
from frame import load_frames  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    FAILS.append(name) if not ok else None
    print(("  ok   " if ok else "  FAIL ") + name + ((" — " + detail) if detail and not ok else ""))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n)
        Handler.bodies.append(body)
        if Handler.mode == "down":
            self.send_response(500)
            self.end_headers()
            return
        req = json.loads(body.decode("utf-8"))
        urls = [part["image_url"]["url"] for m in req["messages"] if isinstance(m.get("content"), list)
                for part in m["content"] if isinstance(part, dict) and part.get("type") == "image_url"]
        raw = urls[0].split(",", 1)[1]
        import base64
        import io
        im = Image.open(io.BytesIO(base64.b64decode(raw))).convert("RGB")
        top, mid = im.getpixel((8, 4)), im.getpixel((im.width // 2, im.height // 2))
        sky_top = top[2] > top[0] + 30 and top[0] < 180
        if Handler.mode == "garbage":
            txt = "a nice picture"
        elif sky_top:
            txt = json.dumps({"scene_type": "exterior", "confidence": 0.93, "reason": "sky"})
        elif top[0] > 220 and mid[2] > mid[0] + 30:
            txt = json.dumps({"scene_type": "mixed", "confidence": 0.88, "reason": "doorway"})
        elif top[0] > 220:
            txt = "```json\n" + json.dumps({"scene_type": "indoor", "confidence": 0.91, "reason": "ceiling"}) + "\n```"
        else:
            txt = json.dumps({"scene_type": "interior", "confidence": 0.2, "reason": "unsure"})
        out = json.dumps({"choices": [{"message": {"content": txt}}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


Handler.bodies = []
Handler.mode = "judge"


def serve():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, "http://127.0.0.1:%d/v1/chat/completions" % httpd.server_address[1]


def test_routing():
    check("empty cell is exterior", scene_route.route_type("") == "exterior" and scene_route.route_type(None) == "exterior")
    check("unknown cell is mixed", scene_route.route_type("nope") == "mixed")
    check("needs-review cell is mixed", scene_route.route_type("mixed/needs-review") == "mixed" and scene_route.needs_review("mixed/needs-review"))
    inn = scene_route.skills("interior")
    out = scene_route.skills("")
    both = scene_route.skills("mixed")
    check("interior branch drops outline-fit", "360-interior" in inn and "360-outline-fit" not in inn)
    check("exterior branch keeps outline-fit", "360-outline-fit" in out and "360-interior" not in out)
    check("mixed branch has both", "360-outline-fit" in both and "360-interior" in both)
    check("absent column", scene_route.cell({"id": "b01", "status": "todo"}) == "" and scene_route.route_type(scene_route.cell({"id": "b01"})) == "exterior")
    agg = scene_route.aggregate([
        {"scene_type": "exterior", "needs_review": False},
        {"scene_type": "exterior", "needs_review": False},
    ])
    check("unanimous exterior", agg["label"] == "exterior" and not agg["needs_review"])
    mix = scene_route.aggregate([
        {"scene_type": "interior", "needs_review": False},
        {"scene_type": "exterior", "needs_review": False},
    ])
    check("both sides are mixed", mix["label"] == "mixed" and not mix["needs_review"])
    weak = scene_route.aggregate([
        {"scene_type": "interior", "needs_review": False},
        {"scene_type": "mixed", "needs_review": True},
        {"scene_type": "mixed", "needs_review": True},
        {"scene_type": "mixed", "needs_review": True},
    ])
    check("minority confident abstains", weak["label"] == "mixed/needs-review")


def test_cues_and_scores():
    for kind, label in (("exterior", "exterior"), ("interior", "interior"), ("mixed", "mixed")):
        got = cs.classify_cues(make_room.paint(kind), 0.70)
        check("cue " + kind, got["label"] == label and not got["needs_review"], got["reason"])
    amb = cs.classify_cues(make_room.paint("ambiguous"), 0.70)
    check("cue abstains", amb["label"] == "mixed/needs-review" and amb["needs_review"], amb["reason"])
    low = cs.decide("interior", 0.4, 0.70, "weak", "vlm")
    check("low confidence abstains", low["label"] == "mixed/needs-review" and low["guess"] == "interior" and low["scene_type"] == "mixed")
    scores = cs.decide_from_scores(["interior", "exterior", "mixed"], [0.82, 0.10, 0.08], 0.70)
    check("score gap accepts", scores["scene_type"] == "interior" and not scores["needs_review"])
    close = cs.decide_from_scores(["interior", "exterior", "mixed"], [0.40, 0.38, 0.22], 0.70)
    check("score gap abstains", close["needs_review"] and close["label"] == "mixed/needs-review")


def test_vlm_and_cli():
    httpd, url = serve()
    try:
        with tempfile.TemporaryDirectory() as raw:
            td = Path(raw)
            scene = td / "scene"
            make_room.write_scene(str(scene))
            # cues assign the queue, and the frame file is a frames.json superset
            rc = subprocess.run([sys.executable, str(CLASSIFY / "classify_scene.py"), "--scene", str(scene), "--backend", "cues"],
                                capture_output=True, text=True)
            check("cue cli", rc.returncode == 0, rc.stderr[-400:] + rc.stdout[-400:])
            doc = json.loads((scene / "wiki" / "frame_scene.json").read_text(encoding="utf-8"))
            by = {r["name"]: r for r in doc["frames"]}
            check("cue frames", by["inside"]["scene_type"] == "interior" and by["doorway"]["label"] == "mixed"
                  and by["outside"]["scene_type"] == "exterior", str({k: v["label"] for k, v in by.items()}))
            check("frames.json still loads", "inside" in load_frames(str(scene / "wiki" / "frame_scene.json")))
            queue = (scene / "wiki" / "index.md").read_text(encoding="utf-8")
            check("queue routed", "| r01 |" in queue and queue.count("interior") >= 1 and "mixed" in queue and "exterior" in queue, queue)
            raw_before = (scene / "raw" / "frames.json").read_text(encoding="utf-8")
            check("raw untouched", "scene_type" not in raw_before)
            bad = subprocess.run([sys.executable, str(CLASSIFY / "classify_scene.py"), "--frames", str(scene / "raw" / "frames.json"),
                                  "--out", str(scene / "raw" / "frame_scene.json"), "--no-queue"], capture_output=True, text=True)
            check("refuse raw write", bad.returncode == 2 and not (scene / "raw" / "frame_scene.json").exists(), bad.stderr)

            Handler.bodies.clear()
            rc = subprocess.run([sys.executable, str(CLASSIFY / "classify_scene.py"), "--scene", str(scene),
                                 "--backend", "vlm", "--vlm-url", url, "--no-queue", "--out", str(scene / "wiki" / "vlm.json")],
                                capture_output=True, text=True)
            check("vlm cli", rc.returncode == 0, rc.stderr[-300:])
            vlm = {r["name"]: r for r in json.loads((scene / "wiki" / "vlm.json").read_text(encoding="utf-8"))["frames"]}
            check("vlm labels", vlm["outside"]["scene_type"] == "exterior" and vlm["inside"]["scene_type"] == "interior"
                  and vlm["doorway"]["scene_type"] == "mixed", str({k: v["label"] for k, v in vlm.items()}))
            # one image per request, and the prompt does not carry a building name from the wiki
            check("one image per request", len(Handler.bodies) == 3 and all(b.decode("utf-8").count('"type": "image_url"') == 1 for b in Handler.bodies))
            check("no queue text in the request", all(b"r01" not in b and b"HANDOFF" not in b for b in Handler.bodies))

            grey = Path(td) / "grey"
            grey.mkdir()
            make_room.paint("ambiguous").save(grey / "g.png")
            rc = subprocess.run([sys.executable, str(CLASSIFY / "classify_scene.py"), "--images", str(grey),
                                 "--backend", "vlm", "--vlm-url", url, "--no-queue", "--out", str(td / "unsure.json")],
                                capture_output=True, text=True)
            unsure = json.loads((Path(td) / "unsure.json").read_text(encoding="utf-8"))["frames"][0]
            check("low vlm confidence abstains", rc.returncode == 0 and unsure["label"] == "mixed/needs-review"
                  and unsure["guess"] == "interior", unsure.get("reason", ""))

            Handler.mode = "garbage"
            grey = Path(td) / "grey2"
            grey.mkdir()
            make_room.paint("ambiguous").save(grey / "g.png")
            rc = subprocess.run([sys.executable, str(CLASSIFY / "classify_scene.py"), "--images", str(grey),
                                 "--backend", "vlm", "--vlm-url", url, "--no-queue", "--out", str(td / "grey.json")],
                                capture_output=True, text=True)
            rec = json.loads((Path(td) / "grey.json").read_text(encoding="utf-8"))["frames"][0]
            check("garbage reply abstains", rc.returncode == 0 and rec["label"] == "mixed/needs-review", rec["reason"])
            Handler.mode = "judge"

            rc = subprocess.run([sys.executable, str(CLASSIFY / "classify_scene.py"), "--images", str(grey),
                                 "--backend", "vlm", "--vlm-url", "http://127.0.0.1:1/v1/chat/completions",
                                 "--no-queue", "--out", str(td / "down.json")], capture_output=True, text=True)
            check("unreachable vlm does not cue-fill", rc.returncode == 1 and not (Path(td) / "down.json").exists(), rc.stderr[-200:])
    finally:
        httpd.shutdown()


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

        spec = json.loads((scene / "wiki" / "r01" / "rooms.json").read_text(encoding="utf-8"))
        one = join_rooms.join(spec)
        check("single room ok", one["ok"], str(one["issues"]))
        two = json.loads(json.dumps(spec))
        two["rooms"]["room_b"] = {"walls": [{"id": "south", "role": "shell", "thickness_m": 0.25}]}
        two["doorways"] = [{"id": "d1", "a": "room_a", "b": "room_b", "width_m": 0.9, "height_m": 2.03,
                            "swing": "in", "hinge": "left", "closed": True}]
        check("two rooms joined", join_rooms.join(two)["ok"])
        thick = json.loads(json.dumps(two))
        thick["rooms"]["room_b"]["walls"][0]["thickness_m"] = 0.9
        check("thickness mismatch", not join_rooms.join(thick)["ok"])
        open_door = json.loads(json.dumps(two))
        open_door["doorways"][0]["closed"] = False
        check("open door rejected", any("closed" in s for s in join_rooms.join(open_door)["issues"]))
        part = json.loads(json.dumps(two))
        part["rooms"]["room_a"]["walls"][1]["thickness_m"] = 0.05
        check("partition not compared", join_rooms.join(part)["ok"], str(join_rooms.join(part)["issues"]))

        good = {"doors_modelled_closed": True, "door_swing_recorded": True, "ceiling_height_m": 2.5,
                "ceiling_height_matches_scale": True, "rooms_connected": ["room_a"],
                "wall_thickness_consistent": True, "shadows_as_geometry": False,
                "photo_projected_textures": False, "walk_views": 26, "eye_level_closeups": True,
                "median_colour_photos": 5, "lighting": "interior"}
        check("checklist pass", interior_qa.check(good) == [])
        badq = dict(good, shadows_as_geometry=True, lighting="sun+sky", walk_views=8)
        issues = interior_qa.check(badq)
        check("checklist catches shadows and light", any("shadows" in s for s in issues) and any("lighting" in s for s in issues))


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
        ep = fr.build_prompt(cfg, worker, exterior, False)
        ip = fr.build_prompt(cfg, worker, interior, False)
        check("exterior prompt keeps GPS", "GPS-scaled" in ep and "scene_type: exterior" in ep and "360-outline-fit" in ep)
        check("interior prompt uses the reference", "scale_ref.py" in ip and "GPS-scaled" not in ip and "360-interior" in ip
              and "scene_type: interior" in ip)
        check("prompt does not mutate cfg", "_detail_level" not in cfg)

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

        scene = td / "lint"
        make_room.write_scene(str(scene))
        rc = subprocess.run([sys.executable, str(WIKI / "wiki_lint.py"), str(scene)], capture_output=True, text=True)
        check("synthetic interior lints", rc.returncode == 0, rc.stdout)
        lines = (scene / "wiki" / "index.md").read_text(encoding="utf-8").splitlines()
        lines = [ln.replace("|  | todo |", "| interior | IN PROGRESS |", 1) if ln.strip().startswith("| 1 |") else ln for ln in lines]
        (scene / "wiki" / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.remove(scene / "wiki" / "r01" / "scale.json")
        rc = subprocess.run([sys.executable, str(WIKI / "wiki_lint.py"), str(scene), "--json"], capture_output=True, text=True)
        report = json.loads(rc.stdout)
        codes = {i["code"] for i in report["issues"]}
        check("missing scale warns", "missing-scale" in codes, str(codes))
        q = (scene / "wiki" / "index.md").read_text(encoding="utf-8").replace("| interior | IN PROGRESS |", "| attic | IN PROGRESS |", 1)
        (scene / "wiki" / "index.md").write_text(q, encoding="utf-8")
        rc = subprocess.run([sys.executable, str(WIKI / "wiki_lint.py"), str(scene), "--json"], capture_output=True, text=True)
        codes = {i["code"] for i in json.loads(rc.stdout)["issues"]}
        check("unknown scene_type warns", "scene-type" in codes, str(codes))


def _raises(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


def main():
    test_routing()
    test_cues_and_scores()
    test_vlm_and_cli()
    test_scale_planes_join_qa()
    test_prompt_views_lint()
    print("ALL PASSED" if not FAILS else "FAILED: " + ", ".join(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
