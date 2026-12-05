"""Package the two real development runs for portable, persistent MLflow startup."""
import json
import shutil
import sqlite3
from pathlib import Path

root = Path("evidence")
seed = root / "mlflow-seed"
seed.mkdir(exist_ok=True)
source = sqlite3.connect(root / "mlflow.db")
target = sqlite3.connect(seed / "mlflow.db")
source.backup(target)
source.close()
for exp, in target.execute("SELECT experiment_id FROM experiments").fetchall():
    target.execute("UPDATE experiments SET artifact_location=? WHERE experiment_id=?", (f"mlflow-artifacts:/{exp}", exp))
for run, exp, uri in target.execute("SELECT run_uuid,experiment_id,artifact_uri FROM runs").fetchall():
    path = Path(uri.removeprefix("file:"))
    shutil.copytree(path, seed / "artifacts" / str(exp) / run / "artifacts", dirs_exist_ok=True)
    target.execute("UPDATE runs SET artifact_uri=? WHERE run_uuid=?", (f"mlflow-artifacts:/{exp}/{run}/artifacts", run))
target.commit()
target.close()
print(json.dumps({"export": str(seed), "portable": True}))
