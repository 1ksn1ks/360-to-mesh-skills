#!/usr/bin/env python3
"""Structure card from a cloud, and the model checked against it.

    python tests/test_structure_card.py [--blender /path/to/blender]

Synthetic clouds sampled from known houses (rotated, with walls, ground and noise): the card must name the kit
(gable, hip, flat; gable + outshot; two stepped flat volumes) and its numbers (pitch within 2 deg, yaw within 3 deg,
footprint within 0.4 m); an L-plan (a valley) must come back as needs-review, never as a kit. The cropped reader
keeps only the box from a binary PLY. With --blender: a model built by roof_kit.from_card passes card_check, a hip
built where the card says gable fails, a wrong pitch fails, and a pending card fails until approved.
"""
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts"))
import structure_card as sc  # noqa: E402

STAGED = ROOT / ".claude" / "skills" / "360-staged-modelling" / "scripts"
GATE_DIR = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
BLENDER = None
RNG = np.random.default_rng(1)


def sample_quad(p0, p1, p2, dens):
    """parallelogram p0 + s(p1-p0) + t(p2-p0) sampled at dens points / m2."""
    a, b = np.subtract(p1, p0), np.subtract(p2, p0)
    area = np.linalg.norm(np.cross(a, b))
    n = max(3, int(area * dens))
    s, t = RNG.random(n), RNG.random(n)
    return np.asarray(p0) + s[:, None] * a + t[:, None] * b


def sample_tri(p0, p1, p2, dens):
    Q = sample_quad(p0, p1, p2, dens)
    s = (Q - p0)
    a, b = np.subtract(p1, p0), np.subtract(p2, p0)
    M = np.linalg.lstsq(np.c_[a, b], s.T, rcond=None)[0].T
    return Q[M.sum(1) <= 1]


def house(cx, cy, yaw, L, W, wall_h, pitch, kind="gable", ov=0.4, ground=0.0, dens=60):
    """cloud of one volume: walls (to wall_h), roof planes with overhang ov, in world coords."""
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))

    def w(u, v, z):
        return (cx + u * c - v * s, cy + u * s + v * c, ground + z)
    hl, hw = L / 2, W / 2
    t = math.tan(math.radians(pitch))
    pts = []
    for (u0, v0), (u1, v1) in (((-hl, -hw), (hl, -hw)), ((hl, -hw), (hl, hw)), ((hl, hw), (-hl, hw)), ((-hl, hw), (-hl, -hw))):
        pts.append(sample_quad(w(u0, v0, 0), w(u1, v1, 0), w(u0, v0, wall_h), dens / 3))
    ze = wall_h - ov * t
    if kind == "flat":
        pts.append(sample_quad(w(-hl, -hw, wall_h), w(hl, -hw, wall_h), w(-hl, hw, wall_h), dens))
    elif kind == "shed":
        zt = wall_h + W * t
        pts.append(sample_quad(w(-hl - ov, -hw - ov, ze), w(hl + ov, -hw - ov, ze), w(-hl - ov, hw, zt), dens))
    elif kind == "gable":
        zr = wall_h + hw * t
        for sgn in (-1, 1):
            pts.append(sample_quad(w(-hl - ov, sgn * (hw + ov), ze), w(hl + ov, sgn * (hw + ov), ze),
                                   w(-hl - ov, 0, zr), dens))
    elif kind == "hip":
        zr = wall_h + hw * t
        r = hl - hw
        for sgn in (-1, 1):
            Q = sample_quad(w(-hl - ov, sgn * (hw + ov), ze), w(hl + ov, sgn * (hw + ov), ze), w(-hl - ov, 0, zr), dens)
            pts.append(Q)
        # trim the long sides to trapezoids (wide at the eave, ridge shorter by the width) and add the hip ends.
        # same plan as roof_kit.gable_house(hip=True): at local y the half-length is r + |y|.
        P = np.concatenate(pts[-2:])
        loc = np.c_[(P[:, 0] - cx) * c + (P[:, 1] - cy) * s, -(P[:, 0] - cx) * s + (P[:, 1] - cy) * c]
        keep = np.abs(loc[:, 0]) <= r + np.abs(loc[:, 1])
        pts[-2:] = [P[keep]]
        for sgn in (-1, 1):
            pts.append(sample_tri(w(sgn * (hl + ov), -hw - ov, ze), w(sgn * (hl + ov), hw + ov, ze), w(sgn * r, 0, zr), dens))
    return np.concatenate(pts)


