#!/usr/bin/env python3
"""save_new.py - non-overwriting, versioned .blend saves.

Standalone (stdlib): print the next version path
    save_new.py --dir wiki/b01 --prefix b01          -> wiki/b01/b01_v4.blend

Inside Blender (bpy): verify the scene, then save as a NEW version
    import save_new
    path = save_new.save("wiki/b01", "b01", expect_objects=["Shell"])

Safety checks before saving (inside Blender), via check_save:
  * the open file, if any, must live in this building's directory and be named for this prefix
  * object names that start with another building id (b02_wall, B02.roof) refuse the save,
    including when the file is still unsaved — a shared session switched to the other worker
  * a factory claim (FACTORY_BUILDING_ID) must match this prefix and directory
  * no other scene in the file may hold meshes (a shared session keeps an earlier building's scene)
  * every name in expect_objects must exist in the scene
Then every closed mesh is turned outward (normals.recalc_outward), so no saved version holds inside-out faces.
"""
import argparse
import re
import sys
from pathlib import Path


# leading id, then end or a non-alphanumeric: the same boundary as mesh_check.named_after
# (b02_wall -> b02, B02.roof -> B02, b10_wall -> b10, b02x_wall and wall_b02 and Cube -> none)
_LEADING_ID = re.compile(r"^([A-Za-z][A-Za-z0-9]*?\d+)(?![A-Za-z0-9])")


def leading_id(name):
    """The id an object name starts with, or None. Blender's .001 suffix is ignored."""
    if not name:
        return None
    base = re.sub(r"\.\d{3}$", "", str(name))
    found = _LEADING_ID.match(base)
    return found.group(1) if found else None


def _same(a, b):
    return str(a).casefold() == str(b).casefold()


def _allowed(prefix, directory, env_id):
    ids = set()
    for part in (prefix, env_id, Path(directory).name if directory else None):
        if part:
            ids.add(str(part).casefold())
    return ids


def _inside(filepath, directory):
    try:
        path = Path(filepath).resolve()
        root = Path(directory).resolve()
    except OSError:
        return False
    return path.parent == root or root in path.parents


def extra_scenes(bpy):
    """{scene name: [mesh names]} for every scene but the active one that holds meshes the active one does not."""
    here = bpy.context.scene
    out = {}
    for sc in bpy.data.scenes:
        if sc == here:
            continue
        names = [o.name for o in sc.collection.all_objects if o.type == "MESH" and here not in o.users_scene]
        if names:
            out[sc.name] = names
    return out


def check_save(prefix, directory, filepath, object_names, env_id=None, env_dir=None, other_scenes=None):
    """None if this scene may be saved for `prefix` into `directory`, else a reason.

    other_scenes ({scene: [meshes]}, from extra_scenes()) refuses the save: a kept scene of an earlier row
    would be saved into this row's file.

    env_id / env_dir are the worker's claim (FACTORY_BUILDING_ID / FACTORY_BUILDING_DIR). When they are set
    they must match the save, so one worker cannot save into another folder even after renaming objects.
    """
    reasons = []
    if env_id and not _same(prefix, env_id):
        reasons.append(f"this worker is assigned {env_id}, not {prefix}")
    if env_dir:
        try:
            if Path(directory).resolve() != Path(env_dir).resolve():
                reasons.append(f"save directory {directory} is not this worker's building {env_dir}")
        except OSError:
            reasons.append(f"save directory {directory} is not this worker's building {env_dir}")
    allowed = _allowed(prefix, directory, env_id)
    foreign = []
    for name in object_names or ():
        owner = leading_id(name)
        if owner and owner.casefold() not in allowed and owner.casefold() not in {f.casefold() for f in foreign}:
            foreign.append(owner)
    if foreign:
        reasons.append(f"scene holds objects of {', '.join(foreign)}, not {prefix}")
    if other_scenes:
        reasons.append("the file also holds scene(s) " + ", ".join(
            f"{k} ({len(v)} meshes)" for k, v in other_scenes.items())
            + "; delete them before saving (one building, one scene)")
    fp = str(filepath or "")
    if fp:
        name = Path(fp).name
        low = name.casefold()
        named = any(low.startswith(i) and (len(low) == len(i) or not low[len(i)].isalnum()) for i in allowed)
        if not named:
            reasons.append(f"open file {name} does not belong to {prefix}")
        if directory and not _inside(fp, directory):
            reasons.append(f"open file {fp} is outside {directory}")
    if reasons:
        return "; ".join(reasons)
    return None


def next_version_path(directory, prefix):
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    rx = re.compile(rf"^{re.escape(prefix)}_v(\d+)\.blend$")
    nums = [int(m.group(1)) for p in d.glob(f"{prefix}_v*.blend") for m in [rx.match(p.name)] if m]
    return d / f"{prefix}_v{(max(nums) + 1) if nums else 1}.blend"


def save(directory, prefix, expect_objects=(), recalc_normals=True):
    import os

    import bpy  # only available inside Blender

    why = check_save(
        prefix, directory, bpy.data.filepath, [o.name for o in bpy.data.objects],
        os.environ.get("FACTORY_BUILDING_ID"), os.environ.get("FACTORY_BUILDING_DIR"), extra_scenes(bpy))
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
