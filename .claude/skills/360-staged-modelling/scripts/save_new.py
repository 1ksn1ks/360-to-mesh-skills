#!/usr/bin/env python3
"""save_new.py - non-overwriting, versioned .blend saves.

Standalone (stdlib): print the next version path
    save_new.py --dir wiki/b01 --prefix b01          -> wiki/b01/b01_v4.blend

Inside Blender (bpy): verify the scene, then save as a NEW version
    import save_new
    path = save_new.save("wiki/b01", "b01", expect_objects=["Shell"])

Safety checks before saving (inside Blender):
  * the currently open file (if any) must start with the prefix - otherwise you are about to save
    another building's scene under this name
  * every name in expect_objects must exist in the scene
"""
import argparse
import re
import sys
from pathlib import Path


def next_version_path(directory, prefix):
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    rx = re.compile(rf"^{re.escape(prefix)}_v(\d+)\.blend$")
    nums = [int(m.group(1)) for p in d.glob(f"{prefix}_v*.blend") for m in [rx.match(p.name)] if m]
    return d / f"{prefix}_v{(max(nums) + 1) if nums else 1}.blend"


def save(directory, prefix, expect_objects=()):
    import bpy  # only available inside Blender

    cur = bpy.data.filepath
    if cur and not Path(cur).name.startswith(prefix):
        raise RuntimeError(f"open file {cur} does not belong to '{prefix}'; refusing to save")
    missing = [n for n in expect_objects if n not in bpy.data.objects]
    if missing:
        raise RuntimeError(f"scene lacks expected objects {missing}; wrong scene open? refusing to save")
    path = next_version_path(directory, prefix)
    if path.exists():
        raise RuntimeError(f"{path} already exists; refusing to overwrite")
    bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=False)
    return str(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Print the next non-overwriting .blend version path.")
    ap.add_argument("--dir", required=True)
    ap.add_argument("--prefix", required=True)
    a = ap.parse_args(argv)
    print(next_version_path(a.dir, a.prefix))
    return 0


if __name__ == "__main__":
    sys.exit(main())