def scene(*vols, extent=40.0):
    g = np.c_[RNG.uniform(-extent / 2, extent / 2, (int(extent ** 2 * 8), 2)), np.zeros(int(extent ** 2 * 8))]
    P = np.concatenate([g] + list(vols))
    return P + RNG.normal(0, 0.02, P.shape)


def card_of(P, oid="b01"):
    return sc.build_card(P, oid, dict(sc.DEFAULTS))


def kits(card):
    return sorted(p["kit"] or "needs-review" for p in card["parts"])


def near(a, b, tol):
    return abs(a - b) <= tol


def yaw_near(a, b, tol, period=180.0):
    d = (a - b) % period
    return min(d, period - d) <= tol


def test_gable_numbers():
    c = card_of(scene(house(2, 1, 30, 10, 6, 3.0, 35)))
    assert kits(c) == ["building.gable"], kits(c)
    p = c["parts"][0]["params"]
    assert near(p["pitch_deg"], 35, 2) and yaw_near(p["yaw_deg"], 30, 3), p
    assert near(p["length"], 10, 0.4) and near(p["width"], 6, 0.4) and near(p["wall_h"], 3.0, 0.4), p
    assert near(p["eave_over"], 0.4, 0.25), p


def test_hip_and_flat():
    c = card_of(scene(house(0, 0, -20, 12, 7, 3.0, 30, kind="hip")))
    assert kits(c) == ["building.hip"], (kits(c), c["graph"]["edges"])
    c = card_of(scene(house(0, 0, 10, 9, 7, 4.0, 0, kind="flat")))
    assert kits(c) == ["building.flat"], kits(c)
    assert near(c["parts"][0]["params"]["wall_h"], 4.0 - 0.15, 0.3), c["parts"][0]["params"]


def test_gable_with_outshot_and_stepped_flats():
    main = house(0, 0, 0, 10, 6, 4.0, 40)
    lean = house(0, -4.6, 0, 8, 3, 2.2, 15, kind="shed")
    c = card_of(scene(main, lean))
    assert kits(c) == ["building.gable", "building.outshot"], kits(c)
    out = next(p for p in c["parts"] if p["kit"] == "building.outshot")
    assert out["parent"] == next(p["id"] for p in c["parts"] if p["kit"] == "building.gable") and out["joint"] == "contact"
    c = card_of(scene(house(-4, 0, 0, 8, 8, 6.0, 0, kind="flat"), house(4.5, 0, 0, 8, 8, 3.0, 0, kind="flat")))
    assert kits(c) == ["building.flat", "building.flat"], kits(c)


def test_l_plan_is_needs_review():
    a = house(0, 0, 0, 12, 6, 3.0, 35)
    b = house(4.5, 6, 90, 9, 6, 3.0, 35)
    P = scene(a, b)
    c = card_of(P)
    assert "needs-review" in kits(c) or len(c["needs_review"]) > 0, (kits(c), c["graph"]["edges"])


def test_schema_and_review_flag():
    c = card_of(scene(house(0, 0, 0, 8, 6, 3.0, 30)))
    for k in ("schema", "domain", "id", "scale", "up", "ground_z", "review", "parts", "needs_review"):
        assert k in c, k
    assert c["domain"] == "building" and c["review"]["status"] == "pending"
    for k in ("id", "kit", "params", "parent", "joint", "symmetry", "fit"):
        assert k in c["parts"][0], k
    assert {"inlier_rms", "uncovered"} <= set(c["parts"][0]["fit"]), c["parts"][0]["fit"]
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "structure.json"
        p.write_text(json.dumps(c), encoding="utf-8")
        assert sc.approve(str(p), "tester")["review"]["status"] == "approved"


