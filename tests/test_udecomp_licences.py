#!/usr/bin/env python3
"""Spec 011 rule checks L1 and L2 (research note section 10): the universal decomposition library stays MIT-safe.

    python tests/test_udecomp_licences.py

L1: udecomp/ imports only the standard library, numpy and scipy; the one optional dependency, manifold3d
(Apache-2.0), is imported only inside functions of udecomp/build.py (Spec 014), and Pillow (MIT-CMU) only inside
udecomp/imgio.py's JPEG/TIFF reader (Spec 015), so udecomp.pipeline, .build, .cli, .render and .imgio import with
manifold3d, Pillow and bpy absent; requirements.txt and the installed environment hold none of the
excluded packages (SAM, AGPL LSD, SuperPoint-based matchers, GPL plyfile); no weight files are committed.
L2: the research note pins LIMAP to SOLD2. Also: no personal paths in the library. Standard library only.
Research note: docs/research/universal-decomposition.md
"""
import ast
import re
import subprocess
import sys
from importlib import metadata

from udecomp_testlib import ROOT, check, run

LIB = ROOT / "udecomp"
ALLOWED = {"numpy", "scipy", "udecomp"}
OPTIONAL = {"build.py": {"manifold3d"},      # optional builder dependency: only inside functions (lazy)
            "imgio.py": {"PIL"}}             # Pillow (MIT-CMU), optional: JPEG/TIFF frames; PNG is read natively
EXCLUDED = re.compile(r"^(segment[-_]anything.*|sam2?|sam[-_].*|pytlsd|superpoint.*|superglue.*|gluestick.*|"
                      r"lsd[-_]?python|plyfile)$", re.I)
WEIGHTS = {".pt", ".pth", ".ckpt", ".safetensors", ".onnx", ".h5"}


def _stdlib():
    names = set(getattr(sys, "stdlib_module_names", ()))
    return names or {"math", "sys", "os", "json", "re", "time", "pathlib", "itertools", "functools", "collections"}


def _imports(tree):
    """(module, inside a function) for every import in the file."""
    out = []

    def walk(node, in_fn):
        for ch in ast.iter_child_nodes(node):
            fn = in_fn or isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
            if isinstance(ch, ast.Import):
                out.extend((a.name.split(".")[0], in_fn) for a in ch.names)
            elif isinstance(ch, ast.ImportFrom) and not ch.level:
                out.append(((ch.module or "").split(".")[0], in_fn))
            walk(ch, fn)
    walk(tree, False)
    return out


def test_l1_library_imports():
    std = _stdlib()
    for f in sorted(LIB.glob("*.py")):
        for m, in_fn in _imports(ast.parse(f.read_text(encoding="utf-8"))):
            if m in OPTIONAL.get(f.name, ()):
                check(in_fn, f"{f.name} imports the optional {m} at module level: import it inside a function")
                continue
            check(m in ALLOWED or m in std, f"{f.name} imports {m}: only stdlib, numpy and scipy are allowed")


def test_l1_core_imports_without_optional_packages():
    code = ("import sys; sys.modules['manifold3d'] = None; sys.modules['bpy'] = None; sys.modules['PIL'] = None; "
            "import udecomp.pipeline, udecomp.build, udecomp.cli, udecomp.cloudio, udecomp.meshio, udecomp.render, "
            "udecomp.imgio, udecomp.volumes, udecomp.outline, udecomp.repair; print('ok')")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT))
    check(r.returncode == 0 and r.stdout.strip() == "ok", f"udecomp needs an optional package to import: {r.stderr}")


def test_l1_known_bad_module_level_import_is_caught():
    bad = ast.parse("import numpy\nimport manifold3d\ndef f():\n    import manifold3d\n")
    flags = _imports(bad)
    check(("manifold3d", False) in flags and ("manifold3d", True) in flags, f"import scan missed a case: {flags}")


def test_l1_no_excluded_packages():
    req = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    for line in req:
        name = re.split(r"[<>=\s#\[]", line.strip(), maxsplit=1)[0]
        if name:
            check(not EXCLUDED.match(name), f"requirements.txt lists the excluded package {name}")
    for dist in metadata.distributions():
        name = dist.metadata.get("Name") or ""
        check(not EXCLUDED.match(name), f"excluded package installed: {name}")


def test_l1_no_weight_files():
    for p in ROOT.rglob("*"):
        if ".git" in p.parts or not p.is_file():
            continue
        check(p.suffix.lower() not in WEIGHTS, f"weight file committed: {p.relative_to(ROOT)}")
        if "map-anything" in p.name.lower():
            check("apache" in p.name.lower(), f"non-Apache MapAnything file: {p.name}")


def test_l2_limap_pinned_to_sold2():
    note = (ROOT / "docs" / "research" / "universal-decomposition.md").read_text(encoding="utf-8")
    for key in ("line2d.detector  = sold2", "line2d.extractor = sold2", "line2d.matcher   = sold2"):
        check(key in note, f"research note lost the pinned LIMAP setting '{key}'")


def test_no_personal_paths_in_library():
    bad = re.compile(r"([A-Za-z]:\\\\Users|/home/[a-z]|/Users/[A-Za-z]|OneDrive)")
    for f in sorted(LIB.glob("*.py")):
        hit = bad.search(f.read_text(encoding="utf-8"))
        check(hit is None, f"{f.name} contains a personal path ({hit and hit.group(0)})")


if __name__ == "__main__":
    run(dict(globals()), "udecomp licence rules")
