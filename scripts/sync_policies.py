"""Copy policies/ (canonical) into backend/policies/ so `sam build` bundles them,
and backend/data/zones.json + walkways.json into the frontend (places and walking
routes for the PWA's offline map and mock mode).

Run before `sam build`. Tests fail if either copy drifts.
"""
import shutil
from pathlib import Path

root = Path(__file__).resolve().parent.parent
dst = root / "backend" / "policies"
dst.mkdir(exist_ok=True)
for name in ("schema.cedarschema", "rules.cedar"):
    shutil.copyfile(root / "policies" / name, dst / name)
print(f"synced policies -> {dst.relative_to(root)}")
zones = root / "frontend" / "src" / "data"
zones.mkdir(exist_ok=True)
for name in ("zones.json", "walkways.json"):
    shutil.copyfile(root / "backend" / "data" / name, zones / name)
print(f"synced zones and walkways -> {zones.relative_to(root)}")
