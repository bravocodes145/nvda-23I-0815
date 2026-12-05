import copy
import hashlib
import json
import math
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import numpy as np
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

from src.data import atomic_json, digest, features, merge_history, read_csv, validate
from src.model import Blocked, check_drift, load, probabilities, promote, scores, train


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def epoch(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Deadline or receipt timestamp requires a timezone")
    return parsed.timestamp()


def accepted_receipt(code, receipt):
    if code not in (200, 201) or not isinstance(receipt, dict) or receipt.get("status") != "ACCEPTED":
        return False
    if not isinstance(receipt.get("receipt_id"), str) or not receipt["receipt_id"].strip():
        return False
    try:
        epoch(receipt["accepted_at"])
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
    return True


class Agent:
    def __init__(self, config, transport=None, seed="evidence"):
        self.c = config
        self.root = Path(config.evidence)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="retrain")
        self.evidence_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="evidence")
        self.evidence_future = None
        self.future = None
        self.transport = transport or self.http
        self.registry = CollectorRegistry()
        self.predictions = Counter("nvda_predictions_total", "Accepted central decisions", ["status"], registry=self.registry)
        self.validation = Counter("nvda_data_validation_failures_total", "Rejected snapshots", registry=self.registry)
        self.drift = Gauge("nvda_drift_detected", "Current actionable drift or performance bias", registry=self.registry)
        self.retrains = Counter("nvda_model_retrains_total", "Completed automatic retrains", ["outcome"], registry=self.registry)
        self.latency = Histogram("nvda_prediction_latency_seconds", "Event processing excluding polling", registry=self.registry)
        self.failures = Counter("nvda_submission_failures_total", "Failed prediction submissions", registry=self.registry)
        self.quality = Gauge("nvda_data_quality_ok", "Latest snapshot passes validation", registry=self.registry)
        self.brier = Gauge("nvda_matured_brier_score", "Brier on up to 30 latest matured forecasts", registry=self.registry)
        self.coverage = Gauge("nvda_prediction_coverage", "Predicted fraction of accepted decisions", registry=self.registry)
        self.ready_metric = Gauge("nvda_model_ready", "Serving model passes artifact verification", registry=self.registry)
        self.evidence_pending = Gauge("nvda_evidence_pending", "Central evidence awaiting receipt", registry=self.registry)
        for status in ("PREDICTED", "ABSTAINED"):
            self.predictions.labels(status)
        for outcome in ("promoted", "rejected", "failed"):
            self.retrains.labels(outcome)
        self.state_path = self.root / ("state-" + hashlib.sha256(f"{config.roll}:{config.session}".encode()).hexdigest()[:12] + ".json")
        self.s = json.loads(self.state_path.read_text()) if self.state_path.exists() else {
            "decisions": {}, "outbox": {}, "history": [], "settled": {}, "state": "OFFLINE",
            "last_event_id": None, "last_action": None, "last_receipt_id": None,
            "latest": None, "drift_detected": False, "drift_latched": False, "bias_latched": False,
            "retrain": None, "validation_failures": 0, "submission_failures": 0,
            "retrain_counts": {"promoted": 0, "rejected": 0, "failed": 0}}
        self.s.setdefault("retrain_queue", [])
        request = self.s["retrain"]
        if request and request.pop("in_flight", False):
            request["last_attempt"] = None
        self.log_interrupted_predictions()
        seed = Path(seed)
        if not (self.root / "model_manifest.json").exists() and (seed / "model_manifest.json").exists():
            shutil.copytree(seed / "models", self.root / "models", dirs_exist_ok=True)
            if (seed / "previous_model_manifest.json").exists():
                shutil.copyfile(seed / "previous_model_manifest.json", self.root / "previous_model_manifest.json")
            shutil.copyfile(seed / "model_manifest.json", self.root / "model_manifest.json")
        self.model = None
        try:
            self.model = load(self.root)
        except (OSError, ValueError, KeyError):
            try:
                self.model = load(self.root, "previous_model_manifest.json")
            except (OSError, ValueError, KeyError):
                pass
        if not self.s["history"]:
            self.s["history"] = read_csv(config.dataset)
        self.validation.inc(self.s["validation_failures"])
        self.failures.inc(self.s["submission_failures"])
        for outcome, count in self.s["retrain_counts"].items():
            self.retrains.labels(outcome).inc(count)
        for decision in self.s["decisions"].values():
            if decision.get("receipt"):
                self.predictions.labels(decision["payload"]["status"]).inc()
        self.quality.set(self.s.get("quality_ok", True))
        if self.s["settled"]:
            rows = sorted(self.s["settled"].values(), key=lambda row: row["target_date"])[-30:]
            self.brier.set(np.mean([(row["probability_up"] - row["truth"]) ** 2 for row in rows]))
        self.refresh_metrics()
        self.save()

    def save(self):
        with self.lock:
            atomic_json(self.state_path, self.s)

    def append(self, filename, entry):
        with self.lock, (self.root / filename).open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")
            f.flush()
            import os
            os.fsync(f.fileno())

    def event(self, action, outcome, details=None, event_id=None):
        with self.lock:
            row = {"timestamp_utc": now(), "roll_no": self.c.roll, "session_id": self.c.session,
                   "event_id": event_id, "action": action, "outcome": outcome,
                   "model_version": self.model[1]["model_version"] if self.model else None,
                   "details": details or {}}
            self.s["last_action"] = action
            if self.c.mode == "replay":
                evidence_id = uuid.uuid4().hex
                payload = dict(row, schema_version="1.0", evidence_id=evidence_id)
                self.s["outbox"][evidence_id] = {"payload": payload, "receipt": None, "terminal": False, "retry_at": 0}
                self.save()
            self.append("agent_events.jsonl", row)
            return evidence_id if self.c.mode == "replay" else uuid.uuid4().hex

    def log_prediction_attempt(self, decision, code, receipt, error):
        self.append("predictions.jsonl", {"timestamp_utc": decision.get("attempt_started_at", now()),
                    "roll_no": self.c.roll, "session_id": self.c.session,
                    "event_id": decision["payload"]["event_id"], "attempt_no": decision["attempts"],
                    "payload": decision["payload"], "http_status": code, "receipt": receipt, "error": error})

    def log_interrupted_predictions(self):
        interrupted = [d for d in self.s["decisions"].values() if d.get("attempt_started_at")]
        if not interrupted:
            return
        path = self.root / "predictions.jsonl"
        logged = set()
        if path.exists():
            with path.open(encoding="utf-8") as lines:
                for line in lines:
                    try:
                        row = json.loads(line)
                        logged.add((row["session_id"], row["event_id"], row["attempt_no"]))
                    except (ValueError, KeyError):
                        continue  # An interrupted append may leave a partial line.
        for decision in interrupted:
            key = (self.c.session, decision["payload"]["event_id"], decision["attempts"])
            if key not in logged:
                self.log_prediction_attempt(decision, None, None, "Process interrupted before recording response")
            decision.pop("attempt_started_at")

    def http(self, method, path, payload=None, timeout=5):
        if self.c.mode != "replay":
            raise RuntimeError("Central HTTP forbidden in offline mode")
        body = json.dumps(payload, allow_nan=False).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"}
        if self.c.token:
            headers["Authorization"] = "Bearer " + self.c.token
        req = Request(self.c.url + path, data=body, method=method, headers=headers)
        try:
            with urlopen(req, timeout=timeout) as r:
                return r.status, json.load(r), dict(r.headers)
        except HTTPError as e:
            return e.code, {}, dict(e.headers)
        except (URLError, TimeoutError, OSError, HTTPException, ValueError):
            return None, None, {}

    def refresh_metrics(self):
        self.ready_metric.set(bool(self.model))
        self.drift.set(self.s.get("quality_ok", True) and self.s["drift_detected"])
        accepted = [v["payload"] for v in self.s["decisions"].values() if v.get("receipt")]
        self.coverage.set(sum(p["status"] == "PREDICTED" for p in accepted) / len(accepted) if accepted else 0)
        self.evidence_pending.set(sum(not v["receipt"] and not v["terminal"] for v in self.s["outbox"].values()))

    def status(self):
        return {"roll_no": self.c.roll, "last_event_id": self.s["last_event_id"],
                "state": self.s["state"], "last_action": self.s["last_action"],
                "model_version": self.model[1]["model_version"] if self.model else None,
                "drift_detected": self.s.get("quality_ok", True) and self.s["drift_detected"],
                "data_quality_ok": self.s.get("quality_ok", True), "last_receipt_id": self.s["last_receipt_id"]}

    def request_retrain(self, event_id, details):
        trigger = self.event("RETRAIN_REQUESTED", "QUEUED", details, event_id)
        request = {"trigger": trigger, "event_id": event_id, "last_attempt": None}
        if self.s["retrain"] is None:
            self.s["retrain"] = request
        else:
            self.s["retrain_queue"].append(request)
        self.save()

    def settle(self, bars, event_id):
        by_date = {r["date"]: r for r in bars}
        for key, decision in self.s["decisions"].items():
            p = decision["payload"]
            if not decision.get("receipt") or p["status"] != "PREDICTED":
                continue
            if p["as_of"] in by_date and p["target_date"] in by_date:
                y = int(by_date[p["target_date"]]["close"] > by_date[p["as_of"]]["close"])
                self.s["settled"][key] = {"truth": y, "probability_up": p["probability_up"],
                                          "baseline": decision["baseline"], "target_date": p["target_date"]}
        rows = sorted(self.s["settled"].values(), key=lambda r: r["target_date"])[-30:]
        if not rows:
            return
        brier = float(np.mean([(r["probability_up"] - r["truth"]) ** 2 for r in rows]))
        baseline = float(np.mean([(r["baseline"] - r["truth"]) ** 2 for r in rows]))
        bias = float(np.mean([r["probability_up"] - r["truth"] for r in rows]))
        self.brier.set(brier)
        actionable = len(rows) >= 30 and (brier > baseline + 0.05 or (abs(bias) > 0.20 and brier > 0.28))
        details = {"n": len(rows), "brier": brier, "baseline_brier": baseline, "signed_error": bias,
                   "minimum_labels": 30, "brier_degradation": 0.05, "bias_threshold": 0.20,
                   "bias_brier_floor": 0.28, "detected": actionable}
        self.event("QUALITY_CHECK", "PERFORMANCE_BIAS" if actionable else "MATURED_LABELS", details, event_id)
        if actionable and not self.s["bias_latched"]:
            self.request_retrain(event_id, details)
        self.s["bias_latched"] = actionable
        self.s["drift_detected"] = self.s["drift_latched"] or actionable
        measured = scores(np.array([r["truth"] for r in rows]), np.array([r["probability_up"] for r in rows]))
        accepted = [d["payload"] for d in self.s["decisions"].values() if d.get("receipt")]
        measured["coverage"] = sum(p["status"] == "PREDICTED" for p in accepted) / len(accepted)
        atomic_json(self.root / "matured_metrics.json", details | measured)

    def invalid_data(self, reason, event_id, snapshot=None):
        self.validation.inc()
        self.s["validation_failures"] += 1
        self.s["quality_ok"] = False
        self.s["drift_detected"] = False
        self.quality.set(0)
        details = {"reason": str(reason)}
        if snapshot:
            details["snapshot"] = str(snapshot.relative_to(self.root))
        self.event("VALIDATE", "INVALID_DATA", details, event_id)
        self.event("DRIFT_CHECK", "BLOCKED_INVALID_DATA", {"reason": "Snapshot failed data validation"}, event_id)

    def process(self, session, snapshot):
        event_id = session["event_id"]
        if any(snapshot.get(k) != session.get(k) for k in ("session_id", "event_id", "as_of")):
            self.event("ERROR", "SNAPSHOT_IDENTITY_MISMATCH", {}, event_id)
            return
        if session["session_id"] != self.c.session or session.get("symbol") != "NVDA":
            self.event("ERROR", "SESSION_IDENTITY_MISMATCH", {}, event_id)
            return
        self.s["last_event_id"] = event_id
        key = self.c.session + ":" + event_id
        if key in self.s["decisions"]:
            return
        started = time.monotonic()
        name = hashlib.sha256(key.encode()).hexdigest()[:20]
        # Archive the original response before validation or history corrections.
        raw_path = self.root / f"snapshots/{name}-{uuid.uuid4().hex[:8]}.json"
        raw_path.parent.mkdir(exist_ok=True)
        # Preserve even nonstandard NaN values for diagnosis, while rejecting them for inference.
        with raw_path.open("x", encoding="utf-8") as f:
            json.dump(snapshot, f, ensure_ascii=False)
        bars = snapshot.get("bars")
        sha = None
        try:
            sha = digest(bars)
        except (ValueError, TypeError, KeyError):
            pass
        reason = "OK"
        history = None
        try:
            validate(bars, session["as_of"])
            from datetime import date
            if date.fromisoformat(session["next_session"]).isoformat() != session["next_session"] or session["next_session"] <= session["as_of"]:
                raise ValueError("Target must follow as_of")
            # Never let development history after the visible cutoff enter replay.
            previous = [r for r in self.s["history"] if r["date"] <= session["as_of"]]
            history = merge_history(previous, bars)
            validate(history, session["as_of"])
            self.s["history"] = history
            atomic_json(self.root / "visible_bars.json", history)
            self.s["quality_ok"] = True
            self.quality.set(1)
            self.event("VALIDATE", "VALID", {"rows": len(bars), "snapshot": str(raw_path.relative_to(self.root)), "data_sha256": sha}, event_id)
            self.settle(history, event_id)
            reference = []
            if self.model:
                reference_path = self.root / f"models/{self.model[1]['model_version']}-data.json"
                try:
                    reference = validate(json.loads(reference_path.read_text(encoding="utf-8")))
                except (OSError, ValueError, TypeError):
                    reference = []
                    self.event("ERROR", "DRIFT_REFERENCE_UNAVAILABLE", {}, event_id)
            detected, drift_details = check_drift(reference, history) if reference else (False, {"result": "NO_MODEL_REFERENCE"})
            self.event("DRIFT_CHECK", "DETECTED" if detected else "CLEAR", drift_details, event_id)
            affected = set(drift_details.get("affected_features", []))
            previous = self.s.get("drift_features")
            newly_affected = affected - set(previous or [])
            if detected and (not self.s["drift_latched"] if previous is None else newly_affected):
                self.request_retrain(event_id, drift_details | {"new_features": sorted(newly_affected)})
            self.s["drift_features"] = sorted(affected)
            self.s["drift_latched"] = detected
            self.s["drift_detected"] = detected or self.s["bias_latched"]
        except (ValueError, TypeError, KeyError, OSError) as e:
            reason = "INVALID_DATA"
            self.invalid_data(e, event_id, raw_path)
        model = self.model
        p = None
        if reason == "OK":
            if not model or model[1]["trained_through"] > session["as_of"]:
                reason = "MODEL_UNAVAILABLE"
            else:
                x = features(history).tail(1)
                if x.isna().any().any():
                    reason = "INSUFFICIENT_DATA"
                else:
                    try:
                        p = float(probabilities(model[0], x)[0])
                        if not math.isfinite(p) or not 0 <= p <= 1:
                            raise ValueError("Invalid model probability")
                    except (ValueError, TypeError, IndexError, FloatingPointError) as error:
                        self.event("ERROR", "INFERENCE_FAILED", {"error_type": type(error).__name__}, event_id)
                        reason, p = "MODEL_UNAVAILABLE", None
        payload = {"schema_version": "1.0", "roll_no": self.c.roll, "session_id": self.c.session,
                   "event_id": event_id, "symbol": "NVDA", "as_of": session["as_of"],
                   "target_date": session["next_session"], "status": "PREDICTED" if reason == "OK" else "ABSTAINED",
                   "direction": ("UP" if p > 0.5 else "DOWN") if p is not None else None,
                   "probability_up": p, "model_version": model[1]["model_version"] if model else None,
                   "model_sha256": model[1]["model_sha256"] if model else None,
                   "trained_through": model[1]["trained_through"] if model else None,
                   "data_sha256": sha, "drift_detected": bool(self.s["drift_detected"]), "reason_code": reason}
        if reason == "MODEL_UNAVAILABLE":
            for field in ("model_version", "model_sha256", "trained_through"):
                payload[field] = None
        labels = [int(b["close"] > a["close"]) for a, b in zip(history or [], (history or [])[1:])]
        baseline = float(np.clip(np.mean(labels[-60:]), 0.05, 0.95)) if labels else 0.5
        self.s["decisions"][key] = {"payload": payload, "receipt": None, "attempts": 0,
                                     "terminal": False, "retry_at": 0, "deadline": session["deadline_utc"],
                                     "baseline": baseline}
        self.event("PREDICT" if p is not None else "ABSTAIN", reason, {"probability_up": p, "data_sha256": sha}, event_id)
        self.save()
        self.submit(key)
        self.latency.observe(time.monotonic() - started)
        self.refresh_metrics()

    @staticmethod
    def retry_time(headers):
        value = next((v for k, v in headers.items() if k.lower() == "retry-after"), "1")
        try:
            seconds = float(value)
            return time.time() + (max(1, seconds) if math.isfinite(seconds) else 1)
        except ValueError:
            from email.utils import parsedate_to_datetime
            try:
                return max(time.time() + 1, parsedate_to_datetime(value).timestamp())
            except (TypeError, ValueError):
                return time.time() + 1

    def submit(self, key, recover=False):
        d = self.s["decisions"][key]
        if d["receipt"] or d["terminal"] or time.time() < d["retry_at"]:
            return
        remaining = epoch(d["deadline"]) - time.time()
        recovering = recover and d.get("uncertain", False)
        if remaining <= 0 and not recovering:
            d["terminal"] = True
            self.event("ERROR", "PREDICTION_DEADLINE_EXPIRED", {}, d["payload"]["event_id"])
            self.save()
            return
        d["attempts"] += 1
        d["attempt_started_at"] = now()
        # A crash during POST is indistinguishable from a lost accepted response.
        d["uncertain"] = True
        self.s["latest"] = d["payload"]
        self.save()
        code, receipt, headers = self.transport("POST", "/v1/predictions", d["payload"], timeout=2 if recovering else min(5, remaining))
        accepted = accepted_receipt(code, receipt)
        self.log_prediction_attempt(d, code, receipt, None if accepted else "No accepted central receipt")
        d.pop("attempt_started_at")
        if accepted:
            d["uncertain"] = False
            d["receipt"] = receipt
            self.s["last_receipt_id"] = receipt["receipt_id"]
            self.predictions.labels(d["payload"]["status"]).inc()
            self.event("SUBMIT", "ACCEPTED", {"receipt_id": receipt["receipt_id"]}, d["payload"]["event_id"])
        else:
            self.failures.inc()
            self.s["submission_failures"] += 1
            d["terminal"] = code is not None and 400 <= code < 500 and code not in (408, 429)
            d["retry_at"] = self.retry_time(headers)
            d["uncertain"] = code is None or code in (200, 201) or (code is not None and code >= 500)
            if code in (401, 403):
                self.s["state"] = "AUTH_ERROR"
            self.event("ERROR", "SUBMISSION_FAILED", {"http_status": code, "terminal": d["terminal"]}, d["payload"]["event_id"])
        self.save()

    def deliver_evidence(self, pending, cutoff):
        results = []
        for key, payload in pending:
            remaining = cutoff - time.time()
            if self.stop.is_set() or remaining <= 0:
                break
            result = self.transport("POST", "/v1/agent-events", payload, timeout=min(2, remaining))
            results.append((key, *result))
            if result[0] in (401, 403, 429):
                break
        return results

    def evidence_tick(self):
        if self.evidence_future:
            if not self.evidence_future.done():
                return
            finished, self.evidence_future = self.evidence_future, None
            self.record_evidence(finished.result())
        cutoff = self.s.get("evidence_deadline") or float("inf")
        cutoff = epoch(cutoff) if isinstance(cutoff, str) else cutoff
        if self.c.mode != "replay" or self.stop.is_set() or time.time() >= cutoff:
            return
        pending = [(key, d["payload"]) for key, d in self.s["outbox"].items()
                   if not d["receipt"] and not d["terminal"] and time.time() >= d["retry_at"]][:8]
        if pending and time.time() >= self.s.get("evidence_retry_at", 0):
            self.evidence_future = self.evidence_pool.submit(self.deliver_evidence, pending, cutoff)

    def record_evidence(self, results):
        for key, code, receipt, headers in results:
            d = self.s["outbox"][key]
            ok = accepted_receipt(code, receipt)
            self.append("agent_receipts.jsonl", {"payload": d["payload"], "http_status": code,
                        "receipt": receipt, "timestamp_utc": now(), "error": None if ok else "No accepted evidence receipt"})
            if ok:
                d["receipt"] = receipt
            else:
                d["terminal"] = code is not None and 400 <= code < 500 and code not in (408, 429)
                d["retry_at"] = self.retry_time(headers)
                if code == 429:
                    self.s["evidence_retry_at"] = d["retry_at"]
                if code in (401, 403):
                    self.s["state"] = "AUTH_ERROR"
        if results:
            self.save()
        self.refresh_metrics()

    def training_tick(self):
        if not self.s.get("quality_ok", True):
            self.refresh_metrics()
            return
        if self.future and self.future.done():
            request = self.s["retrain"]
            event_id = request["event_id"]
            request["in_flight"] = False
            try:
                candidate = self.future.result()
                self.event("TRAIN", "COMPLETE", candidate[1], event_id)
                self.event("QUALITY_CHECK", "PASS" if candidate[1]["gate"]["passed"] else "FAIL", candidate[1], event_id)
                old = self.model[1] if self.model else None
                if promote(self.root, candidate):
                    self.model = load(self.root)
                    outcome = "promoted"
                    self.event("PROMOTE", "SERVING", {"old": old, "new": self.model[1],
                               "verified_serving_hash": self.model[1]["model_sha256"],
                               "verified_probability": float(probabilities(self.model[0], features(self.s['history']).tail(1))[0])}, event_id)
                else:
                    outcome = "rejected"
                    self.event("REJECT", "INCUMBENT_RETAINED", candidate[1], event_id)
                self.retrains.labels(outcome).inc()
                self.s["retrain_counts"][outcome] += 1
                queue = self.s["retrain_queue"]
                self.s["retrain"] = queue.pop(0) if queue else None
            except Blocked as e:
                self.event("TRAIN", "BLOCKED_INSUFFICIENT_LABELS", {"reason": str(e), "trigger_evidence_id": request["trigger"]}, event_id)
            except Exception as e:
                self.retrains.labels("failed").inc()
                self.s["retrain_counts"]["failed"] += 1
                request["failures"] = request.get("failures", 0) + 1
                wait = min(300, 15 * 2 ** min(5, request["failures"] - 1))
                request.update(last_attempt=None, retry_at=time.time() + wait)
                self.event("ERROR", "TRAIN_FAILED_INCUMBENT_RETAINED", {"error_type": type(e).__name__,
                           "trigger_evidence_id": request["trigger"], "retry_in_seconds": wait}, event_id)
            self.future = None
            self.save()
        request = self.s["retrain"]
        if request and not self.future and not self.stop.is_set() and time.time() >= request.get("retry_at", 0):
            if self.model and self.model[1].get("trigger_evidence_id") == request["trigger"]:
                # The atomic serving pointer may already have advanced before a process crash.
                self.retrains.labels("promoted").inc()
                self.s["retrain_counts"]["promoted"] += 1
                queue = self.s["retrain_queue"]
                self.s["retrain"] = queue.pop(0) if queue else None
                self.event("PROMOTE", "RECOVERED_SERVING", {"new": self.model[1],
                           "verified_serving_hash": self.model[1]["model_sha256"]}, request["event_id"])
                self.refresh_metrics()
                return
            version = digest(self.s["history"])
            if version != request["last_attempt"]:
                request.update(last_attempt=version, in_flight=True)
                self.save()
                self.event("TRAIN", "STARTED", {"trigger_evidence_id": request["trigger"], "data_sha256": version,
                           "label_cutoff": self.s["history"][-1]["date"]}, request["event_id"])
                self.future = self.pool.submit(train, copy.deepcopy(self.s["history"]), self.root, self.model, request["trigger"])
        self.refresh_metrics()

    def recover_receipt(self, skip=None):
        for key, decision in self.s["decisions"].items():
            if (key != skip and decision.get("uncertain") and not decision["terminal"]
                    and not decision["receipt"] and time.time() >= decision["retry_at"]):
                self.submit(key, recover=True)
                break

    def tick(self):
        try:
            candidate = load(self.root)
            if not self.model or candidate[1]["model_version"] != self.model[1]["model_version"]:
                self.model = candidate
                self.event("PROMOTE", "VERIFIED_MANIFEST_RELOAD", {"serving": candidate[1]})
        except (OSError, ValueError, KeyError):
            pass
        if self.c.mode != "replay":
            return self.c.poll
        code, session, headers = self.transport("GET", "/v1/session", timeout=5)
        if code != 200 or not isinstance(session, dict):
            self.s["state"] = "AUTH_ERROR" if code in (401, 403) else "API_UNAVAILABLE"
            self.event("ERROR", self.s["state"], {"http_status": code})
            return max(self.c.poll, self.retry_time(headers) - time.time())
        if session.get("session_id") != self.c.session or session.get("symbol") != "NVDA":
            self.s["state"] = "CONFIG_ERROR"
            self.event("ERROR", "SESSION_IDENTITY_MISMATCH")
            return self.c.poll
        phase = session.get("phase")
        if phase not in {"WAITING", "OPEN", "CLOSED", "FINISHED"} or session.get("mode") != "REPLAY":
            self.event("ERROR", "INVALID_SESSION_CONTRACT")
            return self.c.poll
        seconds = session.get("poll_seconds")
        poll = float(seconds) if isinstance(seconds, (int, float)) and math.isfinite(seconds) and seconds > 0 else self.c.poll
        self.s["state"] = phase
        if session.get("evidence_deadline_utc"):
            epoch(session["evidence_deadline_utc"])
            self.s["evidence_deadline"] = session["evidence_deadline_utc"]
        if phase == "FINISHED" and not self.s.get("evidence_deadline"):
            self.s["evidence_deadline"] = time.time() + 600
        key = None
        if phase == "OPEN":
            event_id = session.get("event_id")
            if not isinstance(event_id, str) or not event_id or not all(session.get(k) for k in ("as_of", "next_session", "deadline_utc")):
                self.event("ERROR", "INVALID_SESSION_CONTRACT")
                return self.c.poll
            key = self.c.session + ":" + event_id
            if key not in self.s["decisions"] and epoch(session["deadline_utc"]) > time.time():
                code, snapshot, headers = self.transport("GET", f"/v1/bars?limit={self.c.limit}", timeout=5)
                self.event("FETCH", "OK" if code == 200 else "FAILED", {"http_status": code}, event_id)
                if code == 200 and isinstance(snapshot, dict):
                    self.process(session, snapshot)
                else:
                    if code in (401, 403):
                        self.s["state"] = "AUTH_ERROR"
                    self.save()
                    return max(poll, self.retry_time(headers) - time.time())
            elif key in self.s["decisions"]:
                self.submit(key, recover=True)
        elif phase == "CLOSED":
            key = self.c.session + ":" + str(session.get("event_id"))
            if key in self.s["decisions"]:
                self.submit(key, recover=True)
        elif phase == "FINISHED":
            if not self.s.get("final_settled"):
                code, snapshot, headers = self.transport("GET", f"/v1/bars?limit={self.c.limit}", timeout=5)
                if code != 200:
                    if code in (401, 403):
                        self.s["state"] = "AUTH_ERROR"
                    self.save()
                    return max(poll, self.retry_time(headers) - time.time())
                if code == 200 and isinstance(snapshot, dict) and snapshot.get("session_id") == self.c.session and snapshot.get("as_of") == session.get("as_of"):
                    try:
                        validate(snapshot["bars"], session["as_of"])
                        atomic_json(self.root / "snapshots/final.json", snapshot)
                        history = merge_history([r for r in self.s["history"] if r["date"] <= session["as_of"]], snapshot["bars"])
                        self.s["history"] = history
                        atomic_json(self.root / "visible_bars.json", history)
                        self.s["quality_ok"] = True
                        self.quality.set(1)
                        self.settle(history, None)
                        self.s["final_settled"] = True
                    except (ValueError, KeyError, TypeError) as exc:
                        self.invalid_data(exc, None)
        if self.s["state"] != "AUTH_ERROR":
            self.recover_receipt(skip=key)
        self.training_tick()
        self.save()
        return poll

    def run(self):
        while not self.stop.is_set():
            try:
                phase = self.s["state"]
                if phase == "COMPLETE":
                    return
                deadline = self.s.get("evidence_deadline")
                cutoff = epoch(deadline) if isinstance(deadline, str) else deadline
                if phase == "FINISHED" and cutoff and time.time() >= cutoff:
                    self.evidence_tick()  # Record completed delivery results; the cutoff prevents new sends.
                    self.s["state"] = "COMPLETE"
                    self.save()
                    return
                if phase == "FINISHED" and self.s.get("final_settled"):
                    self.recover_receipt()
                    self.training_tick()
                    wait = self.c.poll
                else:
                    wait = self.tick()
                if self.s["state"] in {"AUTH_ERROR", "CONFIG_ERROR"}:
                    self.save()
                    return
                self.evidence_tick()
            except Exception as e:
                self.event("ERROR", "RECOVERABLE_LOOP_ERROR", {"error_type": type(e).__name__})
                wait = self.c.poll
            self.stop.wait(wait)

    def close(self):
        self.stop.set()
        self.pool.shutdown(wait=True)
        self.evidence_pool.shutdown(wait=True)
        self.evidence_tick()
        self.training_tick()
        self.save()
