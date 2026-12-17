"""Copy policies/ (canonical) into backend/policies/ so `sam build` bundles them.

Run before `sam build`. tests/test_cedar_policies.py fails if the copy drifts.
"""
import shutil
from pathlib import Path

root = Path(__file__).resolve().parent.parent
dst = root / "backend" / "policies"
dst.mkdir(exist_ok=True)
for name in ("schema.cedarschema", "rules.cedar"):
    shutil.copyfile(root / "policies" / name, dst / name)
print(f"synced policies -> {dst.relative_to(root)}")
