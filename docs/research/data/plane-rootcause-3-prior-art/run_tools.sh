#!/usr/bin/env bash
# Run every installed prior-art tool on the six prepared clouds.
# Inputs live in ~/tools/prior-art/work/<case>/ (prep_inputs.py writes them).
# Outputs land next to the inputs; analyze.py turns them into the result JSONs.
set -u
PA=$HOME/tools/prior-art
CASES="chimney patch outshot07 outshot10 gable hip"

# ---- roofer 1.0.0 (self-contained binary; needs its bundled GDAL/PROJ data)
export GDAL_DATA=$PA/share/gdal PROJ_DATA=$PA/share/proj
for case in $CASES; do
  w=$PA/work/$case
  t0=$(date +%s.%N)
  ( cd "$w" && $PA/bin/roofer "$case.las" "footprints_$case.geojson" roofer-out ) > "$w/roofer.log" 2>&1
  rc=$?
  t1=$(date +%s.%N)
  echo "$case roofer exit=$rc $(echo "$t1 $t0" | awk '{printf "%.1f s", $1-$2}')"
done

# ---- PolyFit 1.6.0 (wheel module `polyfit`; reads vg/bvg only, so input is .vg)
$PA/venv-polyfit/bin/python - <<'PY' | tee "$PA/work/polyfit.log"
import time
from pathlib import Path
import polyfit

polyfit.initialize()
for case in ("chimney", "patch", "outshot07", "outshot10", "gable", "hip"):
    w = Path.home() / "tools" / "prior-art" / "work" / case
    t0 = time.time()
    try:
        pc = polyfit.read_point_set(str(w / f"{case}.vg"))
        if pc is None:
            print(f"{case} polyfit: reader returned None")
            continue
        mesh = polyfit.reconstruct(pc)
        ok = polyfit.save_mesh(str(w / f"{case}_polyfit.obj"), mesh)
        print(f"{case} polyfit: save={ok} {time.time() - t0:.1f} s")
    except Exception as exc:  # noqa: BLE001
        print(f"{case} polyfit: FAIL {type(exc).__name__}: {exc}")
PY

# ---- CGAL 6.2.1 kinetic surface reconstruction (ksr_parameters, defaults)
for case in $CASES; do
  w=$PA/work/$case
  mkdir -p "$w/ksr"
  t0=$(date +%s.%N)
  ( cd "$w/ksr" && $PA/ksr-build/ksr_parameters -data "$w/$case.xyz" ) > "$w/ksr.log" 2>&1
  rc=$?
  t1=$(date +%s.%N)
  echo "$case ksr exit=$rc $(echo "$t1 $t0" | awk '{printf "%.1f s", $1-$2}')"
done

# ---- City3D CLI_Example_2 (one binary run over data/building_instances)
# The repo's sample buildings were moved to data/building_instances_samples/ once,
# so only the six case clouds are processed. Outputs appear beside the inputs.
t0=$(date +%s.%N)
$PA/City3D/build/bin/CLI_Example_2 > "$PA/work/city3d.log" 2>&1
rc=$?
t1=$(date +%s.%N)
echo "city3d exit=$rc $(echo "$t1 $t0" | awk '{printf "%.1f s", $1-$2}')"
for case in $CASES; do
  src=$PA/City3D/data/building_instances
  for suf in _ReconstructedModel.obj _GeneratedFootprint.obj; do
    [ -f "$src/$case$suf" ] && cp "$src/$case$suf" "$PA/work/$case/"
  done
done