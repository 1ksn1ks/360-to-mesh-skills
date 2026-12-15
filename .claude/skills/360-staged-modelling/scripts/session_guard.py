#!/usr/bin/env python3
"""session_guard.py - a save belongs to this worker's building, or it does not happen.

Two workers can end up in one live Blender (one port, a missed reset, an open_mainfile of the
other file). The next save then writes that scene under this building's name. save_new.py and the
bridge both ask check_save() first.

The open file must sit in this building's directory and be named for this id. Object names follow
mesh_check.named_after: an id is the leading token, and the next character is not alphanumeric
(b02_wall, B02.roof, S04-porch; b10_wall is not b1; wall_b02 names nobody). A foreign id refuses
the save, including when the file is still unsaved (filepath "").

install() is run inside Blender after the factory resets the session. It records the claim and
replaces bpy.ops with a proxy that raises before wm.save_as_mainfile and wm.save_mainfile write.
save_pre raises as well; Blender does not cancel a save from a handler. save_post deletes a new
blend in the claim directory when the scene still does not belong here, reusing
undo_foreign_writes. install() raises if the proxy did not take.
Stdlib only. install() needs bpy.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

CLAIM_KEY = "factory_building_claim"
# leading id, then end or a non-alphanumeric: the same boundary as mesh_check.named_after
# (b02_wall -> b02, B02.roof -> B02, b10_wall -> b10, b02x_wall and wall_b02 and Cube -> none)
_LEADING_ID = re.compile(r"^([A-Za-z][A-Za-z0-9]*?\d+)(?![A-Za-z0-9])")
_SAVE_OPS = frozenset({"wm.save_as_mainfile", "wm.save_mainfile"})
_BLEND_GLOBS = ("*.blend", "blends/*.blend")
# before-paths and start time for the save_post backstop. started 0 means "no snapshot".
_ATTEMPT = {"before": set(), "started": 0.0}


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


class _OpsProxy:
    """Stand-in for bpy.ops. The real module builds a new submodule on every access, and from
    Blender 5.1 the operator object is an immutable C type, so neither place can hold a patch.
    The bpy.ops attribute itself is stable. See docs/research/session-guard-fix.md.
    """

    __slots__ = ("_real", "_prefix")

    def __init__(self, real, prefix):
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_prefix", prefix)

    def __getattr__(self, name):
        real = object.__getattribute__(self, "_real")
        prefix = object.__getattribute__(self, "_prefix")
        if name.startswith("__"):
            return getattr(real, name)
        attr = getattr(real, name)
        path = name if not prefix else prefix + "." + name
        if path in _SAVE_OPS:
            return _GuardedOp(attr)
        if not prefix:
            return _OpsProxy(attr, path)
        return attr

    def __dir__(self):
        real = object.__getattribute__(self, "_real")
        try:
            return sorted(set(dir(real)))
        except Exception:
            return []


class _GuardedOp:
    """Calls refusal_now() before the real save operator. Other attributes (poll, idname) pass through."""

    __slots__ = ("_real",)

    def __init__(self, real):
        object.__setattr__(self, "_real", real)

    def __call__(self, *args, **kwargs):
        why = refusal_now()
        if why:
            raise RuntimeError(f"refusing to save: {why}")
        real = object.__getattribute__(self, "_real")
        return real(*args, **kwargs)

    def __getattr__(self, name):
        real = object.__getattribute__(self, "_real")
        return getattr(real, name)

    def __repr__(self):
        real = object.__getattribute__(self, "_real")
        return repr(real)


def _blend_paths(directory):
    """Resolved blend paths directly in `directory` and in its blends/ folder."""
    found = set()
    root = Path(directory) if directory else None
    if root is None or not root.is_dir():
        return found
    for pattern in _BLEND_GLOBS:
        for path in root.glob(pattern):
            try:
                found.add(str(path.resolve()))
            except OSError:
                pass
    return found


def _on_save_pre(_filepath):
    """Record blends already on disk, then raise. The raise does not cancel the save."""
    c = claimed()
    _ATTEMPT["before"] = _blend_paths(c.get("dir"))
    _ATTEMPT["started"] = time.time()
    why = refusal_now()
    if why:
        raise RuntimeError(f"refusing to save: {why}")


def _on_save_post(_filepath):
    """Delete a blend this refused save just created in the claim directory. One shot per save_pre."""
    started = _ATTEMPT["started"]
    before = set(_ATTEMPT["before"])
    _ATTEMPT["started"] = 0.0
    _ATTEMPT["before"] = set()
    if not started:
        return
    if not refusal_now():
        return
    directory = claimed().get("dir")
    if not directory:
        return
    undo_foreign_writes(directory, before, started)


def _arm_handler(handlers, name, fn):
    """Append `fn` once, and mark it persistent when this Blender has that decorator."""
    bucket = getattr(handlers, name)
    mark = getattr(handlers, "persistent", None)
    armed = fn
    if callable(mark):
        try:
            marked = mark(fn)
        except Exception:
            marked = None
        if marked is not None:
            armed = marked
    if armed not in bucket:
        bucket.append(armed)


def _save_ops_guarded(bpy):
    ops = getattr(bpy, "ops", None)
    if not isinstance(ops, _OpsProxy):
        return False
    for path in _SAVE_OPS:
        obj = ops
        for part in path.split("."):
            try:
                obj = getattr(obj, part)
            except Exception:
                return False
        if not isinstance(obj, _GuardedOp):
            return False
    return True


def _arm_ops_proxy(bpy):
    """Put the proxy on bpy.ops. False when the attribute cannot be set or does not read back."""
    try:
        if isinstance(getattr(bpy, "ops", None), _OpsProxy):
            return _save_ops_guarded(bpy)
        proxy = _OpsProxy(bpy.ops, "")
        bpy.ops = proxy
    except (AttributeError, TypeError):
        return False
    return _save_ops_guarded(bpy)


def install(prefix, directory):
    """Inside Blender: this process may save only `prefix` into `directory` until the next claim.

    Raises RuntimeError when the save operators are not intercepted. The claim is recorded
    either way, so check_save and the bridge cleanup still see it.
    """
    import bpy
    prefix, directory = str(prefix), str(Path(directory).resolve())
    os.environ["FACTORY_BUILDING_ID"] = prefix
    os.environ["FACTORY_BUILDING_DIR"] = directory
    bpy.app.driver_namespace[CLAIM_KEY] = {"id": prefix, "dir": directory}
    if not _arm_ops_proxy(bpy):
        raise RuntimeError("session guard could not install: save operators are not intercepted")
    _arm_handler(bpy.app.handlers, "save_pre", _on_save_pre)
    if hasattr(bpy.app.handlers, "save_post"):
        _arm_handler(bpy.app.handlers, "save_post", _on_save_post)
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
    for pattern in _BLEND_GLOBS:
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
