"""Reproduce data and model results offline from the packaged DVC and MLflow artifacts."""

import argparse
import csv
import hashlib
import json
import math
import re
import sqlite3
import subprocess
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import mean, stdev
from time import perf_counter

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from src.data import FEATURES, features, labeled, validate


FIELDS = ("date", "open", "high", "low", "close", "volume")
ROOT = Path("evidence")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def canonical_hash(rows):
    return sha256(json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def read_bars(path, source=False):
    with path.open(newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)
        assert tuple(reader.fieldnames) == FIELDS + (("Name",) if source else ())
        rows = [
            {"date": row["date"], **{key: float(row[key]) for key in FIELDS[1:5]}, "volume": int(row["volume"])}
            for row in reader if not source or row["Name"] == "NVDA"
        ]
    dates = [date.fromisoformat(row["date"]) for row in rows]
    assert all(a < b for a, b in zip(dates, dates[1:]))
    assert all(all(math.isfinite(row[k]) for k in FIELDS[1:]) for row in rows)
    assert all(
        0 < row["low"] <= min(row["open"], row["close"])
        <= max(row["open"], row["close"]) <= row["high"] and row["volume"] >= 0
        for row in rows
    )
    validate(rows)
    return rows


def matrix(rows):
    closes = [row["close"] for row in rows]
    volume = [row["volume"] for row in rows]
    returns = [c / p - 1 for p, c in zip(closes, closes[1:])]
    values = []
    for i in range(20, len(rows)):
        row, close = rows[i], closes[i]
        values.append([
            returns[i - 1], close / closes[i - 5] - 1, close / closes[i - 10] - 1,
            (row["high"] - row["low"]) / close, (close - row["open"]) / close,
            stdev(returns[i - 20:i]), volume[i] / (mean(volume[i - 19:i + 1]) or 1),
            math.log1p(volume[i]) - math.log1p(volume[i - 1]),
        ])
    return np.asarray(values), np.asarray([int(c > p) for p, c in zip(closes, closes[1:])])


def metrics(y, p):
    correct = (p > 0.5) == y
    return {
        "accuracy": float(correct.mean()),
        "balanced_accuracy": float(mean([float(correct[y == cls].mean()) for cls in (0, 1)]))
        if len(set(y)) == 2 else None,
        "brier": float(np.mean((y - p) ** 2)),
        "log_loss": float(-np.mean(np.log(np.where(y == 1, p, 1 - p)))),
        "coverage": 1.0,
        "n": len(y),
    }


def logistic():
    return make_pipeline(StandardScaler(), LogisticRegression(C=0.05, max_iter=1000, random_state=42))


def probability(model, x, prior):
    return np.clip(0.25 * model.predict_proba(x)[:, 1] + 0.75 * prior, 0.05, 0.95)


def evaluate(model, x, y, train, test):
    start = perf_counter()
    model.fit(x[train], y[train])
    fit_seconds = perf_counter() - start
    start = perf_counter()
    p = probability(model, x[test], y[train].mean())
    timing = {
        "fit_seconds": fit_seconds,
        "batch_predict_ms_per_row": (perf_counter() - start) * 1000 / len(test),
    }
    return model, p, timing


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit_snapshot(manifest, db):
    pointer = Path(manifest["dataset_dvc_path"])
    dataset = pointer.with_suffix("")
    original_pointer = subprocess.check_output(
        ["git", "show", f"{manifest['dataset_git_revision']}:{pointer.as_posix()}"]
    )
    assert original_pointer.splitlines() == pointer.read_bytes().splitlines()
    assert hashlib.md5(dataset.read_bytes()).hexdigest() == re.search(rb"md5: ([a-f0-9]+)", original_pointer)[1].decode()
    rows = read_bars(dataset)
    artifact = ROOT / manifest["model_path"]
    assert sha256(artifact.read_bytes()) == manifest["model_sha256"]
    version = manifest["model_version"]
    assert rows == read_json(ROOT / "models" / f"{version}-data.json")
    assert canonical_hash(rows) == manifest["data_sha256"] and rows[-1]["date"] == manifest["trained_through"]
    assert len(rows) == manifest["rows"]

    run = manifest["mlflow_run_id"]
    status, uri = db.execute("SELECT status, artifact_uri FROM runs WHERE run_uuid=?", (run,)).fetchone()
    params = dict(db.execute("SELECT key, value FROM params WHERE run_uuid=?", (run,)))
    logged_metrics = dict(db.execute("SELECT key, value FROM latest_metrics WHERE run_uuid=?", (run,)))
    seed_artifacts = ROOT / "mlflow-seed/artifacts" / uri.removeprefix("mlflow-artifacts:/")
    assert status == "FINISHED" and uri.startswith("mlflow-artifacts:/")
    assert params["data_sha256"] == manifest["data_sha256"]
    assert sha256((seed_artifacts / artifact.name).read_bytes()) == manifest["model_sha256"]
    assert read_json(seed_artifacts / f"{version}-data.json") == rows

    x, directions = matrix(rows)
    x, y = x[:-1], directions[20:]
    production_x, production_y, positions = labeled(rows)
    np.testing.assert_array_equal(positions, np.arange(20, len(rows) - 1))
    np.testing.assert_allclose(x, production_x, rtol=1e-9, atol=1e-10)
    np.testing.assert_array_equal(y, production_y)
    start = next(j for j, i in enumerate(positions) if rows[i]["date"] == manifest["evaluation_start"])
    assert int(params["train_rows"]) == start and int(params["eval_rows"]) == len(y) - start
    assert rows[positions[start - 1] + 1]["date"] == manifest["evaluation_fit_label_cutoff"]
    fitted, p, timing = evaluate(logistic(), x, y, np.arange(start), np.arange(start, len(y)))
    heldout = metrics(y[start:], p)
    baseline = np.clip([directions[max(0, i - 60):i].mean() for i in positions[start:]], 0.05, 0.95)
    heldout_base = metrics(y[start:], baseline)
    for key, expected in manifest["validation"].items():
        assert math.isclose(heldout[key], expected, abs_tol=1e-9, rel_tol=1e-9)
        assert logged_metrics[f"validation_{key}"] == expected
    assert math.isclose(heldout_base["brier"], logged_metrics["baseline_brier"], abs_tol=1e-12)
    assert math.isclose(heldout_base["brier"], manifest["baseline"]["brier"], abs_tol=1e-12)

    cutoff = positions[start]
    altered = rows[:cutoff + 1] + [
        {**row, **{key: row[key] * (3 + j % 4) for key in FIELDS[1:5]}, "volume": row["volume"] * 11}
        for j, row in enumerate(rows[cutoff + 1:])
    ]
    before = features(rows).iloc[[cutoff]].to_numpy()
    after = features(altered).iloc[[cutoff]].to_numpy()
    np.testing.assert_array_equal(before, after)
    np.testing.assert_array_equal(probability(fitted, before, y[:start].mean()),
                                  probability(fitted, after, y[:start].mean()))
    load_started = perf_counter()
    reloaded = joblib.load(artifact)
    timing["artifact_load_seconds"] = perf_counter() - load_started
    refitted = logistic().fit(x, y)
    np.testing.assert_allclose(probability(refitted, x, y.mean()),
                               probability(reloaded["estimator"], features(rows).iloc[positions], reloaded["prior"]),
                               rtol=1e-9, atol=1e-10)
    report = {
        "dvc_pointer": pointer.as_posix(), "dvc_revision": manifest["dataset_git_revision"],
        "csv_md5": hashlib.md5(dataset.read_bytes()).hexdigest(), "data_sha256": manifest["data_sha256"],
        "rows": len(rows), "model_sha256": manifest["model_sha256"], "mlflow_run": run,
        "model_version": version, "evaluation_start": manifest["evaluation_start"],
        "last_label_available": rows[-1]["date"], "held_out": heldout,
        "causal_baseline": heldout_base, "brier_skill": 1 - heldout["brier"] / heldout_base["brier"], "timing": timing,
        "feature_and_prediction_invariant_under_future_perturbation": True,
        "deployed_artifact_refit_reproduces_probabilities": True,
    }
    return report, rows, x, y, directions, positions, start


def walk_forward(rows, x, y, directions, positions, holdout_start):
    folds = []
    # Reserve the full held-out period, including its first close, from candidate comparison.
    before_holdout = x[:holdout_start - 1]
    for train, test in TimeSeriesSplit(n_splits=3, test_size=126).split(before_holdout):
        predictions = {"causal_baseline": np.clip([directions[i - 60:i].mean() for i in positions[test]], 0.05, 0.95)}
        timing = {}
        for name, model in (
            ("fixed_logistic", logistic()),
            ("constrained_boosting", HistGradientBoostingClassifier(
                max_iter=50, learning_rate=0.05, max_leaf_nodes=5, l2_regularization=1.0,
                early_stopping=False, random_state=42,
            )),
        ):
            _, predictions[name], timing[name] = evaluate(model, x, y, train, test)
        folds.append({
            "fit_rows": len(train), "fit_labels_visible_through": rows[positions[train[-1]] + 1]["date"],
            "first_forecast": rows[positions[test[0]]]["date"], "last_forecast": rows[positions[test[-1]]]["date"],
            "last_label_visible": rows[positions[test[-1]] + 1]["date"],
            "metrics": {name: metrics(y[test], p) for name, p in predictions.items()}, "timing": timing,
        })
    average = {
        name: {key: mean(fold["metrics"][name][key] for fold in folds) for key in ("brier", "log_loss", "accuracy", "balanced_accuracy", "coverage")}
        for name in folds[0]["metrics"]
    }
    return {"folds": folds, "mean_metrics": average}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Optional original instructor-supplied all-stocks CSV")
    parser.add_argument("--output", type=Path, default=ROOT / "model-audit.json")
    args = parser.parse_args()
    metadata = read_json(Path("data/source.json"))
    with closing(sqlite3.connect(f"file:{ROOT.as_posix()}/mlflow-seed/mlflow.db?mode=ro", uri=True)) as db, threadpool_limits(limits=1):
        first, initial, *_ = audit_snapshot(read_json(ROOT / "previous_model_manifest.json"), db)
        final, rows, x, y, directions, positions, start = audit_snapshot(read_json(ROOT / "model_manifest.json"), db)
        comparison = walk_forward(rows, x, y, directions, positions, start)
    assert rows[:len(initial)] == initial and len(rows) > len(initial)
    assert first["data_sha256"] == metadata["initial_canonical_sha256"]
    assert final["data_sha256"] == metadata["expanded_canonical_sha256"]
    extraction = None
    if args.source:
        assert sha256(args.source.read_bytes()) == metadata["source_sha256"]
        assert read_bars(args.source, source=True) == rows
        extraction = {"file": args.source.name, "sha256": metadata["source_sha256"], "nvda_rows": len(rows)}
    report = {
        "scope": "Offline historical data only. The comparison did not select or change the serving model.",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "source_extraction": extraction,
        "snapshots": [first, final],
        "walk_forward_before_final_holdout": comparison,
    }
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Verified two DVC snapshots, two MLflow runs and final Brier {final['held_out']['brier']:.6f}.")


if __name__ == "__main__":
    main()
