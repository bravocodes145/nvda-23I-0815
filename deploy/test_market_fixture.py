import hashlib
import json
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from deploy.market_fixture import MarketFixture, fixture_bars


def test_demo_market_auth_isolation_and_idempotence(tmp_path):
    tokens = ("first-fixture-token", "second-fixture-token")
    sessions = ("first", "second")
    hashes = {session: hashlib.sha256(token.encode()).hexdigest() for session, token in zip(sessions, tokens)}
    server = MarketFixture(("127.0.0.1", 0), fixture_bars(Path("data/nvda.csv")),
                           hashes, tmp_path / "state.json")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"

    def call(path, token=tokens[0], data=None, preflight=False):
        body = json.dumps(data).encode() if data else None
        headers = {"Authorization": "Bearer " + token}
        if preflight:
            headers["X-Replay-Preflight"] = "1"
        try:
            with urlopen(Request(url + path, data=body, headers=headers)) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            return exc.code, json.load(exc)

    try:
        assert call("/v1/session", "invalid")[0] == 401
        assert call("/v1/session", preflight=True)[0] == 200
        assert not server.sessions["first"]["deadlines"]
        status, session = call("/v1/session")
        assert status == 200 and session["session_id"] == "first" and session["phase"] == "OPEN"
        status, snapshot = call("/v1/bars?limit=42")
        assert status == 200 and len(snapshot["bars"]) == 42 and snapshot["as_of"] == session["as_of"]
        prediction = {"session_id": "first", "roll_no": "23I-0815", "event_id": session["event_id"]}
        status, receipt = call("/v1/predictions", data=prediction)
        assert status == 201 and receipt["receipt_id"].startswith("DEMO_ONLY_")
        assert call("/v1/predictions", data=prediction) == (200, receipt)
        assert call("/v1/predictions", data={**prediction, "direction": "DOWN"})[0] == 409
        assert call("/v1/predictions", token=tokens[1], data=prediction)[0] == 403
        assert call("/v1/agent-events", data={**prediction, "evidence_id": "one"})[0] == 201
        assert call("/status")[1]["agent_events"] == 1
        assert call("/status", token=tokens[1])[1]["predictions"] == 0
        assert json.loads((tmp_path / "state.json").read_text())["first"]["predictions"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
