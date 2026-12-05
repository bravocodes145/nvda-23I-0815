"""HTTPS-backed practice fixture. All prices after the supplied CSV are synthetic."""
import csv
import hashlib
import hmac
import json
import os
import threading
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

EVENTS = 4
LOCK = threading.Lock()


def clock():
    return datetime.now(timezone.utc)


def fixture_bars(path):
    with path.open(newline="") as stream:
        rows = [{"date": row["date"], "volume": int(row["volume"]),
                 **{field: float(row[field]) for field in ("open", "high", "low", "close")}}
                for row in csv.DictReader(stream)]
    day = date.fromisoformat(rows[-1]["date"])
    for i in range(48):
        day += timedelta(days=1)
        while day.weekday() >= 5:
            day += timedelta(days=1)
        opening = rows[-1]["close"]
        closing = opening * (1.08 if i % 2 else 0.93)
        rows.append({"date": day.isoformat(), "open": opening, "close": closing,
                     "low": min(opening, closing) * 0.99, "high": max(opening, closing) * 1.01,
                     "volume": 2_000_000_000 + i * 10_000})
    rows[-EVENTS - 1]["volume"] *= 12
    return rows


class MarketFixture(ThreadingHTTPServer):
    def __init__(self, address, bars, hashes, state_path):
        self.bars = bars
        self.hashes = hashes
        self.state_path = state_path
        self.sessions = json.loads(state_path.read_text()) if state_path.exists() else {}
        super().__init__(address, Handler)

    def save(self):
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.sessions))
        temporary.replace(self.state_path)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def reply(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def identity(self):
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            digest = hashlib.sha256(auth[7:].encode()).hexdigest()
            for session, expected in self.server.hashes.items():
                if hmac.compare_digest(digest, expected):
                    return session
        self.reply(401, {"error_code": "UNAUTHORIZED", "message": "Use the demo Market API token."})

    def snapshots(self, session):
        return self.server.sessions.setdefault(session, {"predictions": {}, "evidence": {}, "deadlines": {}})

    def snapshot(self, state):
        index = len(state["predictions"])
        cutoff = len(self.server.bars) - EVENTS + index
        return index, self.server.bars[:cutoff]

    def do_GET(self):
        session = self.identity()
        if not session:
            return
        with LOCK:
            state = self.snapshots(session)
            index, rows = self.snapshot(state)
            opened = index < EVENTS
            event_id = f"demo-event-{index}" if opened else None
            as_of = rows[-1]["date"]
            url = urlsplit(self.path)
            if url.path == "/status":
                return self.reply(200, {"scope": "DEMO ONLY", "session_id": session,
                                        "predictions": len(state["predictions"]),
                                        "agent_events": len(state["evidence"]),
                                        "last_receipt": next(reversed(state["predictions"].values()), {}).get("receipt"),
                                        "finished": not opened})
            if url.path == "/v1/session":
                deadline = state["deadlines"].get(event_id)
                if opened and not deadline:
                    deadline = (clock() + timedelta(hours=2)).isoformat()
                if opened and event_id not in state["deadlines"] and self.headers.get("X-Replay-Preflight") != "1":
                    state["deadlines"][event_id] = deadline
                    self.server.save()
                return self.reply(200, {"session_id": session, "symbol": "NVDA", "mode": "REPLAY",
                                        "phase": "OPEN" if opened else "FINISHED", "as_of": as_of,
                                        "next_session": self.server.bars[len(rows)]["date"] if opened else None,
                                        "event_id": event_id, "deadline_utc": deadline,
                                        "poll_seconds": 1, "evidence_deadline_utc": (clock() + timedelta(minutes=30)).isoformat()})
            if url.path == "/v1/bars":
                try:
                    limit = int(parse_qs(url.query).get("limit", ["750"])[0])
                    if not 1 <= limit <= 1500:
                        raise ValueError
                except ValueError:
                    return self.reply(422, {"error_code": "BAD_LIMIT", "message": "Use a limit from 1 through 1500."})
                bars = rows[-limit:]
                if index == 1:
                    bars[-1] = {**bars[-1], "volume": None}
                return self.reply(200, {"session_id": session, "event_id": event_id, "as_of": as_of, "bars": bars})
            self.reply(404, {"error_code": "NOT_FOUND", "message": "Unknown demo endpoint."})

    def do_POST(self):
        session = self.identity()
        if not session:
            return
        routes = {"/v1/predictions": ("predictions", "event_id"), "/v1/agent-events": ("evidence", "evidence_id")}
        if self.path not in routes:
            return self.reply(404, {"error_code": "NOT_FOUND", "message": "Unknown demo endpoint."})
        kind, field = routes[self.path]
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 256_000:
                raise ValueError
            payload = json.loads(self.rfile.read(size))
            key = payload[field]
            if not isinstance(key, str) or not 0 < len(key) <= 128:
                raise ValueError
        except (ValueError, TypeError, KeyError):
            return self.reply(422, {"error_code": "BAD_PAYLOAD", "message": "Invalid demo payload."})
        if payload.get("session_id") != session or payload.get("roll_no") != "23I-0815":
            return self.reply(403, {"error_code": "IDENTITY", "message": "Wrong demo session or roll number."})
        with LOCK:
            state = self.snapshots(session)
            seen = state[kind]
            if key in seen:
                if seen[key]["payload"] == payload:
                    return self.reply(200, seen[key]["receipt"])
                return self.reply(409, {"error_code": "CONFLICT", "message": "Submission already exists."})
            if kind == "predictions" and (key != f"demo-event-{len(seen)}" or len(seen) >= EVENTS
                                           or key not in state["deadlines"]
                                           or clock() > datetime.fromisoformat(state["deadlines"][key])):
                return self.reply(409, {"error_code": "EVENT_CLOSED", "message": "No matching open demo event."})
            if kind == "evidence" and len(seen) >= 512:
                return self.reply(409, {"error_code": "DEMO_LIMIT", "message": "Demo evidence capacity reached."})
            receipt = {"receipt_id": f"DEMO_ONLY_{kind}_{key}", "accepted_at": clock().isoformat(), "status": "ACCEPTED"}
            seen[key] = {"payload": payload, "receipt": receipt}
            self.server.save()
            self.reply(201, receipt)


if __name__ == "__main__":
    bars = fixture_bars(Path(os.environ["DEMO_DATASET"]))
    hashes = json.loads(Path(os.environ["DEMO_TOKEN_HASHES"]).read_text())
    MarketFixture(("127.0.0.1", 18087), bars, hashes, Path(os.environ["DEMO_STATE"])).serve_forever()
