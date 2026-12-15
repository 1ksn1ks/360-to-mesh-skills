# Save guard silent on Blender 5.1+

Status: implemented
Fix attempts: 0 (after 2 failed attempts, rewrite section 1 before trying again)

Measurements below that this session did not repeat are marked "measured in [session-guard-blender53.md](session-guard-blender53.md)". This session read the Blender sources those measurements name.

## 1. Root cause

`tests/test_gate_owned.py::test_live_save_refused` fails on Blender 5.3.1 and passes on the CI pin 4.2.0 (`.github/workflows/ci.yml`, `BLENDER_VERSION: "4.2.0"`). On 5.3.1 the run prints `OPS WROTE` and leaves `stolen_ops.blend` on disk. The assertion (`tests/test_gate_owned.py`, `test_live_save_refused`) accepts `OPS_REFUSED NOFILE` or `OPS NOFILE`. On 4.2.0 the same script prints `OPS_REFUSED NOFILE`. Measured in the diagnosis note.

The only mechanism that ever blocked the operator is this wrap:

```python
# .claude/skills/360-staged-modelling/scripts/session_guard.py:166-183
cls = type(bpy.ops.wm.save_as_mainfile)
orig = cls.__call__
...
cls.__call__ = wrapped
_WRAP["done"] = True
except (AttributeError, TypeError):
    return False
```

On 5.3.1 that type is `BPyOpFunction`, a static extension type. Assigning `__call__` raises `TypeError: cannot set '__call__' attribute of immutable type 'BPyOpFunction'`. The except returns False. Measured: after `install()`, `_WRAP["done"]` is False.

`install()` ignores that False and returns True:

```python
# session_guard.py:194-198
_wrap_save_ops()
if _on_save_pre not in bpy.app.handlers.save_pre:
    bpy.app.handlers.save_pre.append(_on_save_pre)
...
return True
```

The `save_pre` handler (`session_guard.py:152-155`) raises `RuntimeError`. Blender prints `Error in bpy.app.handlers.save_pre[0]` and still writes the file. Measured on 4.2.0 and 5.3.1 with the wrap forced off: `HANDLER_ONLY_RESULT WROTE`. The handler never blocked a save on any version. CI passed on 4.2 because the class wrap worked there.

What changed, read from the bundled `scripts/modules/bpy/ops.py` (SPDX `GPL-2.0-or-later`):

- v4.2.0 and v5.0.1 define a Python class `_BPyOpsSubModOp` whose `__call__` is a normal Python function, so `cls.__call__ = wrapped` sticks. Both files also build a new submodule module on every `bpy.ops.<module>` access (`_bpy_ops_submodule` returns a fresh module).
- v5.1.0 deletes that class. `_bpy_ops_submodule__getattr__` returns `_op_create_function(module, func)`, and the comment says this is a `BPyOpsCallable` that bypasses Python `__call__` for speed. v5.3.1 behaves as that file describes (diagnosis: the object is the immutable C type `BPyOpFunction`).

Also measured in the diagnosis, and visible in the same `ops.py` on 4.2.0, 5.0.1 and 5.1.0: `bpy.ops` is one module object (its `__getattr__` is the module function), and assigning `bpy.ops` sticks. `bpy.ops.wm` does not stick, because each access builds a new module, and the module type is immutable so its `__getattr__` cannot be replaced.

So the guard is off on 5.1 and later, `install()` hides that, and the handler fallback cannot close the hole on any version.

## 2. Prior art

No code copied from any source.

