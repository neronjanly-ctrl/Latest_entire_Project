"""Read-only A2 acceptance checks; writes evidence beside this script."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

repo = Path(sys.argv[1]).resolve()
seed = Path(sys.argv[2]).resolve()
out = Path(__file__).resolve().parent
sys.path.insert(0, str(repo / "src"))

from jsonschema.validators import validator_for
from ra_target_selection.config import load_selection_config
from ra_target_selection.sources.base import (
    build_source_manifest, to_plain_data, validate_source_manifest,
)
from ra_target_selection.sources.historical_seeds import load_historical_seeds

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

seed_hash_before = digest(seed)
command = [sys.executable, "-m", "pytest", "-vv", "-p", "no:cacheprovider",
           f"--junitxml={out / 'pytest.xml'}"]
result = subprocess.run(command, cwd=repo, text=True, stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, check=False)
(out / "pytest.log").write_text(result.stdout, encoding="utf-8", newline="\n")

cfg = to_plain_data(load_selection_config(repo / "configs/selection_config.yaml"))
configured_path = (repo / cfg["historical_seeds"]["targets_64_path"]).resolve()
# Diagnostic only: change the in-memory path; do not change the frozen YAML.
cfg["historical_seeds"]["targets_64_path"] = str(seed)
bundle = load_historical_seeds(cfg, repo_root=repo)
manifest = build_source_manifest(run_id="a2-acceptance-seed-diagnostic",
                                 source_entries=[bundle.manifest_entry])
validate_source_manifest(manifest)
assert len(bundle.records) == 64
assert all(r.historical_seed and not r.auto_include_in_core for r in bundle.records)
assert seed_hash_before == digest(seed) == cfg["historical_seeds"]["targets_64_sha256"]

schema_checks = {}
for name in ("disease_scope", "pathway_scope", "source_manifest"):
    schema = json.loads((repo / f"schemas/{name}.schema.json").read_text(encoding="utf-8"))
    validator_for(schema).check_schema(schema)
    schema_checks[name] = "PASS"

files = [
    "configs/disease_scope.yaml", "configs/pathway_scope.yaml",
    "schemas/disease_scope.schema.json", "schemas/pathway_scope.schema.json",
    "schemas/source_manifest.schema.json", "src/ra_target_selection/identity.py",
    "src/ra_target_selection/sources/__init__.py",
    "src/ra_target_selection/sources/base.py",
    "src/ra_target_selection/sources/historical_seeds.py",
    "tests/test_identity_and_scopes.py", "configs/selection_config.yaml",
]
proof = {
    "acceptance_state": "BLOCKED_MIGRATION",
    "python": sys.version, "executable": sys.executable,
    "repository": str(repo), "pytest_command": command,
    "pytest_exit_code": result.returncode,
    "configured_seed_path": str(configured_path),
    "configured_seed_exists": configured_path.is_file(),
    "actual_seed_path": str(seed), "seed_sha256": seed_hash_before,
    "seed_unchanged": seed_hash_before == digest(seed),
    "diagnostic_seed_count": len(bundle.records),
    "diagnostic_all_historical_seed_true": all(r.historical_seed for r in bundle.records),
    "diagnostic_all_auto_include_in_core_false": all(not r.auto_include_in_core for r in bundle.records),
    "diagnostic_override": "in-memory seed path only; not a passing configured full-suite run",
    "schema_self_validation": schema_checks,
    "files_sha256": {name: digest(repo / name) for name in files},
    "human_approval": None, "scientific_signoff": None,
}
(out / "evidence.json").write_text(json.dumps(proof, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                                   encoding="utf-8", newline="\n")
print(result.stdout.splitlines()[-1])
print("Seed diagnostic: 64 records, frozen hash and flags verified; historical file unchanged.")
print("Evidence written:", out)
