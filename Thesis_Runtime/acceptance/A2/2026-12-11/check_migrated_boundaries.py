"""Probe path guards without creating or writing anything in the tested roots."""
import json
from pathlib import Path
import sys

repo = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(repo / "src"))
from ra_target_selection.config import ensure_writable_runtime_dir
from ra_target_selection.errors import ReadOnlyBoundaryError

workspace = repo.parent.parent
roots = [workspace / "EXP1_" / "ExpA_v2", workspace / "CKB_process_v2",
         workspace / "CKB_DataProcess"]
results = []
for root in roots:
    try:
        ensure_writable_runtime_dir(root / "__acceptance_probe_never_created__", repo_root=repo)
        blocked = False
    except ReadOnlyBoundaryError:
        blocked = True
    results.append({"root": str(root), "exists": root.is_dir(),
                    "guard_blocks_write_path": blocked, "filesystem_write_attempted": False})
output = Path(__file__).resolve().parent / "migrated-boundaries.json"
output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8", newline="\n")
print(json.dumps(results, indent=2))
