#!/usr/bin/env python3
"""Drop per-building modules from a long-lived Blender process.

`import` returns the module already stored in sys.modules. The bridge runs each
script in a fresh globals dict, which does not clear that cache, so a later
building's `import parts_lib` can bind the previous building's file. Call
purge_scene_modules before every script and on reset.

Does not drop bpy, the standard library, or parts_library (the factory library;
a different name, and not under wiki/<id>/scripts). Stdlib only.

Imports live inside purge_scene_modules so RESET_CODE can paste that function
and run it without this module.
"""


def purge_scene_modules(modules=None, path=None):
    """Drop parts_lib and any module loaded from wiki/<id>/scripts.

    Also drop those directories from `path` (default sys.path) and invalidate
    the import caches so the next import reads the file on disk.
    """
    import os
    import sys
    from importlib import invalidate_caches

    modules = sys.modules if modules is None else modules
    path = sys.path if path is None else path

    def under_building_scripts(raw):
        try:
            parts = [p for p in os.path.abspath(raw).split(os.sep) if p]
        except (TypeError, ValueError):
            return False
        try:
            i = parts.index("wiki")
        except ValueError:
            return False
        return len(parts) > i + 2 and parts[i + 2] == "scripts"

    drop = []
    for name, mod in list(modules.items()):
        try:
            if name == "parts_lib" or (isinstance(name, str) and name.startswith("parts_lib.")):
                drop.append(name)
                continue
            try:
                file = getattr(mod, "__file__", None)
            except Exception:
                continue
            if not isinstance(file, str) or not file:
                continue
            if os.path.basename(file) == "parts_lib.py" or under_building_scripts(file):
                drop.append(name)
        except Exception:
            continue
    for name in drop:
        modules.pop(name, None)
    kept = []
    for entry in list(path):
        try:
            drop_entry = bool(entry) and under_building_scripts(entry)
        except Exception:
            drop_entry = False
        if not drop_entry:
            kept.append(entry)
    path[:] = kept
    invalidate_caches()


def reset_prefix():
    """Source of purge_scene_modules plus a call, for RESET_CODE.

    The blender-mcp add-on runs that string itself and does not import this file.
    """
    import inspect
    return inspect.getsource(purge_scene_modules) + "\npurge_scene_modules()\n"
