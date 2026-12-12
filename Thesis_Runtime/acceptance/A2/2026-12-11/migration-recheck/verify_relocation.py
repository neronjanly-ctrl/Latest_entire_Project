"""Archive the post-migration checks using the unmodified configured seed path."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

repo = Path(sys.argv[1]).resolve()
out = Path(__file__).resolve().parent
sys.path.insert(0, str(repo / "src"))
import ra_target_selection.config as config_module
from ra_target_selection.config import ensure_writable_runtime_dir, load_selection_config
from ra_target_selection.errors import ReadOnlyBoundaryError
from ra_target_selection.sources.historical_seeds import load_historical_seeds

cfg = load_selection_config(repo / "configs/selection_config.yaml")
bundle = load_historical_seeds(cfg, repo_root=repo)
before = hashlib.sha256(bundle.input_path.read_bytes()).hexdigest()
assert len(bundle.records) == 64
assert all(r.historical_seed and not r.auto_include_in_core for r in bundle.records)
assert config_module.__file__ == str(repo / "src/ra_target_selection/config.py")
legacy = repo.parent.parent
protected = [legacy / name for name in ("EXP1_/ExpA", "EXP1_/ExpA_v2", "CKB_process_v2",
                                       "CKB_DataProcess", "CKB_RuntimeData")]
protected += [repo.parent / "Thesis_Project_wave1b", Path("/mnt/c/RA-KDP")]
boundary_checks = {}
for root in protected:
    try:
        ensure_writable_runtime_dir(root / "__probe_never_created__", repo_root=repo)
    except ReadOnlyBoundaryError:
        boundary_checks[str(root)] = "BLOCKED_AS_REQUIRED"
    else:
        raise AssertionError(f"Unprotected historical/source root: {root}")
runtime = repo.parent / "Thesis_Runtime/target_selection/future_run"
assert ensure_writable_runtime_dir(runtime, repo_root=repo) == runtime.resolve()

command = [str(repo / ".venv/bin/pytest"), "-vv", "-p", "no:cacheprovider",
           f"--junitxml={out / 'pytest.xml'}"]
run = subprocess.run(command, cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
(out / "pytest.log").write_text(run.stdout, encoding="utf-8", newline="\n")
suite = ET.parse(out / "pytest.xml").getroot().find("testsuite")
after = hashlib.sha256(bundle.input_path.read_bytes()).hexdigest()
assert before == after == cfg["historical_seeds"]["targets_64_sha256"]
versions = subprocess.run([str(repo / ".venv/bin/pip"), "check"], cwd=repo,
                          text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
(out / "pip-check.log").write_text(versions.stdout, encoding="utf-8")
proof = {"pytest_exit_code": run.returncode, "pytest": suite.attrib, "pytest_command": command,
         "seed_path_from_config": str(bundle.input_path), "seed_count": len(bundle.records),
         "seed_sha256_before": before, "seed_sha256_after": after, "config_path_override": False,
         "boundary_checks": boundary_checks, "boundary_probe_writes": False,
         "allowed_runtime": str(runtime), "module_file": config_module.__file__,
         "python": sys.version, "pip_check_exit_code": versions.returncode,
         "human_scientific_signoff": None}
(out / "evidence.json").write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
print(run.stdout.splitlines()[-1])
print(versions.stdout.strip())
print("Real configured seeds and historical boundaries verified; no path override.")
sys.exit(run.returncode or versions.returncode)
