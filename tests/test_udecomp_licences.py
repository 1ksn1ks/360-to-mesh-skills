#!/usr/bin/env python3
"""Spec 011 rule checks L1 and L2 (research note section 10): the universal decomposition library stays MIT-safe.

    python tests/test_udecomp_licences.py

L1: udecomp/ imports only the standard library, numpy and scipy; requirements.txt and the installed environment
hold none of the excluded packages (SAM, AGPL LSD, SuperPoint-based matchers); no weight files are committed.
L2: the research note pins LIMAP to SOLD2. Also: no personal paths in the library. Standard library only.
Research note: docs/research/universal-decomposition.md
"""
import ast
import re
import sys
from importlib import metadata

from udecomp_testlib import ROOT, check, run

LIB = ROOT / "udecomp"
ALLOWED = {"numpy", "scipy", "udecomp"}
EXCLUDED = re.compile(r"^(segment[-_]anything.*|sam2?|sam[-_].*|pytlsd|superpoint.*|superglue.*|gluestick.*|"
                      r"lsd[-_]?python)$", re.I)
WEIGHTS = {".pt", ".pth", ".ckpt", ".safetensors", ".onnx", ".h5"}


def _stdlib():
    names = set(getattr(sys, "stdlib_module_names", ()))
    return names or {"math", "sys", "os", "json", "re", "time", "pathlib", "itertools", "functools", "collections"}


def test_l1_library_imports():
    std = _stdlib()
    for f in sorted(LIB.glob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [] if node.level else [(node.module or "").split(".")[0]]
            else:
                continue
            for m in mods:
                check(m in ALLOWED or m in std, f"{f.name} imports {m}: only stdlib, numpy and scipy are allowed")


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
