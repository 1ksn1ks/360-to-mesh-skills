"""Card suite with M1 patched in at run time (plane-detection-rootcause-3.md P4). Writes nothing in the repo."""
import sys
from pathlib import Path

REPO, PATCH = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(REPO / "tests"))
import test_structure_card as T  # noqa: E402  (puts the outline-fit scripts on sys.path)
import planes_o3d as po  # noqa: E402

exec(compile(PATCH.read_text(encoding="utf-8"), str(PATCH), "exec"), po.__dict__)
sys.argv = [sys.argv[0]]
raise SystemExit(T.main())
