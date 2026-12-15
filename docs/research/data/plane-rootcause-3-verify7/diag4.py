"""Diagnostic for plane-detection-rootcause-3.md section 7 (C0, C1, P5-P9). Writes nothing in the repo."""
import sys
from pathlib import Path

import numpy as np

REPO, OUT = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(REPO / "tests"))
import test_structure_card as T  # noqa: E402  (puts the outline-fit scripts on sys.path)
import structure_card as sc  # noqa: E402
import planes_o3d as po  # noqa: E402


def load(name, ns):
    path = OUT / name
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), ns)


ORIG = (po.detect, po._reassign_and_refit, sc.volume_part)
load("m1_patch.py", po.__dict__)
M1 = po._reassign_and_refit
load("m4_patch.py", po.__dict__)
M4 = po.detect
load("m5_patch.py", sc.__dict__)
M5 = sc.volume_part
O = dict(sc.DEFAULTS)
SIGMAS = (0.02, 0.05, 0.07, 0.10, 0.15)


def use(v):
    """today, m4off (M4 code, both switches off), m1, m14, m145, m5 (today plus M5)."""
    po.detect = M4 if v in ("m4off", "m14", "m145") else ORIG[0]
    po._reassign_and_refit = M1 if v in ("m1", "m14", "m145") else ORIG[1]
    po.M4_COMPAT = po.M4_CONTINUE = v != "m4off"
    sc.volume_part = M5 if v in ("m5", "m145") else ORIG[2]


def card(P, v):
    use(v)
    return T.card_of(P)


def show_parts(c):
    for p in c["parts"]:
        q = p["params"]
        print("    %s cx %s cy %s yaw %s L %s W %s eave %s roofW %s" % (
            p["kit"], q.get("cx"), q.get("cy"), q.get("yaw_deg"), q.get("length"), q.get("width"),
            q.get("eave_over"), p["fit"].get("roof_width")))


def lean_to_kept():
    return any(r["verdict"] == "kept" and r.get("tilt") is not None and abs(r["tilt"] - 15.0) <= 2.0
               for r in po.DETECT_TRACE)


def show_trace(tag):
    for r in po.DETECT_TRACE:
        low = ""
        xyz = r.get("xyz")
        if xyz is not None:
            below = xyz[:, 1] < -3.5
            med = round(float(np.median(xyz[below, 1])), 2) if below.any() else None
            low = "; members below y -3.5: %d (median y %s)" % (int(below.sum()), med)
        print("   %s #%d tilt %s inliers %d core %s b_p %s members %s kept_out %s extent %s n_full %s -> %s%s" % (
            tag, r["attempt"], r.get("tilt"), r["inliers"], r.get("core"), r.get("b_p"), r.get("members"),
            r.get("kept_out"), r.get("extent"), r.get("n_full"), r["verdict"], low))


OUT_FIX = T._fixture_clouds()[3][1]
OUT_KIT = T._kit_fixtures()[3][1]
STEP_KIT = T._kit_fixtures()[4][1]

print("== C0, C1, P5, P6: outshot at sigma 0.15 (noise-sweep cloud, sweep seeds 0-19)")
clouds = [("noise sweep 0.15", T.scene(*OUT_FIX(np.random.default_rng(1034)),
                                       rng=np.random.default_rng(2034), sigma=0.15))]
clouds += [("sweep seed %d 0.15" % s, T.scene(*OUT_KIT(np.random.default_rng(10300 + s)),
                                              rng=np.random.default_rng(50340 + s), sigma=0.15))
           for s in range(20)]
for tag, P in clouds:
    today = card(P, "today")
    off = card(P, "m4off")
    print("%s: C0 same card %s" % (tag, T._card_bytes(today) == T._card_bytes(off)))
    print("  today kits %s needs_review %s lean-to kept %s" % (T.kits(today), today["needs_review"], lean_to_kept()))
    show_trace("today")
    m1 = card(P, "m1")
    print("  M1 kits %s needs_review %s" % (T.kits(m1), m1["needs_review"]))
    m14 = card(P, "m14")
    print("  M1+M4 kits %s needs_review %s lean-to kept %s" % (T.kits(m14), m14["needs_review"], lean_to_kept()))
    show_trace("m14")
    m145 = card(P, "m145")
    print("  M1+M4+M5 kits %s needs_review %s" % (T.kits(m145), m145["needs_review"]))
    show_parts(m145)

print("== P7: stepped flats, G2 seeds 0-4")
for s in range(5):
    for k, sigma in enumerate((0.02, 0.07)):
        P = T.scene(*STEP_KIT(T._rng(2400 + s)), rng=T._rng(3400 + 10 * s + k), sigma=sigma)
        for v in ("today", "m5", "m145"):
            c = card(P, v)
            print("stepped seed %d sigma %.2f %s: kits %s" % (s, sigma, v, T.kits(c)))
            show_parts(c)

print("== P7: gap family, sigma 0.02, seeds 0-4")
for gi, gap in enumerate((0.0, 0.25, 0.5, 1.0)):
    for s in range(5):
        vols = (T.house(-4, 0, 0, 8, 8, 6.0, 0, kind="flat", rng=T._rng(7000 + 10 * gi + s)),
                T.house(4 + gap, 0, 0, 8, 8, 3.0, 0, kind="flat", rng=T._rng(7100 + 10 * gi + s)))
        P = T.scene(*vols, rng=T._rng(7200 + 10 * gi + s), sigma=0.02)
        for v in ("today", "m5"):
            c = card(P, v)
            print("gap %.2f seed %d %s: kits %s" % (gap, s, v, T.kits(c)))
            show_parts(c)

print("== P8: eave_over, outshot sweep sigma 0.05, seeds 0-19")
for s in range(20):
    P = T.scene(*OUT_KIT(np.random.default_rng(10300 + s)), rng=np.random.default_rng(50310 + s), sigma=0.05)
    for v in ("today", "m145"):
        c = card(P, v)
        for p in c["parts"]:
            if p["kit"] == "building.gable":
                q = p["params"]
                print("seed %d %s: eave_over %s width %s roof_width %s" % (
                    s, v, q.get("eave_over"), q.get("width"), p["fit"].get("roof_width")))

print("== P9: M1 fallback share with M1+M4, outshot sweep seeds 0-4")
o3d = po.require_open3d()
up = np.asarray(po.ROOF["up"], float)
for si, sigma in enumerate(SIGMAS):
    shares = []
    for s in range(5):
        P = T.scene(*OUT_KIT(np.random.default_rng(10300 + s)), rng=np.random.default_rng(50300 + 10 * si + s),
                    sigma=sigma)
        use("m14")
        R = sc.top_points(P, sc.ground_level(P), O)
        planes = sc.roof_planes(R, O)
        if not planes:
            shares.append(None)
            continue
        M = po._m1_normals(o3d, R, up)
        inband = np.column_stack([np.abs(R @ p[0] + p[1]) <= p[3] for p in planes])
        agree = np.column_stack([np.abs(M @ p[0]) >= po._M1_COS for p in planes])
        fallback = inband.any(1) & ~(inband & agree).any(1)
        shares.append(round(100.0 * float(fallback.sum()) / max(1, int(inband.any(1).sum())), 1))
    print("sigma %.2f: fallback share %% of in-band roof points, seeds 0-4: %s" % (sigma, shares))