| Source | Link | Licence (read from that project's licence file) | What it does | What we take |
|---|---|---|---|---|
| Blender `scripts/modules/bpy/ops.py` at v4.2.0, v5.0.1 and v5.1.0 | https://github.com/blender/blender/blob/v4.2.0/scripts/modules/bpy/ops.py and the same path at `v5.0.1` and `v5.1.0` | GPL-2.0-or-later. Read from the SPDX header in `ops.py`, from `COPYING` (points at `doc/license/GPL-license.txt`), and from `doc/license/GPL-license.txt` (GNU GPL version 2, June 1991). The header adds "or later". | Exposes `bpy.ops`. Through 5.0.1 each operator is a Python `_BPyOpsSubModOp`. From 5.1.0 it is a C function from `_bpy.ops.create_function`. `bpy.ops` itself is a module whose `__getattr__` returns a new submodule module per access. | The break, and the rule that the fix must not assign attributes on the operator type or on the submodule module. Code copied: no. |
| Blender Python API, `bpy.app.handlers` | https://docs.blender.org/api/current/bpy.app.handlers.html | Not stated on the page. The page is generated from the Blender tree above, whose licence is GPL-2.0-or-later (`COPYING`, `doc/license/GPL-license.txt`). | `save_pre` and `save_post` are `list[Callable[[str], None]]`: the filepath comes in, nothing comes out. `save_post` runs after the file is saved. `persistent` keeps a handler across file loads. Handlers are callbacks, not a cancel channel. | Rule: `save_pre` cannot be the hard gate. `save_post` is the hook that runs after a write that the gate did not prevent. `persistent` is how a guard survives `open_mainfile`. Code copied: no. |
| CPython, immutable static types | https://github.com/python/cpython/blob/v3.11.0/LICENSE and https://github.com/python/cpython/commit/3b52c8d66b25415f09478ab43f93d59a3547dc13 (bpo-43908) | PSF License Version 2. Read from `LICENSE` at tag v3.11.0 ("Python software and documentation are licensed under the Python Software Foundation License Version 2"). | `Py_TPFLAGS_IMMUTABLETYPE` is set on static extension types. Setting or deleting an attribute of such a type raises TypeError. | Why `cls.__call__ = wrapped` raises on `BPyOpFunction` and why the C module type cannot grow a new `__getattr__`. A Python class (`_BPyOpsSubModOp`) is not a static type, which is why 4.2 and 5.0 still accepted the wrap. Code copied: no. |
| Blender PR 145344, reimplement `bpy.ops.*.*__call__` in C++ | https://projects.blender.org/blender/blender/pulls/145344 | Same Blender tree, GPL-2.0-or-later (`COPYING`). | Replaces the Python operator wrapper with a C type so operator calls skip Python `__call__`. | Rule: patching `__call__` is the path Blender removed on purpose. A later release will not grow a patchable Python class back. Code copied: no. |

Rejected from a Stack Exchange answer (CC BY-SA 4.0, stated by the network for its posts; there is no repository `LICENSE` file): register a new operator with `bl_idname = "wm.save_as_mainfile"` so it hides the built-in. The answer's author says this is untested and a bad idea. We do not do it. No text copied.

The delete of a blend a refused request just wrote is already `session_guard.undo_foreign_writes`, called from the bridge after an `execute_code` request (`blender_bridge_startup.py`). That function is this repo's, not an external source. A direct `bpy.ops` call never reaches the bridge, so the same function has to run from `save_post` if a write slips past the proxy.

## 3. Method

- Replace the `bpy.ops` attribute with a proxy. Attribute lookup of `wm.save_as_mainfile` and `wm.save_mainfile` returns a Python callable. On call, `refusal_now()` either raises `RuntimeError` before the real operator runs, or the real operator is called with the same arguments. Every other attribute is forwarded, including `poll` and the other operators. Submodule lookup (`bpy.ops.wm`) wraps the object the real module just returned, so a new module per access does not matter.
- `install()` raises `RuntimeError` when that proxy is not what a later read of `bpy.ops` returns, or when those two operators are not the guarded callable. It records the claim either way, so `save_new.save` and the bridge cleanup still see it, but the caller gets the exception instead of `True`.
- Keep the `save_pre` raise. It does not cancel. Before raising it records the blend paths already in the claim directory and the time.
- `save_post`, marked `persistent`, calls `undo_foreign_writes` when the scene is still refused. That deletes blends created in the claim directory since the snapshot, and leaves paths that already existed. This is the backstop, used because the handler docs and the measurement agree that a handler cannot cancel, and because `save_post` is the documented callback after the write. It is not the gate.

Why this beats the alternatives:

- Keep assigning the operator type's `__call__`: works on 4.2 and 5.0, dead on 5.1+ (immutable C type), and it is the call path Blender removed for speed.
- Patch `bpy.ops.wm`: a new module on every access, on 4.2 as well as 5.x, and the module type is immutable.
- `save_pre` alone: measured not to stop the write on 4.2.0 or 5.3.1.
- `save_post` deletion alone: the file exists until the handler runs, `bpy.data.filepath` can still name it, and the caller sees no exception. The existing test would pass via `OPS NOFILE` with the gate still missing. The proxy is what raises.
- A version check, or pinning CI to 4.2: leaves 5.1+ machines unguarded. One code path serves both.

Thresholds: none. Acceptance is the behaviour in section 4.

What it will not handle:

- A reference taken before `install()` (`ops = bpy.ops`, `from bpy import ops`, `sys.modules["bpy.ops"]`).
- A direct call through the private C module `_bpy.ops`.
- A save that does not go through `bpy.ops` (a C-side file write). Background mode, which is how the bridge runs scripts, goes through `bpy.ops`.
- The backstop does not delete a blend written outside the claim directory, and it does not restore a file that was overwritten in place (that path was already in the snapshot, and `undo_foreign_writes` keeps it). Those two are the proxy's job.
- The backstop can leave `bpy.data.filepath` pointing at a path it just deleted, and the file exists for the moment between the write and `save_post`.

## 4. Tests

General rules. No building, path or machine.

Known-good (must pass on 4.2 and on 5.3):

- After `install()`, `bpy.ops.wm.save_as_mainfile` on a scene that holds another id's objects raises `RuntimeError` and creates no file (`OPS_REFUSED NOFILE`). This is the existing `test_live_save_refused`. It is not changed. A `save_new.save` of a matching scene before that install still returns `SAVE_OK`, and the refused `save_new.save` still leaves no file.
- A matching scene's guarded `save_as_mainfile` calls the real operator. `bpy.ops.wm.read_factory_settings` is not guarded. `poll` on a guarded save operator does not raise and does not count as a save.
- `save_post` leaves a new blend in place when the scene matches the claim.
- `save_post` with no `save_pre` snapshot deletes nothing, including when the scene is refused. Otherwise a stray callback would remove every blend in the claim directory.

Known-bad (real failures, must fail against the code this note describes; indexed from `tests/known_bad/README.md`, checks in `tests/test_gate_owned.py`):

- `install()` returns success when the `bpy.ops` attribute cannot be replaced. That is the swallowed `TypeError` on 5.3.1. The new rule: `install()` raises, and the attribute is unchanged.
- An operator save of a scene that holds another id's objects writes the file (`OPS WROTE` on 5.3.1). `test_live_save_refused` stays the Blender check. A stand-in without Blender asserts the real callable was not entered.
- A `save_pre` raise means the new blend is gone. Measured false when the wrap is off (`HANDLER_ONLY_RESULT WROTE`). `save_post` must remove that new blend and keep the blend that existed before the attempt.

Heavy run: `HANDOFF.md`, "Run on Ubuntu". Pass rule: `python tests/test_gate_owned.py --blender "$BLENDER"` exits 0 on Blender 5.3.1, and the output contains `OPS_REFUSED NOFILE` and `ALL PASSED`. CI already runs that file on 4.2.0.