def test_crop_reads_only_the_box():
    with tempfile.TemporaryDirectory() as tmp:
        P = RNG.uniform(-50, 50, (5000, 3)).astype(np.float32)
        path = Path(tmp) / "c.ply"
        with open(path, "wb") as fh:
            fh.write(b"ply\nformat binary_little_endian 1.0\nelement vertex 5000\nproperty float x\nproperty float y\n"
                     b"property float z\nend_header\n")
            fh.write(P.tobytes())
        Q = sc.crop_cloud(str(path), (0, 0, 10, 10), chunk=700)
        want = ((P[:, 0] >= 0) & (P[:, 0] <= 10) & (P[:, 1] >= 0) & (P[:, 1] <= 10)).sum()
        assert len(Q) == want and Q[:, :2].min() >= 0 and Q[:, :2].max() <= 10


BUILD = r"""
import bpy, json, sys
sys.path.insert(0, sys.argv[-4])
import roof_kit
bpy.ops.wm.read_factory_settings(use_empty=True)
card = json.load(open(sys.argv[-3]))
mode = sys.argv[-2]
p = card["parts"][0]
if mode == "hip":
    p["kit"] = "building.hip"
if mode == "pitch":
    p["params"]["pitch_deg"] += 12
roof_kit.from_card(card)
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])
"""


def test_card_check_on_built_models():
    if not BLENDER:
        print("    (skipped: no --blender)")
        return
    scripts = ROOT / ".claude" / "skills" / "360-staged-modelling" / "scripts"
    c = card_of(scene(house(2, 1, 30, 12, 6, 3.0, 35)))
    with tempfile.TemporaryDirectory() as tmp:
        cp = Path(tmp) / "structure.json"
        cp.write_text(json.dumps(c), encoding="utf-8")
        bs = Path(tmp) / "build.py"
        bs.write_text(BUILD, encoding="utf-8")

        def build(mode):
            out = Path(tmp) / f"m_{mode}.blend"
            subprocess.run([BLENDER, "-b", "--factory-startup", "--python", str(bs), "--", str(scripts), str(cp), mode,
                            str(out)], check=True, capture_output=True)
            return out

        def check(blend, *extra):
            r = subprocess.run([BLENDER, "-b", str(blend), "--factory-startup", "--python", str(scripts / "card_check.py"),
                                "--", "--card", str(cp), *extra], capture_output=True, text=True)
            return r.returncode, r.stdout
        good, hip, pitch = build("good"), build("hip"), build("pitch")
        rc, out = check(good)
        assert rc == 1 and "not approved" in out, out
        sc.approve(str(cp), "tester")
        rc, out = check(good)
        assert rc == 0 and "card_check passed objects: b01_" in out, out
        rc, out = check(hip)
        assert rc == 1 and "card says building.gable" in out, out
        rc, out = check(pitch)
        assert rc == 1 and "pitch" in out, out
        rc, out = check(good, "--stage", "shell")
        assert rc == 0, out
        sys.path.insert(0, str(GATE_DIR))
        import artifact_gate as ag
        ok, line, passed = ag.run_card_check(tmp, good, BLENDER)       # the gate finds <building>/structure.json
        assert ok and passed and all(n.startswith("b01_") for n in passed), (ok, line, passed)
        ok, line, _ = ag.run_card_check(tmp, hip, BLENDER)
        assert not ok and "card says building.gable" in line, line
        other = json.loads(cp.read_text(encoding="utf-8"))
        other["parts"][0]["kit"] = "vehicle.car"                         # a domain nobody registered
        cp.write_text(json.dumps(other), encoding="utf-8")
        rc, out = check(good)
        assert rc == 1 and "no card checker registered for kit vehicle.car" in out, out
        cp.write_text("{ cut off", encoding="utf-8")                      # card_check raises, and Blender would exit 0
        ok, line, _ = ag.run_card_check(tmp, good, BLENDER)
        assert ok is None and "card_check did not finish" in line and "JSONDecodeError" in line, (ok, line)


def test_opposed_sheds_are_flagged():
    """a gable whose ridge band the cloud lost reads as two sheds rising toward each other: flagged, never trusted."""
    P = house(0, 0, 0, 10, 6, 3.0, 35)
    P = P[~((np.abs(P[:, 1]) < 0.8) & (P[:, 2] > 3.3))]
    c = card_of(scene(P))
    assert kits(c) == ["building.shed", "building.shed"], kits(c)
    assert any("opposed sheds" in f for f in c["needs_review"]), c["needs_review"]


