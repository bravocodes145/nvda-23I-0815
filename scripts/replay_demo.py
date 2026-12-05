"""Real HTTP replay against a local fixture; receipts are TEST ONLY, never instructor evidence."""
import copy
import json
import tempfile
import threading
import time
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from src.config import Config
from src.data import atomic_json, read_csv
from src.runtime import Agent


def main():
    bars = read_csv("data/nvda.csv")
    day = date.fromisoformat(bars[-1]["date"])
    for i in range(48):
        day += timedelta(days=1)
        while day.weekday() >= 5:
            day += timedelta(days=1)
        opening = bars[-1]["close"]
        close = opening * (1.08 if i % 2 else 0.93)
        bars.append({"date": day.isoformat(), "open": opening, "close": close,
                     "low": min(opening, close) * 0.99, "high": max(opening, close) * 1.01,
                     "volume": 2000000000 + i * 10000})
    state = {"index": 0, "predictions": {}, "evidence": {}, "requests": [], "deadlines": {},
             "accepted_at": {}, "conflicts": 0, "deadline_failures": 0}
    starts = list(range(len(bars) - 4, len(bars)))
    bars[starts[0] - 1]["volume"] *= 12

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.headers.get("Authorization") != "Bearer local-test-secret":
                return self.reply(401, {})
            state["requests"].append(self.path)
            i = state["index"]
            opened = i < len(starts)
            n = starts[i] if opened else len(bars)
            event = f"local-event-{i}" if opened else None
            waiting_for_promotion = i == 3 and not a.s["retrain_counts"]["promoted"]
            if self.path == "/v1/session":
                phase = "CLOSED" if waiting_for_promotion else "OPEN" if opened else "FINISHED"
                deadline = state["deadlines"].setdefault(event, time.time() + 60) if phase == "OPEN" else None
                self.reply(200, {"session_id": "local-http-demo", "symbol": "NVDA", "mode": "REPLAY",
                    "phase": phase, "as_of": bars[n - 1]["date"],
                    "next_session": bars[n]["date"] if opened else None, "event_id": event,
                    "deadline_utc": datetime.fromtimestamp(deadline, timezone.utc).isoformat() if deadline else None,
                    "poll_seconds": 0.1, "evidence_deadline_utc": datetime.fromtimestamp(time.time() + 600, timezone.utc).isoformat()})
            elif self.path.startswith("/v1/bars?"):
                rows = copy.deepcopy(bars[max(0, n - 750):n])
                if i == 1:
                    rows[-1]["volume"] = None
                self.reply(200, {"session_id": "local-http-demo", "event_id": event,
                                 "as_of": bars[n - 1]["date"], "bars": rows})
            else:
                self.reply(404, {})

        def do_POST(self):
            if self.headers.get("Authorization") != "Bearer local-test-secret":
                return self.reply(401, {})
            p = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            collection = state["predictions"] if self.path == "/v1/predictions" else state["evidence"]
            key = p["event_id"] if self.path == "/v1/predictions" else p["evidence_id"]
            if key in collection and collection[key] != p:
                state["conflicts"] += 1
                return self.reply(409, {})
            existing = key in collection
            accepted_at = time.time()
            if self.path == "/v1/predictions" and not existing:
                if accepted_at >= state["deadlines"].get(key, 0):
                    state["deadline_failures"] += 1
                    return self.reply(409, {})
                state["accepted_at"][key] = accepted_at
            collection[key] = p
            if self.path == "/v1/predictions" and not existing:
                state["index"] += 1
            self.reply(200 if existing else 201, {"receipt_id": "LOCAL_TEST_ONLY_" + key,
                        "accepted_at": datetime.now(timezone.utc).isoformat(), "status": "ACCEPTED"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = Path("runtime/http-demo")
    root.mkdir(parents=True, exist_ok=True)
    # Each run gets isolated state; no prior test acceptance can hide a duplicate bug.
    directory = tempfile.mkdtemp(prefix="run-", dir=root)
    c = Config("23I-0815", "replay", "data/nvda.csv", directory,
               f"http://127.0.0.1:{server.server_port}", "local-test-secret", "local-http-demo", 0.1)
    a = Agent(c)
    worker = threading.Thread(target=a.run, daemon=True)
    worker.start()
    deadline = time.time() + 120
    while time.time() < deadline:
        if a.s.get("final_settled") and not a.future and not a.s["retrain"] and all(v["receipt"] or v["terminal"] for v in a.s["outbox"].values()):
            break
        time.sleep(0.2)
    a.stop.set()
    worker.join(timeout=10)
    a.close()
    server.shutdown()
    assert len(state["predictions"]) == 4, state["predictions"]
    invalid = state["predictions"]["local-event-1"]
    assert invalid["reason_code"] == "INVALID_DATA" and not invalid["drift_detected"]
    assert invalid["model_sha256"] == state["predictions"]["local-event-0"]["model_sha256"]
    assert state["predictions"]["local-event-2"]["status"] == "PREDICTED"
    assert a.s["final_settled"]
    triggers = [v for v in state["evidence"].values()
                if v["action"] == "RETRAIN_REQUESTED" and v["event_id"] == "local-event-0"]
    assert any("volume_skewness" in v["details"]["new_features"] for v in triggers)
    assert not any(v["action"] == "RETRAIN_REQUESTED" and v["event_id"] == "local-event-1"
                   for v in state["evidence"].values())
    assert any(v["action"] in ("PROMOTE", "REJECT") for v in state["evidence"].values())
    assert state["predictions"]["local-event-3"]["model_sha256"] == a.model[1]["model_sha256"]
    assert state["predictions"]["local-event-3"]["status"] == "PREDICTED"
    assert state["predictions"]["local-event-3"]["model_sha256"] != state["predictions"]["local-event-0"]["model_sha256"]
    assert state["deadline_failures"] == state["conflicts"] == 0
    report = {"scope": "LOCAL HTTP FIXTURE ONLY; no instructor calls or receipts", "runtime_path": directory,
              "predictions": state["predictions"], "evidence_records": len(state["evidence"]),
              "valid_events_predicted": 3, "valid_events_total": 3,
              "deadline_failures": state["deadline_failures"], "conflicting_retries": state["conflicts"],
              "minimum_submission_margin_seconds": min(state["deadlines"][event] - t for event, t in state["accepted_at"].items()),
              "final_settled": a.s["final_settled"], "retrain_counts": a.s["retrain_counts"],
              "volume_skewness": triggers[0]["details"]["measurements"]["volume_skewness"],
              "missing_volume": {"abstained": invalid["status"] == "ABSTAINED",
                                 "drift_detected": invalid["drift_detected"],
                                 "incumbent_retained": True, "retrain_triggered": False},
              "serving_model": a.model[1], "authenticated_http_requests": len(state["requests"])}
    atomic_json("evidence/local-http-demo.json", report)
    for filename in ("predictions.jsonl", "agent_events.jsonl", "agent_receipts.jsonl"):
        import shutil
        out = Path("evidence/local-replay")
        out.mkdir(exist_ok=True)
        shutil.copyfile(Path(directory) / filename, out / filename)
    print(json.dumps({"accepted_test_decisions": 4, "retrain_counts": a.s["retrain_counts"],
                      "evidence": "evidence/local-http-demo.json"}))


if __name__ == "__main__":
    main()
