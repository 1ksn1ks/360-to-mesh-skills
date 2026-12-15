#!/usr/bin/env python3
"""Synthetic measures for a low wall, a sign, a bollard, a bench and a kerb ramp.

    python tests/test_street_measure.py

Known-good must pass and known-bad must not come back clean. Points and cameras
are generated here. docs/research/street-measure.md lists the rules.
"""
import os
import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
_spec = spec_from_file_location("street_measure", ROOT / "site" / "street_measure.py")
sm = module_from_spec(_spec)
_spec.loader.exec_module(sm)

FAR = [{"xyz": [0.0, 0.0, 10.0]}, {"xyz": [10.0, 0.0, 10.0]}, {"xyz": [0.0, 12.0, 10.0]}]
CLOSE = [{"xyz": [0.0, 0.0, 5.0]}, {"xyz": [1.0, 0.0, 5.0]}, {"xyz": [0.0, 1.0, 5.0]}]
SHARE = 0.80
FACE = {"file": "face.svg", "licence": "CC0"}


def yaw_close(got, want, tol=1.0):
    if got is None or want is None:
        return False
    span = abs(got - want) % 180.0
    return min(span, 180.0 - span) <= tol


def near(got, want, tol=0.05):
    return abs(float(got) - float(want)) < tol


def sheet(origin, step_u, step_v, nu, nv):
    ii, jj = np.meshgrid(np.arange(nu), np.arange(nv), indexing="ij")
    origin = np.asarray(origin, dtype=np.float64)
    return origin + ii.reshape(-1, 1) * step_u + jj.reshape(-1, 1) * step_v


def wall_cloud(z0=0.0, height=0.8, faces=2, length=4.0):
    nu = int(round(length / 0.05)) + 1
    nv = int(round(height / 0.05)) + 1
    step_u = np.array([0.05, 0.0, 0.0])
    step_v = np.array([0.0, 0.0, 0.05])
    parts = [sheet((0.0, 0.0, z0), step_u, step_v, nu, nv)]
    if faces == 2:
        parts.append(sheet((0.0, 0.2, z0), step_u, step_v, nu, nv))
    return np.vstack(parts)


def cylinder(cx, cy, radius, height, n_ang=24, n_z=21):
    ang = np.linspace(0.0, 2.0 * np.pi, n_ang, endpoint=False)
    zs = np.linspace(0.0, height, n_z)
    aa, zz = np.meshgrid(ang, zs, indexing="ij")
    x = cx + radius * np.cos(aa)
    y = cy + radius * np.sin(aa)
    return np.column_stack([x.ravel(), y.ravel(), zz.ravel()])


def bench_cloud(x0, y0):
    xs = np.arange(0.0, 1.4 + 1e-9, 0.05)
    ys = np.arange(0.0, 0.5 + 1e-9, 0.05)
    xx, yy = np.meshgrid(xs, ys, indexing="ij")
    seat = np.column_stack([x0 + xx.ravel(), y0 + yy.ravel(), np.full(xx.size, 0.45)])
    legs = []
    for dx, dy in ((0.0, 0.0), (1.4, 0.0), (0.0, 0.5), (1.4, 0.5)):
        for z in np.linspace(0.0, 0.45, 8, endpoint=False):
            legs.append((x0 + dx, y0 + dy, z))
    return np.vstack([seat, np.asarray(legs, dtype=np.float64)])


def ramp_cloud(drop=True):
    pts = []
    stop = 8.01 if drop else 6.01
    for x in np.arange(0.0, min(6.01, stop), 0.1):
        for y in (-0.2, 0.0, 0.2):
            pts.append((x, y, 0.0))
        pts.append((x, 0.5, 0.15))
        pts.append((x, 0.6, 0.15))
    if drop:
        for x in np.arange(6.1, 8.01, 0.1):
            for y in (-0.2, 0.0, 0.2, 0.5, 0.6):
                pts.append((x, y, 0.02))
    return np.asarray(pts, dtype=np.float64)


def sign_rays():
    cams = np.array([[0.0, -8.0, 2.0], [8.0, 1.0, 3.0], [-3.0, 9.0, 4.0]], dtype=np.float64)
    tracks = []
    for i in range(13):
        for j in range(17):
            point = np.array([0.0, -0.3 + i * 0.05, 1.5 + j * 0.05])
            tracks.append((cams, point - cams))
    return tracks


