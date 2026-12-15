# Session guard vs Blender 5.x: immutable operator types

Status: superseded by [session-guard-fix.md](session-guard-fix.md). This file is the measurement; the fix is in that note.
Fix attempts: 0

## 1. Root cause

`tests/test_gate_owned.py::test_live_save_refused` fails on Blender 5.3.1 and passes on the CI-pinned 4.2.0
(`.github/workflows/ci.yml:120` `BLENDER_VERSION: "4.2.0"`, run at `:174`).

Measured on both versions (Blender 5.3.1, hash 6dba84d9, built 2026-12-08; Blender 4.2.0 downloaded for the
comparison, background mode `-b --factory-startup`):

- Official run, 5.3.1: `python tests/test_gate_owned.py --blender <blender>` →
  `FAIL test_live_save_refused: ... OPS WROTE ...` then `FAILED: 1`. The assertion
  (`tests/test_gate_owned.py:362`) accepts `OPS_REFUSED NOFILE` or `OPS NOFILE`; 5.3.1 prints `OPS WROTE`
  and `stolen_ops.blend` exists.
- Same reproduction script on 4.2.0: `OPS_REFUSED NOFILE`, only `b01_v1.blend` on disk. CI behaviour confirmed.

Cause chain, all measured unless marked:

1. The only mechanism that ever blocked the save is the operator-class wrap:
   `_wrap_save_ops()` patches `type(bpy.ops.wm.save_as_mainfile).__call__`
   (`.claude/skills/360-staged-modelling/scripts/session_guard.py:166` and `:180`). On 5.3.1 that type is
   `BPyOpFunction` — an immutable static C type in `builtins` — so `cls.__call__ = wrapped` raises
   `TypeError: cannot set '__call__' attribute of immutable type 'BPyOpFunction'`, which is caught by
   `except (AttributeError, TypeError): return False` (`session_guard.py:182-183`). Measured: after
   `install()`, `_WRAP["done"]` is `False` on 5.3.1.
2. `install()` ignores the `False` (`session_guard.py:194`) — the guard degrades to handler-only silently.
3. The `save_pre` handler (`session_guard.py:152-155`) raises `RuntimeError`, but Blender prints
   `Error in bpy.app.handlers.save_pre[0]` and **continues the save**. Measured on both versions: with the
   wrap disabled (`_WRAP["done"] = True` before `install`), a foreign-scene `save_as_mainfile` still writes
   the file — on 4.2.0 too (`HANDLER_ONLY_RESULT WROTE`, stolen file on disk). The API docs confirm handlers
   are notification-only: `save_pre` receives the filepath, type `list[Callable[[str], None]]`, no
   cancellation semantics. So the handler never blocked anything on any version; CI passed because of (1).
4. What Blender changed between 4.2 and 5.x — the bundled `scripts/modules/bpy/ops.py` (SPDX header
   `GPL-2.0-or-later`, present in both installs):
   - 4.2.0 defines a Python class `_BPyOpsSubModOp` (4.2 `ops.py:22`) whose `__call__` (`:92`) is patchable.
     Measured: one shared class across accesses (`same_cls True`), patch effective
     (`PATCH_OK` / `PATCH_EFFECTIVE intercepted`) — this is what the wrap relied on.
   - 5.3.1 deletes that class (diff removes lines 20-135) and returns
     `_op_create_function(module, func)` = the C `_bpy.ops.create_function` (5.3.1 `ops.py:10`, `:23`),
     which yields instances of the immutable `BPyOpFunction`. The comment at `ops.py:19` gives the reason:
     "Return a `BPyOpsCallable` object that bypasses Python `__call__` overhead for improved operator
     execution performance."

So: a Blender performance refactor removed the patchable operator class; the guard's wrap dies with a
swallowed `TypeError`, the handler fallback cannot block on any version, and `install()` hides the failure.
Result on 5.3.1: `bpy.ops.wm.save_as_mainfile` writes the foreign scene (`OPS WROTE`).

Additional measured facts that constrain the fix:

- `bpy.ops` is a stable module object (`bpy.ops is bpy.ops` → `True`) and assignment to it persists
  (`bpy.ops = <any object>` sticks). `bpy.ops.wm` is a **new module on every access** (`WM_same False`),
  with only the 7 standard module keys; operators resolve through the module's own `__getattr__`
  (PEP 562) on the immutable C module type.
- Therefore patching `bpy.ops.wm`'s `__getattr__` or its dict does not persist (measured: a fresh access
  still resolves `BPyOpFunction`, save not blocked), and the module type itself is immutable
  (`__getattr__` cannot be set on the type).
