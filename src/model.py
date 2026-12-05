import hashlib
import json
import os
import threading
import uuid
from pathlib import Path

import joblib
import mlflow
import numpy as np
from scipy.stats import ks_2samp
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, balanced_accuracy_score, brier_score_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from src.data import FEATURES, atomic_json, digest, features, labeled, validate

# Frozen policy: change source before freeze, never tune these during replay.
MIN_TRAIN = 100
MIN_EVAL = 30
DRIFT_WINDOW = 30
DRIFT_REFERENCE = 252
DRIFT_KS = 0.35
DRIFT_P = 0.01
VOLUME_SKEW_DELTA = 1.0
VOLUME_SKEW_QUANTILE = 0.975
QUALITY_TOLERANCE = 0.02
TRAIN_LOCK = threading.Lock()


class Blocked(ValueError):
    pass


def probabilities(artifact, x):
    p = artifact["estimator"].predict_proba(x)[:, 1]
    # Strong shrinkage limits confidence from a small, noisy daily-return sample.
    return np.clip(0.25 * p + 0.75 * artifact["prior"], 0.05, 0.95)


def scores(y, p):
    return {"accuracy": float(accuracy_score(y, p > 0.5)),
            "balanced_accuracy": float(balanced_accuracy_score(y, p > 0.5)) if len(set(y)) == 2 else None,
            "brier": float(brier_score_loss(y, p)), "coverage": 1.0, "n": len(y)}


def gate(candidate, baseline, incumbent=None):
    return (np.isfinite(candidate["brier"]) and candidate["brier"] <= 0.30
            and candidate["brier"] <= baseline["brier"] + QUALITY_TOLERANCE
            and (incumbent is None or candidate["brier"] <= incumbent["brier"] + QUALITY_TOLERANCE))