def two_frames():
    return FAR[:2]


def test_wall_two_faces():
    # docs/research/street-measure.md known-good: both faces, swept, on the support.
    card = sm.fit_wall(wall_cloud(), support_z=0.0, frames=FAR, share=SHARE)
    assert card["schema"] == "structure-card/1" and card["kit"] == "site.wall"
    assert card["needs_review"] is None, card
    params = card["params"]
    assert near(params["thickness"], 0.2), params
    assert near(params["height"], 0.8), params
    assert params["residual"] is not None and params["residual"] < 0.05
    assert yaw_close(params["yaw"], 0.0), params["yaw"]
    assert near(params["position"][0], 2.0) and near(params["position"][1], 0.1)
    assert near(params["position"][2], 0.0)
    assert params["gap"] is not None and params["gap"] <= 0.05
    assert len(params["sections"]) >= 4
    assert params["coping"] is None


def test_ramp_drop():
    card = sm.fit_ramp(ramp_cloud(True), support_z=0.0, frames=two_frames(), share=None)
    assert card["needs_review"] is None, card
    kinds = {row["kind"] for row in card["params"]["sections"]}
    assert "kerb" in kinds and "drop" in kinds
    assert len(card["params"]["footprint"]) >= 2


def test_bollard_vertical():
    card = sm.fit_bollard(cylinder(5.0, 6.0, 0.10, 0.80), support_z=0.0, frames=FAR, share=SHARE)
    assert card["needs_review"] is None, card
    params = card["params"]
    assert near(params["radius"], 0.10), params
    assert near(params["height"], 0.80), params
    assert params["tilt"] is not None and params["tilt"] < 1.0
    assert near(params["position"][0], 5.0) and near(params["position"][1], 6.0)
    assert near(params["position"][2], 0.0)
    assert params["yaw"] is None
    assert params["gap"] is not None and params["gap"] <= 0.05


def test_bench_on_support():
    card = sm.fit_bench(bench_cloud(1.0, 2.0), support_z=0.0, frames=FAR, share=SHARE)
    assert card["needs_review"] is None, card
    params = card["params"]
    assert near(params["height"], 0.45), params
    assert near(params["footprint"]["length"], 1.4), params
    assert near(params["footprint"]["width"], 0.5), params
    assert yaw_close(params["yaw"], 0.0), params["yaw"]
    assert params["gap"] is not None and params["gap"] <= 0.05
    assert near(params["position"][2], 0.0)


def test_sign_from_three_frames():
    card = sm.fit_sign(None, support_z=1.5, frames=FAR, share=SHARE, rays=sign_rays(), face=FACE)
    assert card["needs_review"] is None, card
    params = card["params"]
    assert near(params["face_width"], 0.6), params
    assert near(params["face_height"], 0.8), params
    assert params["face_file"] == "face.svg"
    assert params["residual"] is not None and params["residual"] < 0.05
    # The face lies in YZ, so its normal is along X: yaw 0 or 180.
    assert yaw_close(params["yaw"], 0.0), params["yaw"]


def test_triangulate_three_cameras():
    point = np.array([1.0, 2.0, 3.0])
    cams = np.array([[0.0, 0.0, 0.0], [8.0, 0.0, 1.0], [1.0, 9.0, 2.0]])
    got = sm.triangulate_rays(cams, point - cams)
    assert np.linalg.norm(got - point) < 0.05


def test_perceive_without_weights_raises():
    keys = (
        "GROUNDING_DINO_CONFIG",
        "GROUNDING_DINO_CHECKPOINT",
        "SAM2_CONFIG",
        "SAM2_CHECKPOINT",
    )
    saved = {key: os.environ.get(key) for key in keys}
    for key in keys:
        os.environ.pop(key, None)
    try:
        try:
            sm.perceive_frame("frame.png")
        except RuntimeError:
            return
        raise AssertionError("perceive_frame returned without the detectors")
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_sign_two_frames():
    card = sm.fit_sign(None, support_z=1.5, frames=two_frames(), share=SHARE, rays=sign_rays(), face=FACE)
    assert card["needs_review"] is not None and "frames" in card["needs_review"]


