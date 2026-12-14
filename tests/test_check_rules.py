#!/usr/bin/env python3
"""Inside-out faces, check disagreement, exemptions.

    python tests/test_check_rules.py [--blender /path/to/blender]

No Blender: splat_check fails a wall whose real cloud lies 2 m in front of it (cloud on its normal line) but lists
a wall the capture never saw (cloud only on the roof and the ground) as unconfirmed, not failed; check_agreement
lists every building where the form rules and splat_check disagree, names the wrong check for a known-good building,
and the check that caught a known-bad one; exit 1 when any disagree. With --blender: mesh_check names a closed mesh
with inward faces (inside_out) and passes it once save_new has saved it (normals turned outward); exempt.py writes a
logic_exempt property into a new version, mesh_check prints it as EXEMPT and the gate lists it as a warning.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / ".claude" / "skills"
sys.path.insert(0, str(SK / "360-scene-merge" / "scripts"))
sys.path.insert(0, str(SK / "360-build-factory" / "scripts"))
import check_agreement as ca  # noqa: E402
import splat_check as sc  # noqa: E402

BLENDER = None
RNG = np.random.default_rng(3)


def wall(x, n):
    """samples on a 10 x 4 m wall in the plane x = const, normal +x."""
    return np.column_stack([np.full(n, x), RNG.random(n) * 10, RNG.random(n) * 4])


def test_splat_unseen_is_unconfirmed_misplaced_fails():
    pts = wall(0.0, 800)
    normals = np.tile([1.0, 0, 0], (len(pts), 1))
    parts = (np.zeros(len(pts), np.int32), ["b_wall"], [40.0])
    roof = np.column_stack([-4 + RNG.random(6000) * 4, RNG.random(6000) * 10, np.full(6000, 6.5)])
    grd = np.column_stack([-8 + RNG.random(20000) * 16, -4 + RNG.random(20000) * 18, np.zeros(20000)])
    for name, cloud, want_ok in (("misplaced", np.vstack([wall(2.0, 8000), roof, grd]), False),
                                 ("unseen", np.vstack([roof, grd]), True)):
        lo, hi = pts.min(0) - 3, pts.max(0) + 3
        loc = cloud[np.all((cloud >= lo) & (cloud <= hi), axis=1)]
        r = sc.check_building(cKDTree(loc), loc, pts, parts=parts, normals=normals, min_near=0.0, max_median=9)
        part_fail = any("part b_wall" in f for f in r["flags"])
        assert part_fail != want_ok, (name, r["flags"], r["unconfirmed"])
        if want_ok:
            assert r["unconfirmed"] and "unseen" in r["unconfirmed"][0], r
        r = sc.check_building(cKDTree(loc), loc, pts, parts=parts, normals=None, min_near=0.0, max_median=9)
        assert any("part b_wall" in f for f in r["flags"]), (name, "without normals every far part fails")


def test_agreement_lists_and_names():
    rules = {"G1": {"ok": True}, "G2": {"ok": True}, "B1": {"ok": False, "failures": ["level x3"]},
             "B2": {"ok": False}, "U1": {"ok": True}}
    splat = {"buildings": {"G1": {"ok": True}, "G2": {"ok": False, "flags": ["part w far"]},
                           "B1": {"ok": True}, "B2": {"ok": False}, "U1": {"ok": False, "flags": ["median"]}}}
    rows = {r["id"]: r for r in ca.compare(rules, splat, {"G1": "good", "G2": "good", "B1": "bad", "B2": "bad"})}
    assert set(rows) == {"G2", "B1", "U1"}, rows
    assert rows["G2"]["wrong_check"] == "splat_check"
    assert rows["B1"]["caught_by"] == "rules" and rows["B1"]["blind"] == "splat_check"
    assert "label" not in rows["U1"] and rows["U1"]["kind"] == "rules_pass_splat_fail"
    with tempfile.TemporaryDirectory() as d:
        a, b = Path(d, "r.json"), Path(d, "s.json")
        a.write_text(json.dumps(rules))
        b.write_text(json.dumps(splat))
        assert ca.main(["--rules", str(a), "--splat", str(b)]) == 1                 # never silent
        a.write_text(json.dumps({"G1": {"ok": True}}))
        assert ca.main(["--rules", str(a), "--splat", str(b)]) == 0


def test_regress_verdicts():
    import regress
    base = {"rule_failures": [], "inside_out": [], "exempted": [], "card_failures": []}
    rows = {"G1": dict(base), "G2": dict(base, card_failures=["G2_v1: pitch 40, card 30"]),
            "G3": dict(base, card_failures=["off"]), "B1": dict(base, rule_failures=["level: leans"]),
            "B2": dict(base, inside_out=["B2_wall: 3 inward faces"])}
    cards = {"G1": {"parts": [{"kit": "building.gable"}]}, "G2": {"parts": [{"kit": "building.gable"}]},
             "G3": {"parts": [{"kit": "building.shed"}], "needs_review": ["thin cloud"]}}
    splat = {"buildings": {"G1": {"ok": True}, "G2": {"ok": True}, "G3": {"ok": True}, "B1": {"ok": True},
                           "B2": {"ok": True}}}
    table, agree, summ = regress.verdicts(rows, cards, splat, {"G1": "good", "G3": "good", "B1": "bad", "B2": "bad"})
    assert table["G1"]["ok"] and not table["G2"]["ok"], table
    assert table["G3"]["ok"] and table["G3"]["card_ok"] is None                    # a flagged card cannot judge
    assert not table["B1"]["ok"] and not table["B2"]["ok"]                          # inside-out faces fail the form
    assert summ["known_good_pass"] == ["G1", "G3"] and summ["known_bad_fail"] == ["B1", "B2"], summ
    text = regress.render(table, agree, summ)
    assert "FAILING: B1,B2,G2" in text and "known-good passing 2/2" in text, text


BUILD = r'''
import bpy, bmesh, sys
sys.path.insert(0, sys.argv[sys.argv.index("--") + 1])
out = sys.argv[-1]
bpy.ops.wm.read_factory_settings(use_empty=True)
for name, x in (("b01_box", 0.0), ("b01_flip", 3.0)):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    if name == "b01_flip":
        bmesh.ops.reverse_faces(bm, faces=bm.faces[:3])
    bm.to_mesh(me); bm.free()
    ob = bpy.data.objects.new(name, me); ob.location = (x, 0, 1); bpy.context.scene.collection.objects.link(ob)
bpy.ops.wm.save_as_mainfile(filepath=out)
'''

RESAVE = r'''
import bpy, sys
sys.path.insert(0, sys.argv[sys.argv.index("--") + 1])
import save_new
print("SAVED", save_new.save(sys.argv[-1], "b01"))
'''


def test_inside_out_normals_and_exemptions():
    if not BLENDER:
        print("    (skipped: no --blender)")
        return
    scripts = SK / "360-staged-modelling" / "scripts"
    with tempfile.TemporaryDirectory() as d:
        b = Path(d) / "b01"
        b.mkdir()
        Path(d, "build.py").write_text(BUILD)
        Path(d, "resave.py").write_text(RESAVE)
        v1 = b / "b01_v1.blend"
        subprocess.run([BLENDER, "-b", "--factory-startup", "--python", str(Path(d, "build.py")), "--", str(scripts),
                        str(v1)], check=True, capture_output=True)

        def mesh_check(blend):
            r = subprocess.run([BLENDER, "-b", str(blend), "--factory-startup", "--python", str(scripts / "mesh_check.py"),
                                "--", "--no-logic"], capture_output=True, text=True)
            return r.returncode, r.stdout
        rc, out = mesh_check(v1)
        assert rc == 1 and "inside_out: 'b01_flip' has 3 of 6 faces pointing inward" in out, out
        assert "b01_box" not in out.split("inside_out")[1].split("\n")[0]
        r = subprocess.run([BLENDER, "-b", str(v1), "--factory-startup", "--python", str(Path(d, "resave.py")), "--",
                            str(scripts), str(b)], capture_output=True, text=True)
        assert "b01_flip: 3 inward face(s) turned outward" in r.stdout and (b / "b01_v2.blend").is_file(), r.stdout[-800:]
        rc, out = mesh_check(b / "b01_v2.blend")
        assert rc == 0 and "inside_out" not in out, out
        r = subprocess.run([sys.executable, str(scripts / "exempt.py"), "--building", str(b), "--object", "b01_box",
                            "--rule", "pitch", "--reason", "photo 12 shows it", "--by", "tester", "--blender", BLENDER],
                           capture_output=True, text=True)
        assert r.returncode == 0 and "b01_v3.blend" in r.stdout, r.stdout + r.stderr
        r = subprocess.run([sys.executable, str(scripts / "exempt.py"), "--building", str(b), "--list", "--blender",
                            BLENDER], capture_output=True, text=True)
        assert "b01_box: pitch: photo 12 shows it [by tester" in r.stdout, r.stdout
        r = subprocess.run([sys.executable, str(scripts / "exempt.py"), "--building", str(b), "--object", "nope",
                            "--rule", "pitch", "--reason", "x", "--blender", BLENDER], capture_output=True, text=True)
        assert r.returncode == 1 and "no object(s) named nope" in r.stdout, r.stdout
        r = subprocess.run([sys.executable, str(scripts / "exempt.py"), "--building", str(b), "--object", "b01_box",
                            "--rule", "pitch", "--blender", BLENDER], capture_output=True, text=True)
        assert r.returncode == 2 and "--reason is required" in r.stderr, r.stderr      # a reason is never optional


def main():
    global BLENDER
    if "--blender" in sys.argv:
        BLENDER = sys.argv[sys.argv.index("--blender") + 1]
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    bad = 0
    for t in tests:
        try:
            t()
            print("  ok   ", t.__name__)
        except Exception as exc:  # noqa: BLE001
            bad += 1
            print("  FAIL ", t.__name__, type(exc).__name__, str(exc)[:800])
    print("ALL PASSED" if not bad else f"FAILED: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
