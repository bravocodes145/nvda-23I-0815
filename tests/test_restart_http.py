"""Exercise ambiguous commits against real HTTP and abruptly killed API processes."""
import csv
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import pytest


ROLL = "00I-0001"
SESSION = "test-restart"
EVENT = "test-closed-after-restart"


def utc():
    return datetime.now(timezone.utc)


class Instructor:
    """A one-event protocol fixture which commits before releasing an HTTP reply."""

    def __init__(self):
        with Path("data/nvda.csv").open(newline="") as file:
            self.bars = [
                {"date": row["date"], **{key: float(row[key]) for key in ("open", "high", "low", "close")},
                 "volume": int(row["volume"])}
                for row in csv.DictReader(file)
            ][-750:]
        self.last_bar = self.bars[-1]
        self.target = (datetime.fromisoformat(self.last_bar["date"]) + timedelta(days=5)).date().isoformat()
        self.deadline = None
        self.evidence_deadline = utc() + timedelta(minutes=10)
        self.phase = "OPEN"
        self.predictions = {}
        self.evidence = {}
        self.retries = {"predictions": 0, "agent-events": 0}
        self.conflicts = 0
        self.errors = []
        self.lock = threading.Lock()
        self.prediction_committed = threading.Event()
        self.evidence_committed = threading.Event()
        self.release = threading.Event()
        self.manifest = json.loads(Path("evidence/model_manifest.json").read_text(encoding="utf-8"))
        encoded_bars = json.dumps(self.bars, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        self.data_hash = hashlib.sha256(encoded_bars).hexdigest()

    def handler(self):
        instructor = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def reply(self, code, value):
                encoded = json.dumps(value, allow_nan=False).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer fixture-token":
                    return self.reply(401, {"error_code": "AUTH"})
                if self.path == "/v1/session":
                    with instructor.lock:
                        if instructor.deadline is None:
                            instructor.deadline = utc() + timedelta(seconds=5)
                    return self.reply(200, {
                        "roll_no": ROLL, "session_id": SESSION, "event_id": EVENT, "symbol": "NVDA",
                        "mode": "REPLAY", "phase": instructor.phase, "as_of": instructor.last_bar["date"],
                        "next_session": instructor.target, "poll_seconds": 0.1,
                        "deadline_utc": instructor.deadline.isoformat(),
                        "evidence_deadline_utc": instructor.evidence_deadline.isoformat(),
                    })
                if self.path == "/v1/bars?limit=750":
                    return self.reply(200, {
                        "session_id": SESSION, "event_id": EVENT, "as_of": instructor.last_bar["date"],
                        "bars": instructor.bars,
                    })
                return self.reply(404, {"error_code": "UNEXPECTED_PATH"})

            def do_POST(self):
                if self.headers.get("Authorization") != "Bearer fixture-token":
                    return self.reply(401, {"error_code": "AUTH"})
                payload_bytes = self.rfile.read(int(self.headers["Content-Length"]))
                endpoint = self.path.removeprefix("/v1/")
                try:
                    body = json.loads(payload_bytes)
                    key = instructor.validate(endpoint, body)
                except (AssertionError, KeyError, TypeError, ValueError) as error:
                    instructor.errors.append(str(error) or type(error).__name__)
                    return self.reply(422, {"error_code": "SCHEMA"})
                prediction = endpoint == "predictions"
                rows = instructor.predictions if prediction else instructor.evidence
                with instructor.lock:
                    duplicate = key in rows
                    if duplicate and rows[key]["payload"] != payload_bytes:
                        instructor.conflicts += 1
                        return self.reply(409, {"error_code": "CONFLICT"})
                    if duplicate:
                        instructor.retries[endpoint] += 1
                    else:
                        if prediction and (instructor.phase != "OPEN" or utc() >= instructor.deadline):
                            return self.reply(409, {"error_code": "CLOSED"})
                        accepted_at = utc()
                        rows[key] = {"payload": payload_bytes, "receipt": {
                            "receipt_id": f"LOCAL_TEST_ONLY:{endpoint}:{key}",
                            "accepted_at": accepted_at.isoformat(), "status": "ACCEPTED",
                        }}
                    # Hold the first successful response until pytest has killed that client.
                    hold = not duplicate and len(rows) == 1
                    committed = instructor.prediction_committed if prediction else instructor.evidence_committed
                    if hold:
                        committed.set()
                if hold:
                    instructor.release.wait(timeout=90)
                    return
                return self.reply(200 if duplicate else 201, rows[key]["receipt"])

        return Handler

    def validate(self, endpoint, body):
        assert body["schema_version"] == "1.0"
        assert (body["roll_no"], body["session_id"]) == (ROLL, SESSION)
        if endpoint == "predictions":
            assert set(body) == {
                "schema_version", "roll_no", "session_id", "event_id", "symbol", "as_of", "target_date",
                "status", "direction", "probability_up", "model_version", "trained_through", "model_sha256",
                "data_sha256", "drift_detected", "reason_code",
            }
            assert (body["event_id"], body["symbol"]) == (EVENT, "NVDA")
            assert (body["as_of"], body["target_date"]) == (self.last_bar["date"], self.target)
            assert body["data_sha256"] == self.data_hash
            assert body["model_version"] == self.manifest["model_version"]
            assert body["trained_through"] == self.manifest["trained_through"] <= body["as_of"]
            model_hash = hashlib.sha256((Path("evidence") / self.manifest["model_path"]).read_bytes()).hexdigest()
            assert body["model_sha256"] == model_hash
            assert body["status"] == "PREDICTED" and body["reason_code"] == "OK"
            assert type(body["drift_detected"]) is bool
            probability = body["probability_up"]
            assert 0 <= probability <= 1
            assert body["direction"] == ("UP" if probability > 0.5 else "DOWN")
            return EVENT
        assert endpoint == "agent-events"
        assert set(body) == {
            "schema_version", "roll_no", "session_id", "event_id", "evidence_id",
            "timestamp_utc", "action", "outcome", "model_version", "details",
        }
        assert body["event_id"] in (EVENT, None)
        assert 1 <= len(body["evidence_id"]) <= 128 and isinstance(body["details"], dict)
        assert datetime.fromisoformat(body["timestamp_utc"]).utcoffset() == timedelta(0)
        assert body["action"] in {
            "FETCH", "VALIDATE", "DRIFT_CHECK", "RETRAIN_REQUESTED", "TRAIN", "QUALITY_CHECK",
            "PROMOTE", "REJECT", "PREDICT", "SUBMIT", "ABSTAIN", "ERROR",
        }
        return body["evidence_id"]


@pytest.fixture
def instructor():
    fixture = Instructor()
    server = ThreadingHTTPServer(("127.0.0.1", 0), fixture.handler())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield fixture, f"http://127.0.0.1:{server.server_port}"
    finally:
        fixture.release.set()
        server.shutdown()
        server.server_close()
        thread.join()


def wait_for(predicate, description, process, log, seconds=90):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and process.poll() is None:
        try:
            result = predicate()
        except (URLError, OSError):
            result = None
        if result:
            return result
        time.sleep(0.05)
    pytest.fail(f"{description}. API output: {log.read_text(encoding='utf-8', errors='replace')[-4000:]}")


def clean_exit(process):
    if process.poll() is None:
        process.kill()
    process.wait(timeout=15)


def test_accepted_prediction_and_evidence_recovered_after_real_process_kill(tmp_path, instructor):
    central, central_url = instructor
    env = os.environ | {
        "ROLL_NO": ROLL, "DATA_MODE": "replay", "DATASET_PATH": "data/nvda.csv",
        "MARKET_API_URL": central_url, "MARKET_API_TOKEN": "fixture-token", "SESSION_ID": SESSION,
        "EVIDENCE_PATH": str(tmp_path), "POLL_SECONDS": "0.1", "BARS_LIMIT": "750",
        "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MLFLOW_DISABLE_AGENT_HINT": "1",
    }

    def start(run):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        log = tmp_path / f"api-{run}.log"
        with log.open("wb") as stdout:
            process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "src.api:app", "--host", "127.0.0.1",
                 "--port", str(port), "--log-level", "warning"],
                env=env, stdout=stdout, stderr=subprocess.STDOUT,
            )
        return process, log, f"http://127.0.0.1:{port}"

    def state():
        path, = tmp_path.glob("state-*.json")
        return json.loads(path.read_text(encoding="utf-8"))

    process, log, _ = start("prediction")
    try:
        wait_for(central.prediction_committed.is_set, "Prediction never reached the fixture", process, log)
    finally:
        clean_exit(process)
    received = central.predictions[EVENT]
    decision = state()["decisions"][f"{SESSION}:{EVENT}"]
    assert decision["receipt"] is None and decision["attempts"] == 1
    assert decision["payload"] == json.loads(received["payload"])
    assert datetime.fromisoformat(received["receipt"]["accepted_at"]) < central.deadline
    central.phase = "CLOSED"
    time.sleep(max(0, (central.deadline - utc()).total_seconds()))

    process, log, _ = start("evidence")
    try:
        wait_for(central.evidence_committed.is_set, "Evidence never reached the fixture", process, log)
    finally:
        clean_exit(process)
    durable = state()
    assert durable["decisions"][f"{SESSION}:{EVENT}"]["receipt"] == received["receipt"], (
        "Restart after acceptance and an unanswered POST must recover the original receipt in CLOSED"
    )
    evidence_key, = central.evidence
    evidence = central.evidence[evidence_key]
    assert durable["outbox"][evidence_key]["payload"] == json.loads(evidence["payload"])
    assert durable["outbox"][evidence_key]["receipt"] is None

    process, log, local = start("recover-evidence")
    try:
        def metrics():
            with urlopen(local + "/metrics", timeout=1) as reply:
                return reply.read().decode()

        wait_for(lambda: central.retries["agent-events"] == 1, "No duplicate evidence retry", process, log)
        for record in central.evidence.values():
            assert record["receipt"]["status"] == "ACCEPTED"
        exposition = wait_for(
            lambda: (sample if re.search(r"^nvda_evidence_pending 0\.0$", sample := metrics(), re.M) else None),
            "Outbox did not drain after restart", process, log,
        )
        assert re.search(r'^nvda_predictions_total\{status="PREDICTED"\} 1\.0$', exposition, re.M)
        assert central.retries == {"predictions": 1, "agent-events": 1}
        assert len(central.predictions) == 1 and central.conflicts == 0 and not central.errors
        assert "DRIFT_CHECK" in {json.loads(row["payload"])["action"] for row in central.evidence.values()}
    finally:
        clean_exit(process)
    assert state()["outbox"][evidence_key]["receipt"] == evidence["receipt"]
    prediction_log = (tmp_path / "predictions.jsonl").read_text(encoding="utf-8")
    evidence_log = (tmp_path / "agent_receipts.jsonl").read_text(encoding="utf-8")
    assert "fixture-token" not in prediction_log + evidence_log
    first, second = [json.loads(line) for line in prediction_log.splitlines()]
    assert first["attempt_no"] == 1 and first["http_status"] is None and first["error"]
    assert second["attempt_no"] == 2 and second["receipt"] == received["receipt"]
    assert first["payload"] == second["payload"]
    assert any(json.loads(line)["receipt"] == evidence["receipt"] for line in evidence_log.splitlines())
