#!/usr/bin/env python3
"""A detail needs two photos, the gate line names a failure first, and the gate finds an object's own files.

No Blender. Run: python tests/test_support.py
What holds a part and photo coverage: tests/test_contact_region.py. Known-bad index: tests/known_bad/README.md
"""
import json
import os
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, ".claude", "skills", "360-build-factory", "scripts"))
sys.path.insert(0, os.path.join(ROOT, ".claude", "skills", "360-staged-modelling", "scripts"))

import artifact_gate  # noqa: E402
import factory_runner  # noqa: E402
import mesh_check  # noqa: E402
import support  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        FAILS.append(msg)


def part(name, x0, x1, z0, z1):
    """An upright rectangle in the plane y = 0."""
    return {"name": name, "verts": [(x0, 0, z0), (x1, 0, z0), (x1, 0, z1), (x0, 0, z1)], "polys": [(0, 1, 2, 3)], "props": {}}


def has(fails, *bits):
    return any(all(b in f for b in bits) for f in fails)


def upright(name):
    c2w = np.eye(4)
    c2w[:3, 0] = (1.0, 0.0, 0.0)
    c2w[:3, 1] = (0.0, 0.0, -1.0)
    c2w[:3, 2] = (0.0, 1.0, 0.0)
    c2w[:3, 3] = (0.0, -10.0, 1.5)
    return {"name": name, "w2c": np.linalg.inv(c2w), "fx": 500.0, "fy": 500.0,
            "cx": 320.0, "cy": 240.0, "W": 640, "H": 480}


def percent_box(frame, verts):
    p = support.project(frame, verts)[0]
    size = (frame["W"] / 100.0, frame["H"] / 100.0)
    return [float(v) for v in np.concatenate([p.min(0) / size, p.max(0) / size])]


def test_evidence():
    shots = [upright("shot_a"), upright("shot_b")]
    window, wall, door = part("B01_windows", -0.4, 0.4, 1.1, 1.9), part("B01_walls", -3, 3, 0, 3), part("B01_door", -3, 3, 0, 3)

    def seen(kind, box, n=2):
        return {f["name"]: [{"type": kind, "box": box}] for f in shots[:n]}
    win_box = percent_box(shots[0], window["verts"])
    fails = support.evidence_failures([window], shots, seen("window", win_box, 1), {})
    check(has(fails, "need 2"), "one photo is not enough ({})".format(fails))
    fails = support.evidence_failures([window], shots, seen("window", win_box), {})
    check(not fails, "two window photos pass ({})".format(fails))
    fails = support.evidence_failures([window], [], {}, {f["name"]: {"b01/windows": win_box} for f in shots})
    check(not fails, "a photo-index tail match counts ({})".format(fails))
    inner = percent_box(shots[0], part("", -1.8, 1.8, 0.6, 2.4)["verts"])
    fails = support.evidence_failures([wall], shots, seen("opening", inner), {})
    check(has(fails, "open front"), "an open front the model fills fails ({})".format(fails))
    fails = support.evidence_failures([door], shots, seen("door", inner), {})
    check(not has(fails, "open front"), "a closed door overlapping a door box does not fail ({})".format(fails))
    fails = support.evidence([part("B01_gutter", -1, 1, 2.5, 2.7), window])
    check(has(fails, "B01_windows", "0 photo"), "no openings file fails a window closed ({})".format(fails))
    check(not has(fails, "B01_gutter"), "a gutter is not evidence-gated ({})".format(fails))


def test_factory_and_paths():
    template = os.path.join(ROOT, ".claude", "skills", "360-build-factory", "templates", "factory.config.json")
    with open(template, encoding="utf-8") as fh:
        check(json.load(fh)["gate"].get("support_evidence") is True, "the factory template turns evidence on")
    check("support_evidence" in factory_runner.GATE_KEYS, "the gate keeps the evidence flag")

    def cmd(gate):
        return factory_runner.gate_cmd({"gate": gate, "min_blends": 3, "min_qa_images": 12, "_queue": "q.md"}, "wiki/b01")

    on = cmd({"mesh_check": True})
    check("--mesh-check" in on and "--evidence" in on, "mesh check implies evidence when the key is omitted")
    off = cmd({"mesh_check": True, "support_evidence": False})
    check("--mesh-check" in off and "--evidence" not in off, "support_evidence false omits --evidence")
    check("--evidence" not in cmd({}), "no mesh check means no evidence flag")
    tmp = tempfile.mkdtemp()
    bdir = os.path.join(tmp, "wiki", "b01")
    for path in ("raw/frames.json", "raw/reconstruction/points.npz", "raw/photo_index.json", "wiki/PARTS.md",
                 "wiki/region.json", "wiki/ground.json", "wiki/scripts/opening_dets.json", "wiki/b01/HANDOFF.md"):
        os.makedirs(os.path.dirname(os.path.join(tmp, path)), exist_ok=True)
        open(os.path.join(tmp, path), "wb").close()
    found = artifact_gate.support_paths(bdir)
    check(not any(found[k] for k in ("parts", "region", "ground", "openings")),
          "an object's files are not taken from the folder above it ({})".format(found))
    for path in ("PARTS.md", "region.json", "scripts/planefit/ground.json", "scripts/opening_dets.json"):
        os.makedirs(os.path.dirname(os.path.join(bdir, path)), exist_ok=True)
        open(os.path.join(bdir, path), "wb").close()

    def flags(**kw):
        return mesh_check.parse(["blender", "--"] + artifact_gate.mesh_check_tail(bdir, **kw))
    got = flags(support=True, evidence=False)
    check(got["support"] and all(got[k] for k in ("parts", "ground", "frames", "points", "region")) and not got["evidence"]
          and not got["openings"], "the mesh check gets the table, the ground, the region, the cameras and the cloud")
    check(all(flags(support=True, evidence=True)[k] for k in ("evidence", "openings", "index")), "evidence adds the opening files")
    dem = os.path.join(tmp, "terrain", "dem.npz")
    os.makedirs(os.path.dirname(dem))
    open(dem, "wb").close()
    check(flags(support=False)["ground"] == dem, "the terrain of the scene goes before the object's own ground plane")


def test_gate_line_names_the_failure_first():
    """Known-bad: a long note came first and the 300-character stage log cut the FAIL off."""
    out = ["NOTE fit: {}".format("a part that the photos do not place " * 10),
           "FAIL contact: 'B01_roof' is 0.20 m from 'walls', which should hold it", "mesh_check passed objects: B01_walls",
           "mesh_check: FAIL"]
    line = artifact_gate.mesh_line(out)
    check(line.startswith("FAIL contact: 'B01_roof'"), "the FAIL comes first ({})".format(line[:60]))
    check(artifact_gate.mesh_notes(line) == [out[0]], "the note is still a gate warning")


if __name__ == "__main__":
    test_evidence()
    test_factory_and_paths()
    test_gate_line_names_the_failure_first()
    print("{} failure(s)".format(len(FAILS)))
    sys.exit(1 if FAILS else 0)
