#!/usr/bin/env python3
"""Structure card from a cloud, and the model checked against it.

    python tests/test_structure_card.py [--blender /path/to/blender] [--dump cards.json]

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

os.environ["OMP_NUM_THREADS"] = "1"

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts"))
import structure_card as sc  # noqa: E402

STAGED = ROOT / ".claude" / "skills" / "360-staged-modelling" / "scripts"
GATE_DIR = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
BLENDER = None


def _rng(seed):
    return np.random.default_rng(seed)


def sample_quad(p0, p1, p2, dens, *, rng):
    """parallelogram p0 + s(p1-p0) + t(p2-p0) sampled at dens points / m2."""
    a, b = np.subtract(p1, p0), np.subtract(p2, p0)
    area = np.linalg.norm(np.cross(a, b))
    n = max(3, int(area * dens))
    s, t = rng.random(n), rng.random(n)
    return np.asarray(p0) + s[:, None] * a + t[:, None] * b


def sample_tri(p0, p1, p2, dens, *, rng):
    Q = sample_quad(p0, p1, p2, dens, rng=rng)
    s = (Q - p0)
    a, b = np.subtract(p1, p0), np.subtract(p2, p0)
    M = np.linalg.lstsq(np.c_[a, b], s.T, rcond=None)[0].T
    return Q[M.sum(1) <= 1]


def house(cx, cy, yaw, L, W, wall_h, pitch, kind="gable", ov=0.4, ground=0.0, dens=60, *, rng):
    """cloud of one volume: walls (to wall_h), roof planes with overhang ov, in world coords."""
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))

    def w(u, v, z):
        return (cx + u * c - v * s, cy + u * s + v * c, ground + z)
    hl, hw = L / 2, W / 2
    t = math.tan(math.radians(pitch))
    pts = []
    for (u0, v0), (u1, v1) in (((-hl, -hw), (hl, -hw)), ((hl, -hw), (hl, hw)), ((hl, hw), (-hl, hw)), ((-hl, hw), (-hl, -hw))):
        pts.append(sample_quad(w(u0, v0, 0), w(u1, v1, 0), w(u0, v0, wall_h), dens / 3, rng=rng))
    ze = wall_h - ov * t
    if kind == "flat":
        pts.append(sample_quad(w(-hl, -hw, wall_h), w(hl, -hw, wall_h), w(-hl, hw, wall_h), dens, rng=rng))
    elif kind == "shed":
        zt = wall_h + W * t
        pts.append(sample_quad(w(-hl - ov, -hw - ov, ze), w(hl + ov, -hw - ov, ze), w(-hl - ov, hw, zt), dens, rng=rng))
    elif kind == "gable":
        zr = wall_h + hw * t
        for sgn in (-1, 1):
            pts.append(sample_quad(w(-hl - ov, sgn * (hw + ov), ze), w(hl + ov, sgn * (hw + ov), ze),
                                   w(-hl - ov, 0, zr), dens, rng=rng))
    elif kind == "hip":
        zr = wall_h + hw * t
        r = hl - hw
        for sgn in (-1, 1):
            Q = sample_quad(w(-hl - ov, sgn * (hw + ov), ze), w(hl + ov, sgn * (hw + ov), ze), w(-hl - ov, 0, zr), dens, rng=rng)
            pts.append(Q)
        # trim the long sides to trapezoids (wide at the eave, ridge shorter by the width) and add the hip ends.
        # same plan as roof_kit.gable_house(hip=True): at local y the half-length is r + |y|.
        P = np.concatenate(pts[-2:])
        loc = np.c_[(P[:, 0] - cx) * c + (P[:, 1] - cy) * s, -(P[:, 0] - cx) * s + (P[:, 1] - cy) * c]
        keep = np.abs(loc[:, 0]) <= r + np.abs(loc[:, 1])
        pts[-2:] = [P[keep]]
        for sgn in (-1, 1):
            pts.append(sample_tri(w(sgn * (hl + ov), -hw - ov, ze), w(sgn * (hl + ov), hw + ov, ze), w(sgn * r, 0, zr), dens, rng=rng))
    return np.concatenate(pts)


def scene(*vols, extent=40.0, sigma=0.02, rng):
    n = int(extent ** 2 * 8)
    g = np.c_[rng.uniform(-extent / 2, extent / 2, (n, 2)), np.zeros(n)]
    P = np.concatenate([g] + list(vols))
    return P + rng.normal(0, sigma, P.shape)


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
    c = card_of(scene(house(2, 1, 30, 10, 6, 3.0, 35, rng=_rng(11)), rng=_rng(12)))
    assert kits(c) == ["building.gable"], kits(c)
    p = c["parts"][0]["params"]
    assert near(p["pitch_deg"], 35, 2) and yaw_near(p["yaw_deg"], 30, 3), p
    assert near(p["length"], 10, 0.4) and near(p["width"], 6, 0.4) and near(p["wall_h"], 3.0, 0.4), p
    assert near(p["eave_over"], 0.4, 0.25), p
    assert near(p["eave_over"], 0.4, 0.1), p          # B4: the eave stays on its slope (was 0.124 m)


def test_hip_and_flat():
    c = card_of(scene(house(0, 0, -20, 12, 7, 3.0, 30, kind="hip", rng=_rng(21)), rng=_rng(22)))
    assert kits(c) == ["building.hip"], (kits(c), c["graph"]["edges"])
    c = card_of(scene(house(0, 0, 10, 9, 7, 4.0, 0, kind="flat", rng=_rng(23)), rng=_rng(24)))
    assert kits(c) == ["building.flat"], kits(c)
    assert near(c["parts"][0]["params"]["wall_h"], 4.0 - 0.15, 0.3), c["parts"][0]["params"]


def test_gable_with_outshot_and_stepped_flats():
    main = house(0, 0, 0, 10, 6, 4.0, 40, rng=_rng(31))
    lean = house(0, -4.6, 0, 8, 3, 2.2, 15, kind="shed", rng=_rng(32))
    c = card_of(scene(main, lean, rng=_rng(33)))
    assert kits(c) == ["building.gable", "building.outshot"], kits(c)
    out = next(p for p in c["parts"] if p["kit"] == "building.outshot")
    assert out["parent"] == next(p["id"] for p in c["parts"] if p["kit"] == "building.gable") and out["joint"] == "contact"
    c = card_of(scene(house(-4, 0, 0, 8, 8, 6.0, 0, kind="flat", rng=_rng(34)),
                      house(4.5, 0, 0, 8, 8, 3.0, 0, kind="flat", rng=_rng(35)), rng=_rng(36)))
    assert kits(c) == ["building.flat", "building.flat"], kits(c)


def test_l_plan_is_needs_review():
    a = house(0, 0, 0, 12, 6, 3.0, 35, rng=_rng(41))
    b = house(4.5, 6, 90, 9, 6, 3.0, 35, rng=_rng(42))
    P = scene(a, b, rng=_rng(43))
    c = card_of(P)
    assert "needs-review" in kits(c) or len(c["needs_review"]) > 0, (kits(c), c["graph"]["edges"])


def test_schema_and_review_flag():
    c = card_of(scene(house(0, 0, 0, 8, 6, 3.0, 30, rng=_rng(51)), rng=_rng(52)))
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
        P = _rng(61).uniform(-50, 50, (5000, 3)).astype(np.float32)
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
    c = card_of(scene(house(2, 1, 30, 12, 6, 3.0, 35, rng=_rng(71)), rng=_rng(72)))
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


def test_opposed_sheds_are_flagged():
    """a gable whose ridge band the cloud lost reads as two sheds rising toward each other: flagged, never trusted."""
    P = house(0, 0, 0, 10, 6, 3.0, 35, rng=_rng(81))
    P = P[~((np.abs(P[:, 1]) < 0.8) & (P[:, 2] > 3.3))]
    c = card_of(scene(P, rng=_rng(82)))
    assert kits(c) == ["building.shed", "building.shed"], kits(c)
    assert any("opposed sheds" in f for f in c["needs_review"]), c["needs_review"]


def test_small_patches_are_not_parts():
    """a chimney-sized block on a gable roof is a minor patch, not a volume."""
    chim = sample_quad((1, 1, 4.6), (2.2, 1, 4.6), (1, 2.2, 4.6), 60, rng=_rng(83))
    c = card_of(scene(house(0, 0, 0, 10, 6, 3.0, 35, rng=_rng(84)), chim, rng=_rng(85)))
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
    assert kc.checker_for("building.dome") is None and kc.checker_for("vehicle.car") is None
    kc.register("demo", "demo_check", "demo_rules", ["demo.box"])
    assert kc.checker_for("demo.box")["rules"] == "demo_rules"
    del kc.REGISTRY["demo"]


def test_review_pause_holds_unapproved_cards():
    sys.path.insert(0, str(GATE_DIR))
    import factory_runner as fr
    with tempfile.TemporaryDirectory() as tmp:
        cfg = {"structure": {"review_pause": True}}
        assert fr.card_hold(cfg, tmp) is None                          # no card: nothing to hold on
        card = sc.build_card(scene(house(0, 0, 0, 10, 6, 3.0, 35, rng=_rng(91)), rng=_rng(92)), "b01", dict(sc.DEFAULTS))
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


def _card_bytes(card):
    body = json.loads(json.dumps(card))
    body.pop("timing_s", None)
    return json.dumps(body, indent=1).encode("utf-8")


def _no_wrong_kit(card, allowed):
    return [p["kit"] for p in card["parts"] if p["kit"] and p["kit"] not in allowed]


def _gable_numbers(card, overhang_tol=0.25):
    assert kits(card) == ["building.gable"], kits(card)
    p = card["parts"][0]["params"]
    assert near(p["pitch_deg"], 35, 2) and yaw_near(p["yaw_deg"], 30, 3), p
    assert near(p["length"], 10, 0.4) and near(p["width"], 6, 0.4) and near(p["wall_h"], 3.0, 0.4), p
    assert near(p["eave_over"], 0.4, overhang_tol), p


def _hip_kit(card):
    assert kits(card) == ["building.hip"], kits(card)


def _flat_numbers(card):
    assert kits(card) == ["building.flat"], kits(card)
    assert near(card["parts"][0]["params"]["wall_h"], 4.0 - 0.15, 0.3), card["parts"][0]["params"]


def _outshot_numbers(card):
    assert kits(card) == ["building.gable", "building.outshot"], kits(card)
    out = next(p for p in card["parts"] if p["kit"] == "building.outshot")
    parent = next(p["id"] for p in card["parts"] if p["kit"] == "building.gable")
    assert out["parent"] == parent and out["joint"] == "contact"


def _stepped_kits(card):
    assert kits(card) == ["building.flat", "building.flat"], kits(card)


def _fixture_clouds():
    """Same houses as the single-sample tests. Each call takes the generator it is given."""
    def gable(rng):
        return (house(2, 1, 30, 10, 6, 3.0, 35, rng=rng),)

    def hip(rng):
        return (house(0, 0, -20, 12, 7, 3.0, 30, kind="hip", rng=rng),)

    def flat(rng):
        return (house(0, 0, 10, 9, 7, 4.0, 0, kind="flat", rng=rng),)

    def outshot(rng):
        return (house(0, 0, 0, 10, 6, 4.0, 40, rng=rng),
                house(0, -4.6, 0, 8, 3, 2.2, 15, kind="shed", rng=rng))

    def stepped(rng):
        return (house(-4, 0, 0, 8, 8, 6.0, 0, kind="flat", rng=rng),
                house(4.5, 0, 0, 8, 8, 3.0, 0, kind="flat", rng=rng))

    return (
        ("gable", gable, ["building.gable"], {"building.gable"}, _gable_numbers),
        ("hip", hip, ["building.hip"], {"building.hip"}, _hip_kit),
        ("flat", flat, ["building.flat"], {"building.flat"}, _flat_numbers),
        ("outshot", outshot, ["building.gable", "building.outshot"], {"building.gable", "building.outshot"}, _outshot_numbers),
        ("stepped", stepped, ["building.flat", "building.flat"], {"building.flat"}, _stepped_kits),
    )


def test_deterministic():
    """G4: two runs, same structure.json except timing_s (a clock)."""
    P = scene(house(2, 1, 30, 10, 6, 3.0, 35, rng=np.random.default_rng(4)),
              rng=np.random.default_rng(5))
    first = card_of(P)
    assert "timing_s" in first
    assert _card_bytes(first) == _card_bytes(card_of(P))


def test_known_bad_noise_above_fixed_limit_finds_planes():
    """B1: noise above the old fixed residual limit must still name the gable. plane-detection-open3d.md."""
    P = scene(house(2, 1, 30, 10, 6, 3.0, 35, rng=np.random.default_rng(7)),
              rng=np.random.default_rng(8), sigma=0.07)
    assert kits(card_of(P)) == ["building.gable"]


def test_missing_open3d_exits_2():
    """G6: a missing Open3D import exits 2 and names the install line. Both scripts."""
    import builtins
    import io

    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "open3d" or name.startswith("open3d."):
            raise ImportError("blocked for test")
        return real_import(name, *args, **kwargs)

    saved = {}
    for key in list(sys.modules):
        if key == "open3d" or key.startswith("open3d."):
            saved[key] = sys.modules.pop(key)
    builtins.__import__ = blocked
    old_err = sys.stderr
    try:
        err = io.StringIO()
        sys.stderr = err
        try:
            sc.main(["--cloud", "x.ply", "--box", "0,0,1,1", "--out", "y.json"])
        except SystemExit as exc:
            assert exc.code == 2, exc.code
        else:
            raise AssertionError("structure_card.main did not exit")
        assert "pip install open3d" in err.getvalue(), err.getvalue()

        interior = ROOT / ".claude" / "skills" / "360-interior" / "scripts"
        sys.path.insert(0, str(interior))
        import room_planes
        err = io.StringIO()
        sys.stderr = err
        try:
            room_planes.main(["--points", "nope.npz"])
        except SystemExit as exc:
            assert exc.code == 2, exc.code
        else:
            raise AssertionError("room_planes.main did not exit")
        assert "pip install open3d" in err.getvalue(), err.getvalue()
    finally:
        sys.stderr = old_err
        builtins.__import__ = real_import
        sys.modules.update(saved)


def test_noise_sweep():
    """Noise sweep: same kits at 2, 5, 7 and 10 cm. At 15 cm the right kit or needs-review, never a wrong kit."""
    for i, (name, make, expected, allowed, check) in enumerate(_fixture_clouds()):
        for j, sigma in enumerate((0.02, 0.05, 0.07, 0.10, 0.15)):
            vols = make(np.random.default_rng(1000 + 10 * i + j))
            P = scene(*vols, rng=np.random.default_rng(2000 + 10 * i + j), sigma=sigma)
            card = card_of(P)
            wrong = _no_wrong_kit(card, allowed)
            assert not wrong, (name, sigma, wrong, kits(card))
            if sigma < 0.15:
                assert kits(card) == expected, (name, sigma, kits(card), card["needs_review"])
                check(card)
            else:
                reviewed = "needs-review" in kits(card) or bool(card["needs_review"])
                assert kits(card) == expected or reviewed, (name, sigma, kits(card), card["needs_review"])


def _kit_fixtures():
    """G2 shapes. eave is the symmetric overhang (gable and hip). A square has no unique yaw.

    The outshot part is built as a shed. volume_part stores half the mean side overhang for a
    shed, and attach_outshots does not recompute it, so that part is not checked against ov.
    """
    return (
        ("gable",
         lambda rng: (house(2, 1, 30, 10, 6, 3.0, 35, rng=rng),),
         ["building.gable"],
         [{"kit": "building.gable", "pitch": 35, "yaw": 30, "length": 10, "width": 6, "eave": 0.4, "cx": 2}]),
        ("hip",
         lambda rng: (house(0, 0, -20, 12, 7, 3.0, 30, kind="hip", rng=rng),),
         ["building.hip"],
         [{"kit": "building.hip", "pitch": 30, "yaw": -20, "length": 12, "width": 7, "eave": 0.4, "cx": 0}]),
        ("flat",
         lambda rng: (house(0, 0, 10, 9, 7, 4.0, 0, kind="flat", rng=rng),),
         ["building.flat"],
         [{"kit": "building.flat", "yaw": 10, "length": 9, "width": 7, "wall_h": 4.0 - 0.15, "cx": 0}]),
        ("outshot",
         lambda rng: (house(0, 0, 0, 10, 6, 4.0, 40, rng=rng),
                      house(0, -4.6, 0, 8, 3, 2.2, 15, kind="shed", rng=rng)),
         ["building.gable", "building.outshot"],
         [{"kit": "building.gable", "pitch": 40, "yaw": 0, "length": 10, "width": 6, "eave": 0.4, "cx": 0},
          {"kit": "building.outshot", "pitch": 15, "yaw": 0, "length": 8, "width": 3, "cx": 0, "cy": -4.6}]),
        ("stepped",
         lambda rng: (house(-4, 0, 0, 8, 8, 6.0, 0, kind="flat", rng=rng),
                      house(4.5, 0, 0, 8, 8, 3.0, 0, kind="flat", rng=rng)),
         ["building.flat", "building.flat"],
         [{"kit": "building.flat", "length": 8, "width": 8, "wall_h": 6.0 - 0.15, "cx": -4},
          {"kit": "building.flat", "length": 8, "width": 8, "wall_h": 3.0 - 0.15, "cx": 4.5}]),
    )


def _check_shape(card, expected, parts, eave_tol):
    assert kits(card) == expected, (kits(card), card.get("needs_review"))
    got = sorted(card["parts"], key=lambda p: (p["kit"] or "", p["params"].get("cx", 0), p["params"].get("cy", 0)))
    want = sorted(parts, key=lambda d: (d["kit"], d.get("cx", 0), d.get("cy", 0)))
    assert len(got) == len(want), (kits(card), want)
    for g, w in zip(got, want):
        p = g["params"]
        assert g["kit"] == w["kit"], (g["kit"], w["kit"])
        if "pitch" in w:
            assert near(p["pitch_deg"], w["pitch"], 2), p
        if "yaw" in w and abs(w["length"] - w["width"]) > 0.4:
            assert yaw_near(p["yaw_deg"], w["yaw"], 3), p
        assert near(p["length"], w["length"], 0.4) and near(p["width"], w["width"], 0.4), p
        if "wall_h" in w:
            assert near(p["wall_h"], w["wall_h"], 0.4), p
        if "eave" in w:
            assert near(p["eave_over"], w["eave"], eave_tol), p


def test_shapes_on_five_seeds():
    """G2: every kit fixture on 5 seeds at 2 cm and 7 cm. plane-detection-rootcause.md."""
    for i, (name, make, expected, parts) in enumerate(_kit_fixtures()):
        for s in range(5):
            for k, (sigma, eave_tol) in enumerate(((0.02, 0.1), (0.07, 0.25))):
                vols = make(_rng(2000 + 100 * i + s))
                card = card_of(scene(*vols, rng=_rng(3000 + 100 * i + 10 * s + k), sigma=sigma))
                try:
                    _check_shape(card, expected, parts, eave_tol)
                except AssertionError as exc:
                    raise AssertionError(f"{name} seed {s} sigma {sigma}: {exc}") from exc


def test_overhang_sweep():
    """G3: eave_over within 0.1 m of ov for a gable and a hip. plane-detection-rootcause.md."""
    for i, ov in enumerate((0.0, 0.4, 0.8)):
        for j, kind in enumerate(("gable", "hip")):
            h = house(0, 0, 15, 10, 6, 3.0, 35, kind=kind, ov=ov, rng=_rng(4000 + 10 * i + j))
            c = card_of(scene(h, rng=_rng(4100 + 10 * i + j), sigma=0.02))
            assert kits(c) == [f"building.{kind}"], (kind, ov, kits(c), c.get("needs_review"))
            assert near(c["parts"][0]["params"]["eave_over"], ov, 0.1), (kind, ov, c["parts"][0]["params"])


def test_fixture_card_does_not_depend_on_order():
    """G1: a fixture is unchanged when another fixture is built between two calls. No module RNG."""
    assert "RNG" not in globals()

    def gable():
        return _card_bytes(card_of(scene(house(2, 1, 30, 10, 6, 3.0, 35, rng=_rng(101)), rng=_rng(102))))

    first = gable()
    card_of(scene(house(0, 0, -20, 12, 7, 3.0, 30, kind="hip", rng=_rng(103)), rng=_rng(104)))
    assert gable() == first


def test_known_bad_fixture_without_generator():
    """B5: house() or scene() without rng raises TypeError. plane-detection-rootcause.md."""
    for fn in (lambda: house(0, 0, 0, 10, 6, 3.0, 35),
               lambda: scene(np.zeros((4, 3))),
               lambda: sample_quad((0, 0, 0), (1, 0, 0), (0, 1, 0), 10)):
        try:
            fn()
        except TypeError:
            continue
        raise AssertionError("missing rng did not raise TypeError")


def _smaller_plane_extent(Q, n):
    n = np.asarray(n, float)
    n = n / (np.linalg.norm(n) or 1.0)
    tmp = np.array([1.0, 0.0, 0.0]) if abs(float(n[0])) < 0.9 else np.array([0.0, 1.0, 0.0])
    ax = np.cross(n, tmp)
    ax = ax / (np.linalg.norm(ax) or 1.0)
    ay = np.cross(n, ax)
    if len(Q) < 2:
        return 0.0
    u, v = Q @ ax, Q @ ay
    du = (np.percentile(u, 98) - np.percentile(u, 2)) / 0.96
    dv = (np.percentile(v, 98) - np.percentile(v, 2)) / 0.96
    return float(min(du, dv))


def _assert_min_edge(P):
    """B7: no returned plane is thinner than the roof min_edge. plane-detection-rootcause.md."""
    import planes_o3d
    R = sc.top_points(P, sc.ground_level(P), dict(sc.DEFAULTS))
    min_edge = float(planes_o3d.ROOF["min_edge"])
    for p in planes_o3d.detect(R, "roof", split_deg=sc.DEFAULTS["merge_deg"]):
        ext = _smaller_plane_extent(R[p["idx"]], p["n"])
        assert ext + 1e-6 >= min_edge, (ext, int(len(p["idx"])))


def _edge_types(card):
    return [e["type"] for e in card.get("graph", {}).get("edges", [])]


def test_known_bad_fold_is_not_one_plane():
    """B6: a symmetric gable is two slopes and one ridge, never a flat. plane-detection-rootcause.md."""
    for i, pitch in enumerate((10, 20, 35, 50)):
        h = house(0, 0, 0, 10, 6, 3.0, pitch, rng=_rng(5000 + i))
        c = card_of(scene(h, rng=_rng(5100 + i), sigma=0.02))
        assert "building.flat" not in kits(c), (pitch, kits(c))
        sloped = [p for p in c["graph"]["planes"] if p["tilt_deg"] >= sc.DEFAULTS["flat_deg"]]
        ridges = [t for t in _edge_types(c) if t == "ridge"]
        assert len(sloped) == 2 and len(ridges) == 1, (pitch, c["graph"], kits(c))


def test_known_bad_no_ridge_strip():
    """B7: one gable ridge; a hip has one ridge and four hips, at sigma <= 0.10 m, over 5 seeds."""
    for s in range(5):
        for k, sigma in enumerate((0.02, 0.05, 0.07, 0.10)):
            g = scene(house(2, 1, 30, 10, 6, 3.0, 35, rng=_rng(7000 + s)),
                      rng=_rng(7100 + 10 * s + k), sigma=sigma)
            cg = card_of(g)
            _assert_min_edge(g)
            assert _edge_types(cg).count("ridge") == 1, (s, sigma, _edge_types(cg), kits(cg))
            h = scene(house(0, 0, -20, 12, 7, 3.0, 30, kind="hip", rng=_rng(8000 + s)),
                      rng=_rng(8100 + 10 * s + k), sigma=sigma)
            ch = card_of(h)
            _assert_min_edge(h)
            types = _edge_types(ch)
            assert types.count("ridge") == 1 and types.count("hip") == 4, (s, sigma, types, kits(ch))


def test_known_bad_chimney_is_not_a_part():
    """B8: a lid of at most 1.5 m2 stays a minor patch. The gable kit stays. plane-detection-rootcause.md."""
    for s in range(5):
        chim = sample_quad((1, 1, 4.6), (2.2, 1, 4.6), (1, 2.2, 4.6), 60, rng=_rng(9000 + s))
        h = house(0, 0, 0, 10, 6, 3.0, 35, rng=_rng(9100 + s))
        c = card_of(scene(h, chim, rng=_rng(9200 + s)))
        assert kits(c) == ["building.gable"], (s, kits(c), c.get("minor_patches"))
        assert c["minor_patches"], (s, c.get("minor_patches"), c["graph"]["planes"])


def fixture_dump():
    """One seeded cloud per kit fixture for the cross-OS compare (G5)."""
    out = {}
    for i, (name, make, _expected, _parts) in enumerate(_kit_fixtures()):
        vols = make(_rng(2000 + 100 * i))
        c = card_of(scene(*vols, rng=_rng(3000 + 100 * i), sigma=0.02))
        out[name] = {
            "kits": [p["kit"] for p in c["parts"]],
            "params": [p["params"] for p in c["parts"]],
            "planes": c.get("graph", {}).get("planes", []),
        }
    return out


def main():
    global BLENDER
    dump = None
    if "--dump" in sys.argv:
        dump = sys.argv[sys.argv.index("--dump") + 1]
    if "--blender" in sys.argv:
        BLENDER = sys.argv[sys.argv.index("--blender") + 1]
    if dump:
        Path(dump).write_text(json.dumps(fixture_dump(), indent=1), encoding="utf-8")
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