def test_small_patches_are_not_parts():
    """a chimney-sized block on a gable roof is a minor patch, not a volume."""
    chim = np.concatenate([sample_quad((1, 1, 4.6), (2.2, 1, 4.6), (1, 2.2, 4.6), 60)])
    c = card_of(scene(house(0, 0, 0, 10, 6, 3.0, 35), chim))
    assert kits(c) == ["building.gable"], (kits(c), c["graph"]["planes"])
    assert c["minor_patches"], c


def test_kit_registry():
    sys.path.insert(0, str(STAGED))
    import kit_checkers as kc
    src = (STAGED / "roof_kit.py").read_text(encoding="utf-8")
    kits_src = src.split("KITS = (", 1)[1].split(")", 1)[0]
    built = sorted(k.strip().strip('"') for k in kits_src.split(",") if k.strip())
    assert sorted(kc.REGISTRY["building"]["kits"]) == built, (kc.REGISTRY, built)   # builder and checker agree
    assert kc.checker_for("building.gable")["card"] == "card_check"
    assert kc.checker_for("building.dome")["card"] == "card_check"                 # spec 010 kits
    assert kc.checker_for("building.mansard") is None and kc.checker_for("vehicle.car") is None
    kc.register("demo", "demo_check", "demo_rules", ["demo.box"])
    assert kc.checker_for("demo.box")["rules"] == "demo_rules"
    del kc.REGISTRY["demo"]


def test_review_pause_holds_unapproved_cards():
    sys.path.insert(0, str(GATE_DIR))
    import factory_runner as fr
    with tempfile.TemporaryDirectory() as tmp:
        cfg = {"structure": {"review_pause": True}}
        assert fr.card_hold(cfg, tmp) is None                          # no card: nothing to hold on
        card = sc.build_card(scene(house(0, 0, 0, 10, 6, 3.0, 35)), "b01", dict(sc.DEFAULTS))
        cp = Path(tmp) / "structure.json"
        cp.write_text(json.dumps(card), encoding="utf-8")
        assert "awaiting review" in fr.card_hold(cfg, tmp)
        assert fr.card_hold({"structure": {"review_pause": False}}, tmp) is None
        sc.approve(str(cp), "tester")
        assert fr.card_hold(cfg, tmp) is None
        g = {"min_blends": 3, "min_qa_images": 12, "_queue": "q.md",
             "gate": {"card_check": "auto", "card_stage": "roof", "blender": "/b/blender"}}
        cmd = fr.gate_cmd(g, "wiki/b01")
        assert "--card-check auto" in cmd and "--card-stage roof" in cmd and cmd.count("--blender") == 1, cmd
        assert "--card-check" not in fr.gate_cmd(dict(g, gate={}), "wiki/b01")


def _sparse_lattice(kind, length=20.0, width=16.0, wall_h=4.0, pitch=35.0, lam=0.35, noise=0.02, seed=0):
    """square lattice at lam pts/m^2. Its own generator, so the dense tests keep RNG.

    Ground is one spacing of pad at z = 0. A gable's rows start half a spacing off the ridge, so each
    face is sampled and the two faces stay one spacing apart. Walls are omitted: a wall point above
    min_roof_h would sit in the roof band, and the footprint then comes from the roof.
    """
    rng = np.random.default_rng(seed)
    s = 1.0 / math.sqrt(lam)
    xs = np.arange(-length / 2.0, length / 2.0 + s * 0.5, s)
    ys = np.arange(-width / 2.0, width / 2.0 + s * 0.5, s)
    gx = np.arange(xs[0] - s, xs[-1] + s * 1.5, s)
    gy = np.arange(ys[0] - s, ys[-1] + s * 1.5, s)
    gxx, gyy = np.meshgrid(gx, gy, indexing="xy")
    ground = np.column_stack([gxx.ravel(), gyy.ravel(), np.zeros(gxx.size)])
    if kind == "flat":
        xx, yy = np.meshgrid(xs, ys, indexing="xy")
        roof = np.column_stack([xx.ravel(), yy.ravel(), np.full(xx.size, wall_h)])
    elif kind == "gable":
        hw = width / 2.0
        t = math.tan(math.radians(pitch))
        vs = np.arange(s / 2.0, hw + s * 0.5, s)
        pts = []
        for sgn in (-1.0, 1.0):
            uu, vv = np.meshgrid(xs, vs, indexing="xy")
            pts.append(np.column_stack([uu.ravel(), sgn * vv.ravel(), wall_h + (hw - vv.ravel()) * t]))
        roof = np.concatenate(pts)
    elif kind == "wave":
        xx, yy = np.meshgrid(xs, ys, indexing="xy")
        z = 4.0 + 1.5 * np.sin(2 * math.pi * xx / 6.0) + 1.5 * np.sin(2 * math.pi * yy / 5.0)
        roof = np.column_stack([xx.ravel(), yy.ravel(), z.ravel()])
    else:
        raise ValueError(kind)
    P = np.concatenate([ground, roof])
    if noise:
        P = P + rng.normal(0.0, noise, P.shape)
    return P


