#!/usr/bin/env python3
"""save_new.py - non-overwriting, versioned .blend saves.

Standalone (stdlib): print the next version path
    save_new.py --dir wiki/b01 --prefix b01          -> wiki/b01/b01_v4.blend

Inside Blender (bpy): verify the scene, then save as a NEW version
    import save_new
    path = save_new.save("wiki/b01", "b01", expect_objects=["Shell"])

Safety checks before saving (inside Blender), via session_guard.check_save:
  * the open file, if any, must live in this building's directory and be named for this prefix
  * object names that start with another building id (b02_wall, B02.roof) refuse the save,
    including when the file is still unsaved — a shared session switched to the other worker
  * a factory claim (FACTORY_BUILDING_ID / the bridge claim) must match this prefix and directory
  * no other scene in the file may hold meshes (a shared session keeps an earlier building's scene)
  * every name in expect_objects must exist in the scene
Then every closed mesh is turned outward (normals.recalc_outward), so no saved version holds inside-out faces.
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


def save(directory, prefix, expect_objects=(), recalc_normals=True):
    import os

    import bpy  # only available inside Blender
    import session_guard

    why = session_guard.check_save(
        prefix, directory, bpy.data.filepath, [o.name for o in bpy.data.objects],
        os.environ.get("FACTORY_BUILDING_ID"), os.environ.get("FACTORY_BUILDING_DIR"), session_guard.extra_scenes(bpy))
    if why:
        raise RuntimeError(f"refusing to save: {why}")
    missing = [n for n in expect_objects if n not in bpy.data.objects]
    if missing:
        raise RuntimeError(f"scene lacks expected objects {missing}; wrong scene open? refusing to save")
    if recalc_normals:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import normals
        for name, n in sorted(normals.recalc_outward().items()):
            print(f"save_new: {name}: {n} inward face(s) turned outward")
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
