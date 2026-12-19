"""Copy policies/ (canonical) into backend/policies/ so `sam build` bundles them,
and backend/data/zones.json into the frontend (zone and hotspot names for the PWA).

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
shutil.copyfile(root / "backend" / "data" / "zones.json", zones / "zones.json")
print(f"synced zones -> {zones.relative_to(root)}")