- `save_post` and `save_post_fail` handlers exist on both versions and persist.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| Blender bundled `scripts/modules/bpy/ops.py` (4.2.0 and 5.3.1 installs) | `<blender>/scripts/modules/bpy/ops.py` in each install | GPL-2.0-or-later (SPDX header in the file itself; the bundled `license/license.md` confirms Blender is GPL) | Exposes `bpy.ops` as Python modules; 4.2 returns patchable `_BPyOpsSubModOp` instances, 5.x returns C `BPyOpFunction` via `_bpy.ops.create_function` | The exact breaking change and its motive (bypass Python `__call__` for speed): the fix must not patch operator types or bundled internals |
| Blender Python API docs — `bpy.app.handlers` | https://docs.blender.org/api/current/bpy.app.handlers.html | not stated on the page; generated from Blender source (see bundled `license/license.md`) | `save_pre` / `save_post` / `save_post_fail` are notification handlers: filepath in, `None` out, no cancellation | Rule: `save_pre` can never be the hard gate; `save_post` runs after the write and is usable as a delete-backstop |
| CPython LICENSE (python/cpython) | https://github.com/python/cpython/blob/main/LICENSE | PSF License Version 2 (read from the repo's LICENSE) | Python semantics: static C types are immutable; module attribute lookup falls back to the module's own `__getattr__` (PEP 562) | Why `type.__call__ =` raises `TypeError` on `BPyOpFunction`, and why per-access `bpy.ops.wm` modules cannot carry a persistent patch |
| Blender 5.0 release notes — Python API | https://developer.blender.org/docs/release_notes/5.0/python_api/ | not stated on the page; Blender docs | 5.0 API change list, incl. "Bundled Modules Now Private" (bundled modules became private, should not be used by scripts) | Context: monkey-patching bundled internals is unsupported by Blender; keep the guard on public objects (`bpy.ops` attribute, handlers) |

No code copied from any source; the table records ideas and rules only.

## 3. Method

Chosen (two universal fixes, combinable; neither is version-branched):

- **Fix A — guard the stable `bpy.ops` attribute.** Replace `bpy.ops` with a proxy object whose
  `__getattr__` wraps operator callables: on call, if the operator idname is `wm.save_as_mainfile` or
  `wm.save_mainfile` and `refusal_now()` returns a reason, raise `RuntimeError`; otherwise call through.
  Everything else forwards to the real module. Measured feasible on 5.3.1: `bpy.ops` is stable and
  assignment persists. It never touches the operator type, so it works identically on 4.2 and 5.x.
- **Fix B — `save_post` delete-backstop.** Keep the `save_pre` raise as a loud signal, and add a
  `save_post` handler that deletes the just-written blend when the scene does not belong to the claim
  (reuses `undo_foreign_writes`). The existing test passes through its `OPS NOFILE` branch on every
  version. Trade-off: the foreign file exists briefly on disk, `bpy.data.filepath` still points at the
  stolen path, and the caller gets no exception — a weaker guarantee than A, so B is a backstop, not the
  primary.
- **Fix C — make `install()` loud.** Whatever interception is chosen, `install()` must report (or raise)
  when no mechanism is active; the ignored `_wrap_save_ops()` result (`session_guard.py:194`) is what
  turned a Blender API change into a silent hole.

Why it beats the alternatives:

- Keep patching the operator class (current code): dead on 5.x (immutable type), and Blender has stated
  operator callables deliberately bypass Python `__call__` — future versions move further from patchability.
- Patch `bpy.ops.wm`'s `__getattr__`/dict: dead — a new module per access (measured), immutable module type.
- Rely on `save_pre` alone: never worked on any version (measured on 4.2.0 and 5.3.1; docs: notification-only).
- `save_post` deletion alone: passes the test but leaves the file briefly written and the session state
  corrupted; keep only as a backstop.
- Pin CI to 4.2 and ignore 5.x: hides the regression on machines running newer Blender; the guard must be
  version-independent.

Thresholds: none numeric. Acceptance is behavioural: the existing `test_live_save_refused` passes on both
the CI pin (4.2.0) and 5.3.1, plus the new rule that `install()` fails loudly when no mechanism is active.

What it will not handle: references captured before `install()` (`ops = bpy.ops`), `from bpy import ops`,
direct use of the private C module `_bpy.ops`, and C-side saves (a desktop UI Ctrl-S; not applicable in
`-b` background mode, where the bridge runs scripts).

## 4. Tests

Written as general rules; each known-bad also goes in `tests/known_bad/`.

Known-good (must pass on 4.2.0 and 5.3.1):

- After `install()`, a `bpy.ops.wm.save_as_mainfile` on a scene holding a foreign id's objects raises
  `RuntimeError` and creates no target file (`OPS_REFUSED NOFILE`) — the existing
  `test_live_save_refused`; measured passing on 4.2.0 today.
- A legitimate `save_new.save` after `install()` succeeds (`SAVE_OK`), and the earlier refused request
  left no file (`EXISTS_AFTER_REFUSAL False`).
- `install()` on a build where no interception mechanism can attach reports failure instead of returning
  success (the silent-`False` case measured on 5.3.1 must become loud).

Known-bad (real failures measured here; must fail against the current code):

- On any build with immutable operator types, the wrap is silently off and an ops save writes the foreign
  blend (`OPS WROTE`) — current 5.3.1 behaviour.
- "A raised `save_pre` handler means no file" — false on every version: with the wrap disabled the save
  proceeds (measured `HANDLER_ONLY_RESULT WROTE` on 4.2.0).
- A patch on `bpy.ops.wm`'s module attributes/`__getattr__` blocks the save — does not persist across
  accesses (measured: fresh access resolves the unguarded operator, save not blocked).

**Run on Ubuntu** (heavy runs): CI job `blender` with the pinned 4.2.0 plus a local 5.3.1 run.
Pass rule: `python tests/test_gate_owned.py --blender <blender>` exits 0 on both.