def load(root, manifest_name="model_manifest.json"):
    root = Path(root)
    manifest = json.loads((root / manifest_name).read_text(encoding="utf-8"))
    path = root / manifest["model_path"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["model_sha256"]:
        raise ValueError("Model artifact hash mismatch")
    return joblib.load(path), manifest


def train(bars, root, incumbent=None, trigger=None):
    validate(bars)
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    x, y, indexes = labeled(bars)
    split = max(MIN_TRAIN, len(x) - max(MIN_EVAL, min(126, len(x) // 5)))
    if incumbent:
        # Compare both models only on labels whose feature date is after incumbent fitting.
        eligible = [j for j, i in enumerate(indexes) if bars[i]["date"] > incumbent[1]["trained_through"]]
        if len(eligible) < MIN_EVAL:
            raise Blocked(f"Need {MIN_EVAL} newly matured labels after incumbent cutoff; have {len(eligible)}")
        split = max(split, eligible[0])
    if len(x) - split < MIN_EVAL or len(set(y.iloc[:split])) != 2:
        raise Blocked("Insufficient labeled train/evaluation rows or training classes")
    fit_last = indexes[split - 1] + 1
    if bars[fit_last]["date"] > bars[indexes[split]]["date"]:
        raise AssertionError("Evaluation label leakage")
    estimator = make_pipeline(StandardScaler(), LogisticRegression(C=0.05, max_iter=1000, random_state=42))
    estimator.fit(x.iloc[:split], y.iloc[:split])
    artifact = {"estimator": estimator, "prior": float(y.iloc[:split].mean())}
    candidate = scores(y.iloc[split:], probabilities(artifact, x.iloc[split:]))
    baseline_p = []
    for j in range(split, len(y)):
        baseline_p.append(float(np.clip(y.iloc[max(0, j - 60):j].mean(), 0.05, 0.95)))
    baseline = scores(y.iloc[split:], np.array(baseline_p))
    old_scores = scores(y.iloc[split:], probabilities(incumbent[0], x.iloc[split:])) if incumbent else None
    passed = gate(candidate, baseline, old_scores)
    version = "nvda-" + uuid.uuid4().hex[:12]
    result = {"model_version": version, "trained_through": bars[-1]["date"],
              "data_sha256": digest(bars), "data_version": digest(bars), "rows": len(bars),
              "validation": candidate, "baseline": baseline, "incumbent": old_scores,
              "evaluation_start": bars[indexes[split]]["date"],
              "evaluation_fit_label_cutoff": bars[fit_last]["date"],
              "gate": {"passed": passed, "max_brier": 0.30, "brier_tolerance": QUALITY_TOLERANCE,
                       "minimum_evaluation": MIN_EVAL}, "trigger_evidence_id": trigger,
              "features": FEATURES, "model_path": f"models/{version}.joblib"}
    models = root / "models"
    models.mkdir(exist_ok=True)
    with TRAIN_LOCK:
        mlflow.set_tracking_uri(os.getenv("MLFLOW_TRACKING_URI", "sqlite:///" + (root / "mlflow.db").as_posix()))
        experiment = mlflow.set_experiment("NVDA-direction")
        # Explicit artifact location keeps standalone experiment exports recoverable.
        with mlflow.start_run(experiment_id=experiment.experiment_id, run_name=version) as run:
            result["mlflow_run_id"] = run.info.run_id
            mlflow.log_params({"family": "StandardScaler+LogisticRegression", "C": 0.05,
                               "probability_model_weight": 0.25, "data_sha256": digest(bars),
                               "train_rows": split, "eval_rows": len(x) - split,
                               "evaluation_fit_label_cutoff": result["evaluation_fit_label_cutoff"],
                               "trained_through": bars[-1]["date"]})
            mlflow.log_metrics({"validation_" + k: v for k, v in candidate.items() if v is not None})
            mlflow.log_metric("baseline_brier", baseline["brier"])
            mlflow.set_tag("promotion", "promoted" if passed else "rejected")
            # Evaluate once, then refit the fixed family on all currently matured labels.
            if passed:
                estimator.fit(x, y)
                artifact["prior"] = float(y.mean())
            joblib.dump(artifact, root / result["model_path"])
            result["model_sha256"] = hashlib.sha256((root / result["model_path"]).read_bytes()).hexdigest()
            atomic_json(root / f"models/{version}.json", result)
            mlflow.log_artifact(str(root / result["model_path"]))
            mlflow.log_artifact(str(root / f"models/{version}.json"))
            atomic_json(root / f"models/{version}-data.json", bars)
            mlflow.log_artifact(str(root / f"models/{version}-data.json"))
    return artifact, result


def promote(root, candidate):
    root = Path(root)
    if not candidate[1]["gate"]["passed"]:
        return False
    path = root / candidate[1]["model_path"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != candidate[1]["model_sha256"]:
        raise ValueError("Candidate hash mismatch; incumbent retained")
    joblib.load(path)
    manifest = root / "model_manifest.json"
    if manifest.exists():
        atomic_json(root / "previous_model_manifest.json", json.loads(manifest.read_text()))
    atomic_json(manifest, candidate[1])
    return True


def volume_skew(windows):
    # Rescale before taking moments so even unusually large valid volumes stay finite.
    scaled = windows / np.maximum(1, windows.max(axis=-1, keepdims=True))
    centered = scaled - scaled.mean(axis=-1, keepdims=True)
    variance = np.mean(centered ** 2, axis=-1)
    third = np.mean(centered ** 3, axis=-1)
    n = windows.shape[-1]
    adjusted = np.sqrt(n * (n - 1)) / (n - 2)
    return adjusted * np.divide(third, variance ** 1.5, out=np.zeros_like(variance), where=variance > 1e-24)


def check_drift(reference, current):
    ref, cur = features(reference).dropna(), features(current).dropna()
    if len(ref) < DRIFT_WINDOW or len(cur) < DRIFT_WINDOW:
        return False, {"result": "INSUFFICIENT_DATA", "window": DRIFT_WINDOW}
    measurements = {}
    reference_volume = np.array([bar["volume"] for bar in reference[-DRIFT_REFERENCE:]], dtype=float)
    recent_volume = np.array([bar["volume"] for bar in current[-DRIFT_WINDOW:]], dtype=float)
    pairs = [(name, ref[name].tail(DRIFT_REFERENCE), cur[name].tail(DRIFT_WINDOW))
             for name in ("return1", "volatility20", "volume_change", "volume_ratio")]
    pairs.append(("volume", reference_volume, recent_volume))
    for name, reference_values, recent_values in pairs:
        stat = ks_2samp(reference_values, recent_values)
        measurements[name] = {"statistic": float(stat.statistic), "p_value": float(stat.pvalue),
                              "detected": bool(stat.statistic >= DRIFT_KS and stat.pvalue < DRIFT_P)}
    if len(reference_volume) >= 2 * DRIFT_WINDOW:
        historical = volume_skew(np.lib.stride_tricks.sliding_window_view(reference_volume, DRIFT_WINDOW))
        center = float(np.median(historical))
        threshold = max(VOLUME_SKEW_DELTA, float(np.quantile(np.abs(historical - center), VOLUME_SKEW_QUANTILE)))
        current_skew = float(volume_skew(recent_volume))
        change = abs(current_skew - center)
        measurements["volume_skewness"] = {"current": current_skew, "reference_median": center,
                                           "absolute_change": change, "threshold": threshold,
                                           "reference_windows": len(historical), "detected": change > threshold}
    affected = [name for name, measurement in measurements.items() if measurement["detected"]]
    detected = bool(affected)
    return detected, {"measurements": measurements, "ks_threshold": DRIFT_KS, "p_threshold": DRIFT_P,
                      "window": DRIFT_WINDOW, "reference_window": len(reference_volume),
                      "affected_features": affected, "detected": detected}
