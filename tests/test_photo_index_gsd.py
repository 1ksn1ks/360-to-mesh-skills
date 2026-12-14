#!/usr/bin/env python3
"""photo_index photo count: a building is counted by how sharply a frame sees it (GSD), not by a fixed 25 m radius.

    python tests/test_photo_index_gsd.py      # exit 0 = pass

Synthetic cameras look at an 8 x 6 x 5 m box. 40 m away with a long lens (fx 1000 px, 4 cm/px) counts; the same
distance with a wide lens (fx 300 px, 13 cm/px) does not. The old 25 m rule counted neither. A box seen only from far
away gets photos = 0 and the fringe hint.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PHOTO_INDEX = ROOT / ".claude" / "skills" / "360-outline-fit" / "scripts" / "photo_index.py"
FAILS = []


def check(cond, msg):
    print(f"  {'ok  ' if cond else 'FAIL'}  {msg}", flush=True)
    if not cond:
        FAILS.append(msg)


def look_at(eye, target):
    """OpenCV camera->world: x right, y down, z forward."""
    eye, target = np.asarray(eye, float), np.asarray(target, float)
    z = target - eye
    z /= np.linalg.norm(z)
    x = np.cross(z, [0.0, 0.0, 1.0])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    c2w = np.eye(4)
    c2w[:3, 0], c2w[:3, 1], c2w[:3, 2], c2w[:3, 3] = x, y, z, eye
    return c2w.tolist()


def frame(name, eye, fx, target=(0.0, 0.0, 2.5)):
    return {"name": name, "file": f"{name}.jpg", "width": 2000, "height": 2000, "fx": fx, "fy": fx,
            "cx": 1000, "cy": 1000, "c2w": look_at(eye, target)}


def box_parts(cx=0.0, cy=0.0):
    pts = [[cx + x, cy + y, z] for x in np.linspace(-4, 4, 9) for y in (-3, 3) for z in np.linspace(0, 5, 6)]
    pts += [[cx + x, cy + y, z] for x in (-4, 4) for y in np.linspace(-3, 3, 7) for z in np.linspace(0, 5, 6)]
    return {"walls": pts}


def run(tmp, frames, parts, *extra):
    fj, pj, out = tmp / "frames.json", tmp / "parts.json", tmp / "photo_index.json"
    fj.write_text(json.dumps({"frames": frames}), encoding="utf-8")
    pj.write_text(json.dumps(parts), encoding="utf-8")
    proc = subprocess.run([sys.executable, str(PHOTO_INDEX), "--frames", str(fj), "--parts", str(pj), "--out", str(out),
                           *extra], capture_output=True, text=True)
    if proc.returncode != 0:
        print(proc.stdout + proc.stderr)
    text = proc.stdout
    photos = int(text.split("photos=")[1].split()[0]) if "photos=" in text else -1
    index = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
    return photos, index, text


def main():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        frames = [frame("tele40", (40.0, 0.0, 20.0), 1000.0),   # ~44.7 m, GSD ~0.045 m/px
                  frame("wide40", (-40.0, 0.0, 20.0), 300.0),   # ~44.7 m, GSD ~0.149 m/px
                  frame("near15", (0.0, -15.0, 8.0), 600.0)]    # ~15.9 m, GSD ~0.026 m/px
        photos, index, text = run(tmp, frames, box_parts())
        print("1. GSD rule (default 0.10 m/px)")
        check(photos == 2, f"two frames count (tele 45 m + near 16 m): photos={photos}")
        check("tele40.jpg" in index and "near15.jpg" in index and "wide40.jpg" not in index, sorted(index))
        check("best GSD" in text, "summary reports the best GSD")
        photos, index, _ = run(tmp, frames, box_parts(), "--max-dist", "25")
        print("2. --max-dist 25 is still an optional extra cap (the old rule)")
        check(photos == 1 and sorted(index) == ["near15.jpg"], f"only the 16 m frame: {sorted(index)}")
        far = [frame("far80", (80.0, 0.0, 40.0), 500.0, target=(0.0, 0.0, 2.5))]   # ~89 m, GSD ~0.18 m/px
        photos, index, text = run(tmp, far, box_parts())
        print("3. seen only from far away -> photos 0 and the fringe hint")
        check(photos == 0 and not index, f"photos={photos}")
        check("mass only (fringe)" in text, "fringe hint printed: " + text.strip().replace("\n", " | "))
        photos, _index, _ = run(tmp, far, box_parts(), "--max-gsd", "0.2")
        check(photos == 1, f"a larger --max-gsd counts it: photos={photos}")
    print(f"\n{'FAILED: ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
