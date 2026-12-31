"""Run local checks against the actual LokSuno policy evaluator. Never submits a grievance."""

from datetime import date
import json
from pathlib import Path
import sys

here = Path(__file__).resolve().parent
if len(sys.argv) != 2:
    raise SystemExit("Pass the path to STEELIX/01_Source_Code (or hackfusion-grievance-platform) as the only argument.")
arg_path = Path(sys.argv[1]).resolve()
if (arg_path / "Backend/app/features/versioned_policy/evaluator.py").is_file():
    backend_dir = arg_path / "Backend"
    app = arg_path / "Other_Files/hackfusion-grievance-platform"
elif (arg_path / "backend/app/features/versioned_policy/evaluator.py").is_file():
    backend_dir = arg_path / "backend"
    app = arg_path
else:
    raise SystemExit("Use STEELIX/01_Source_Code or the reassembled application folder.")
sys.path[:0] = [str(backend_dir), str(app)]
from app.features.versioned_policy.evaluator import evaluate_effective_policy, load_policy_snapshot

samples = json.loads((here / "Sample_Test_Data/policy_examples.json").read_text(encoding="utf8"))
snapshots = {v: load_policy_snapshot(v, repo_root=app, policy_updates_dir=app / "HackFusion_Policy_Updates")
             for v in ("V1", "V2", "V3", "V4")}
for row in samples:
    result = evaluate_effective_policy(
        snapshots[row["version"]], category_id=row["category"], taluka_name=row["taluka"],
        submitted_date=date.fromisoformat(row["submitted"]), answers=row["answers"],
    )
    actual = dict(department=result.responsible_department_id, days=result.sla_days,
                  review=result.requires_human_review, follow_up=bool(result.missing_or_invalid_fields))
    print(row["id"], row["version"], row["taluka"], actual["department"], result.due_date,
          "human review" if actual["review"] else "standard checks",
          "follow-up" if actual["follow_up"] else "fields complete")
    if actual != row["expected"]:
        raise SystemExit(f"Mismatch for {row['id']} {row['version']}. Expected {row['expected']}, got {actual}")
    if row["category"] == "C005" and not (result.identity_hiding and not result.auto_resolution_allowed):
        raise SystemExit("Protected case did not retain its safeguards")
print(f"{len(samples)} checks passed. The dates are policy deadlines, not completion claims.")