def test_sparse_flat_is_a_roof():
    """a level roof at about 0.35 pts/m^2 is one flat part. docs/research/sparse-card-density.md"""
    P = _sparse_lattice("flat")
    assert sc.median_cell_count(P[P[:, 2] > 2.0], sc.DEFAULTS["cell"]) < 6
    c = sc.build_card(P, "b01", dict(sc.DEFAULTS))
    assert kits(c) == ["building.flat"], (kits(c), c["needs_review"], c["graph"])
    assert c["fit"]["roof_points_in_planes"] >= sc.DEFAULTS["min_explained"], c["fit"]


def test_sparse_gable_is_a_roof():
    """each face is wider than the 6-neighbour span. Same density, same 0.12 m band."""
    P = _sparse_lattice("gable", length=20.0, width=16.0, pitch=35.0)
    assert sc.median_cell_count(P[P[:, 2] > 2.0], sc.DEFAULTS["cell"]) < 6
    c = sc.build_card(P, "b01", dict(sc.DEFAULTS))
    assert kits(c) == ["building.gable"], (kits(c), c["needs_review"], c.get("graph"))
    assert len(c["graph"]["planes"]) >= 2, c["graph"]
    assert near(c["parts"][0]["params"]["pitch_deg"], 35.0, 2.0), c["parts"][0]["params"]


def test_sparse_wave_is_not_a_roof():
    """1.5 m of sag over a few metres is many times normal_rms 0.05 m. Not a plane."""
    P = _sparse_lattice("wave", noise=0.0)
    c = sc.build_card(P, "b01", dict(sc.DEFAULTS))
    assert c["parts"] == [], (c["parts"], c["needs_review"])
    assert c.get("graph", {}).get("planes", []) == [], c.get("graph")
    assert c["fit"]["roof_points_in_planes"] == 0.0, c.get("fit")


def test_negative_box_is_a_value():
    """a coordinate list that starts with '-' is a value. The old parse exited 2."""
    assert sc.bind_numeric_values(["--box", "-2,-1,2,3"]) == ["--box=-2,-1,2,3"]
    assert sc.bind_numeric_values(["--ground-z", "-11.4"]) == ["--ground-z=-11.4"]
    assert sc.bind_numeric_values(["--box", "0,0,1,1"]) == ["--box", "0,0,1,1"]
    with tempfile.TemporaryDirectory() as tmp:
        n = 40
        xs = np.linspace(-1.5, 1.5, n, dtype=np.float32)
        ys = np.linspace(-0.5, 0.5, n, dtype=np.float32)
        P = np.column_stack([xs, ys, np.zeros(n, np.float32)])
        path = Path(tmp) / "c.ply"
        with open(path, "wb") as fh:
            fh.write(b"ply\nformat binary_little_endian 1.0\nelement vertex %d\n"
                     b"property float x\nproperty float y\nproperty float z\nend_header\n" % n)
            fh.write(np.ascontiguousarray(P).tobytes())
        for flag, name in ((["--box", "-2,-1,2,3"], "a.json"), (["--box=-2,-1,2,3"], "b.json")):
            out = Path(tmp) / name
            try:
                rc = sc.main(["--cloud", str(path), *flag, "--id", "b01", "--out", str(out)])
            except SystemExit as exc:
                rc = exc.code
            assert rc != 2, (flag, rc)
            assert out.is_file(), flag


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
            print("  FAIL ", t.__name__, type(exc).__name__, str(exc)[:600])
    print("ALL PASSED" if not bad else f"FAILED: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    sys.exit(main())
