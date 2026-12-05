"""Seed real development runs only on a new tracking volume; never overwrite live runs."""
import shutil
from pathlib import Path

seed, destination = Path("/seed/mlflow-seed"), Path("/mlflow")
if not (destination / "mlflow.db").exists():
    shutil.copytree(seed / "artifacts", destination / "artifacts", dirs_exist_ok=True)
    shutil.copyfile(seed / "mlflow.db", destination / "mlflow.db")
