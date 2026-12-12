"""Repair only old workspace prefixes in local venv entry points; keep dependencies."""
import importlib.metadata
import json
from pathlib import Path
import re
import sys

repo = Path(sys.argv[1]).resolve()
out = Path(__file__).resolve().parent
old = "/mnt/c/Users/14602/Desktop/RA_Study/CKB_MAS/Thesis_Project_wave1a"
new = str(repo)
assert repo.name == "Thesis_Project_wave1a" and repo.parent.name == "Latest_entire_Project"
venv = repo / ".venv"
assert Path(sys.prefix).resolve() == venv
versions_before = {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()}
candidates = list((venv / "bin").iterdir()) + [venv / "pyvenv.cfg"]
candidates += list((venv / "lib/python3.12/site-packages").glob("*.pth"))
changed = []
for path in candidates:
    if path.is_symlink() or not path.is_file():
        continue
    try:
        original = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        continue
    if old not in original:
        continue
    relative = path.relative_to(venv)
    backup = out / "venv-before" / relative
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_bytes(path.read_bytes())
    path.write_text(original.replace(old, new), encoding="utf-8", newline="")
    changed.append(str(relative))
versions_after = {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()}
assert versions_before == versions_after
locked = {}
for line in (repo / "configs/requirements_wave1a.lock").read_text().splitlines():
    if "==" in line and not line.startswith("#"):
        name, expected = line.split("==", 1)
        actual = importlib.metadata.version(name)
        assert actual == expected, (name, expected, actual)
        locked[name] = actual
proof = {"changed_local_environment_files": changed, "dependency_versions_unchanged": True,
         "locked_versions_verified": locked, "python": sys.version, "prefix": sys.prefix,
         "old_prefix": old, "new_prefix": new}
(out / "venv-repair.json").write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
print(json.dumps(proof, indent=2))
