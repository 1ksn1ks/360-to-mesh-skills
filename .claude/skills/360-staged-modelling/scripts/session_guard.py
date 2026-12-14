#!/usr/bin/env python3
"""session_guard.py - a save belongs to this worker's building, or it does not happen.

Two workers can end up in one live Blender (one port, a missed reset, an open_mainfile of the
other file). The next save then writes that scene under this building's name. save_new.py and the
bridge both ask check_save() first.

The open file must sit in this building's directory and be named for this id. Object names follow
mesh_check.named_after: an id is the leading token, and the next character is not alphanumeric
(b02_wall, B02.roof, S04-porch; b10_wall is not b1; wall_b02 names nobody). A foreign id refuses
the save, including when the file is still unsaved (filepath "").

install() is run inside Blender after the factory resets the session. It records the claim, wraps
the save operators, and a save_pre handler raises if a save is attempted anyway. The bridge also
deletes a blend the request just created when the scene does not belong here.
Stdlib only. install() needs bpy.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

CLAIM_KEY = "factory_building_claim"
# leading id, then end or a non-alphanumeric: the same boundary as mesh_check.named_after
# (b02_wall -> b02, B02.roof -> B02, b10_wall -> b10, b02x_wall and wall_b02 and Cube -> none)
_LEADING_ID = re.compile(r"^([A-Za-z][A-Za-z0-9]*?\d+)(?![A-Za-z0-9])")
_WRAP = {"done": False}


def leading_id(name):
    """The building id an object name starts with, or None. Blender's .001 suffix is ignored."""
    if not name:
        return None
    base = re.sub(r"\.\d{3}$", "", str(name))
    m = _LEADING_ID.match(base)
    return m.group(1) if m else None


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
        n = [o.name for o in sc.collection.all_objects if o.type == "MESH" and here not in o.users_scene]
        if n:
            out[sc.name] = n
    return out


def check_save(prefix, directory, filepath, object_names, env_id=None, env_dir=None, other_scenes=None):
    """None if this scene may be saved for `prefix` into `directory`, else a reason.

    other_scenes ({scene: [meshes]}, from extra_scenes()) refuses the save: a kept scene of an earlier building
    would be saved into this building's file, and a merge that takes the wrong scene merges it.

    env_id / env_dir are the worker's claim (FACTORY_BUILDING_ID / FACTORY_BUILDING_DIR, or the
    bridge claim). When they are set they must match the save, so one worker cannot save into
    another building's folder even after renaming objects.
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
        reasons.append("the file also holds scene(s) " + ", ".join(f"{k} ({len(v)} meshes)" for k, v in other_scenes.items())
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


def claimed():
    """The claim install() stored on this Blender, or {}."""
    try:
        import bpy
        c = bpy.app.driver_namespace.get(CLAIM_KEY)
    except Exception:
        return {}
    return c if isinstance(c, dict) else {}


def claim_line():
    c = claimed()
    if not c.get("id"):
        return "CLAIM_MISSING"
    return f"CLAIM_OK {c['id']} {c.get('dir', '')}"


def refusal_now():
    """Reason the live scene must not be saved, or None when no claim is set or the scene matches."""
    c = claimed()
    prefix = c.get("id") or os.environ.get("FACTORY_BUILDING_ID")
    directory = c.get("dir") or os.environ.get("FACTORY_BUILDING_DIR")
    if not prefix or not directory:
        return None
    try:
        import bpy
        names = [o.name for o in bpy.data.objects]
        fp = bpy.data.filepath
        extra = extra_scenes(bpy)
    except Exception:
        return None
    return check_save(prefix, directory, fp, names, prefix, directory, extra)


def _on_save_pre(_dummy):
    why = refusal_now()
    if why:
        raise RuntimeError(f"refusing to save: {why}")


def _wrap_save_ops():
    """Raise from wm.save_as_mainfile / save_mainfile before they write. Best-effort: bpy.ops
    builds a new operator object on every access, so the class __call__ is what has to change.
    """
    if _WRAP["done"]:
        return True
    try:
        import bpy
        cls = type(bpy.ops.wm.save_as_mainfile)
        orig = cls.__call__

        def wrapped(self, *args, **kwargs):
            try:
                name = self.idname_py()
            except Exception:
                name = ""
            if name in ("wm.save_as_mainfile", "wm.save_mainfile"):
                why = refusal_now()
                if why:
                    raise RuntimeError(f"refusing to save: {why}")
            return orig(self, *args, **kwargs)

        cls.__call__ = wrapped
        _WRAP["done"] = True
    except (AttributeError, TypeError):
        return False
    return True


def install(prefix, directory):
    """Inside Blender: this process may save only `prefix` into `directory` until the next claim."""
    import bpy
    prefix, directory = str(prefix), str(Path(directory).resolve())
    os.environ["FACTORY_BUILDING_ID"] = prefix
    os.environ["FACTORY_BUILDING_DIR"] = directory
    bpy.app.driver_namespace[CLAIM_KEY] = {"id": prefix, "dir": directory}
    _wrap_save_ops()
    if _on_save_pre not in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.append(_on_save_pre)
    print(f"session claim {prefix} {directory}")
    return True


def undo_foreign_writes(directory, before_paths, started):
    """Delete blends in `directory` created during a refused request. Pre-existing files stay.

    `before_paths` is the set of resolved blend paths that existed when the request began.
    Returns the paths removed.
    """
    removed = []
    root = Path(directory)
    if not root.is_dir():
        return removed
    for pattern in ("*.blend", "blends/*.blend"):
        for path in root.glob(pattern):
            try:
                resolved = path.resolve()
                if str(resolved) in before_paths:
                    continue
                if path.stat().st_mtime + 1 < started:
                    continue
                path.unlink()
                removed.append(str(path))
            except OSError:
                continue
    return removed
