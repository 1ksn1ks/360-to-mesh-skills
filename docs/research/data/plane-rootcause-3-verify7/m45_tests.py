"""Card suite with M1 and M4, and M5 when the third argument is m5 (section 7.10). Writes nothing in the repo."""
import sys
from pathlib import Path

REPO, OUT = Path(sys.argv[1]), Path(sys.argv[2])
WITH_M5 = len(sys.argv) > 3 and sys.argv[3] == "m5"
sys.path.insert(0, str(REPO / "tests"))
import test_structure_card as T  # noqa: E402  (puts the outline-fit scripts on sys.path)
import structure_card as sc  # noqa: E402
import planes_o3d as po  # noqa: E402

for name in ("m1_patch.py", "m4_patch.py"):
    exec(compile((OUT / name).read_text(encoding="utf-8"), name, "exec"), po.__dict__)
if WITH_M5:
    exec(compile((OUT / "m5_patch.py").read_text(encoding="utf-8"), "m5_patch.py", "exec"), sc.__dict__)
sys.argv = [sys.argv[0]]
raise SystemExit(T.main())