def test_sign_cameras_too_close():
    card = sm.fit_sign(None, support_z=1.5, frames=CLOSE, share=SHARE, rays=sign_rays(), face=FACE)
    assert card["needs_review"] is not None and "positions" in card["needs_review"], card
    assert "frames" not in card["needs_review"]


def test_sign_missing_share():
    card = sm.fit_sign(None, support_z=1.5, frames=FAR, share=None, rays=sign_rays(), face=FACE)
    assert card["needs_review"] is not None and "share" in card["needs_review"], card


def test_sign_cc_by_sa_rejected():
    assert sm.face_licence_ok("CC0")
    assert sm.face_licence_ok("public domain")
    assert sm.face_licence_ok("PD-self")
    assert not sm.face_licence_ok("")
    assert not sm.face_licence_ok("CC-BY-SA")
    assert not sm.face_licence_ok("CC-BY-SA-4.0")
    card = sm.fit_sign(
        None, support_z=1.5, frames=FAR, share=SHARE, rays=sign_rays(),
        face={"file": "face.svg", "licence": "CC-BY-SA"},
    )
    assert card["needs_review"] is not None and "licence" in card["needs_review"]
    assert card["params"]["face_file"] is None


def test_bollard_without_frames():
    card = sm.fit_bollard(cylinder(0.0, 0.0, 0.10, 0.80), support_z=0.0, frames=None, share=SHARE)
    assert card["needs_review"] is not None and "frames" in card["needs_review"]


def test_bench_without_frames():
    card = sm.fit_bench(bench_cloud(0.0, 0.0), support_z=0.0, frames=None, share=SHARE)
    assert card["needs_review"] is not None and "frames" in card["needs_review"]


def test_constant_kerb_is_not_a_ramp():
    card = sm.fit_ramp(ramp_cloud(False), support_z=0.0, frames=two_frames())
    assert card["needs_review"] is not None and "drop" in card["needs_review"], card


def test_flat_cloud_is_not_a_ramp():
    xs = np.arange(0.0, 5.0, 0.1)
    pts = np.column_stack([xs, np.zeros_like(xs), np.full_like(xs, 0.02)])
    card = sm.fit_ramp(pts, support_z=0.0, frames=two_frames())
    assert card["needs_review"] is not None and "drop" in card["needs_review"], card


def test_wall_gap_above_support():
    card = sm.fit_wall(wall_cloud(z0=0.20, height=0.8), support_z=0.0, frames=FAR, share=SHARE)
    assert card["needs_review"] is not None and "gap" in card["needs_review"], card


def test_wall_taller_than_a_low_wall():
    card = sm.fit_wall(wall_cloud(height=4.0, length=4.0), support_z=0.0, frames=FAR, share=SHARE)
    assert card["needs_review"] is not None and "height" in card["needs_review"], card


def test_wall_one_face():
    card = sm.fit_wall(wall_cloud(faces=1), support_z=0.0, frames=FAR, share=SHARE)
    assert card["needs_review"] is not None and "one face" in card["needs_review"], card
    assert card["params"]["thickness"] is None


def test_horizontal_separation_is_not_a_support_gap():
    # Bollard radius 0.10 at x=0. Bench starts at x=0.30, so 0.20 m of clear air.
    # Both sit on the support. That air is not a support gap.
    bollard = sm.fit_bollard(cylinder(0.0, 0.25, 0.10, 0.80), support_z=0.0, frames=FAR, share=SHARE)
    bench = sm.fit_bench(bench_cloud(0.30, 0.0), support_z=0.0, frames=FAR, share=SHARE)
    assert bollard["needs_review"] is None, bollard
    assert bench["needs_review"] is None, bench
    assert "gap" not in (bollard["needs_review"] or [])
    assert "gap" not in (bench["needs_review"] or [])


def main():
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]
    bad = 0
    for test in tests:
        try:
            test()
            print("  ok   ", test.__name__)
        except Exception as exc:  # noqa: BLE001
            bad += 1
            print("  FAIL ", test.__name__, type(exc).__name__, str(exc)[:800])
    print("ALL PASSED" if not bad else "FAILED: " + str(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
