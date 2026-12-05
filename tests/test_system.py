import copy
import json
import threading
import time
from datetime import date, timedelta, datetime, timezone
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from src.api import create_app
from src.config import Config
from src.data import canonical, digest, features, labeled, merge_history, read_csv, validate
from src.model import Blocked, gate, load, promote, train
from src.runtime import Agent


@pytest.fixture(autouse=True)
def isolate_tracking(monkeypatch):
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)


@pytest.fixture
def bars():
    rng = np.random.default_rng(42)
    rows = []
    close = 100.0
    for i in range(320):
        opening = close
        close *= float(np.exp(rng.normal(0.001, 0.02)))
        rows.append({"date": (date(2020, 1, 1) + timedelta(days=i)).isoformat(),
                     "open": opening, "high": max(opening, close) * 1.01,
                     "low": min(opening, close) * 0.99, "close": close,
                     "volume": int(rng.integers(10000, 30000))})
    return rows


@pytest.fixture
def config(tmp_path):
    return Config(roll="23I-0815", mode="offline", dataset="data/nvda.csv", evidence=str(tmp_path),
                  url="http://localhost:9999", token="test-private-token", session="local-test", poll=0.01)


def session(bars, event="e1"):
    return {"session_id": "local-test", "symbol": "NVDA", "mode": "REPLAY", "phase": "OPEN",
            "event_id": event, "as_of": bars[-1]["date"],
            "next_session": (date.fromisoformat(bars[-1]["date"]) + timedelta(days=1)).isoformat(),
            "deadline_utc": datetime.fromtimestamp(time.time() + 60, timezone.utc).isoformat(), "poll_seconds": 0.01}


def snap(bars, s):
    return {k: s[k] for k in ("session_id", "event_id", "as_of")} | {"bars": bars}


def accepted(method, path, payload=None, timeout=5):
    return 201, {"status": "ACCEPTED", "receipt_id": "local-" + (payload.get("event_id") or "evidence"),
                 "accepted_at": "2026-12-05T00:00:00Z"}, {}


def test_supplied_data_is_nvda_only():
    rows = read_csv("data/nvda.csv")
    assert len(rows) == 1259
    assert rows[0]["date"] == "2013-02-08"
    assert rows[-1]["date"] == "2018-02-07"


@pytest.mark.parametrize("field,value", [("close", None), ("close", float("nan")), ("volume", -1),
                                           ("close", float("inf")), ("volume", 10**500), ("open", "120.0"),
                                           ("volume", 1.5), ("open", True), ("low", 0), ("high", 0)])
def test_rejects_unsafe_data(bars, field, value):
    bars[-1][field] = value
    with pytest.raises((ValueError, TypeError)):
        validate(bars)


def test_duplicate_future_and_unsorted_dates(bars):
    with pytest.raises(ValueError):
        validate(bars + [bars[-1]])
    with pytest.raises(ValueError):
        validate(bars, bars[-2]["date"])
    with pytest.raises(ValueError):
        validate(list(reversed(bars)))


@pytest.mark.parametrize("change", [lambda row: row.pop("open"), lambda row: row.update(extra=1),
                                    lambda row: row.update(date="2020-02-30")])
def test_rejects_malformed_schema_and_dates(bars, change):
    change(bars[-1])
    with pytest.raises(ValueError):
        validate(bars)


def test_large_representable_volume_has_numeric_features(bars):
    bars[-1]["volume"] = 10**25
    assert validate(bars)
    assert np.isfinite(features(bars).tail(1).to_numpy()).all()


def test_last_row_unlabeled_and_features_causal(bars):
    x = features(bars)
    _, y, indexes = labeled(bars)
    assert indexes[-1] == len(bars) - 2
    assert len(y) == len(bars) - 21
    changed = copy.deepcopy(bars)
    changed[-1]["close"] *= 10
    assert features(changed).iloc[:-1].equals(x.iloc[:-1])


def test_zero_volume_is_valid_and_predictable(bars):
    for row in bars:
        row["volume"] = 0
    assert validate(bars)
    assert not features(bars).tail(1).isna().any().any()
    assert features(bars).iloc[-1]["volume_ratio"] == 0


def test_authoritative_repairs_do_not_append_duplicates(bars):
    correction = copy.deepcopy(bars[200:])
    correction[0]["volume"] = 0
    merged = merge_history(bars, correction)
    assert len(merged) == len(bars)
    assert merged[200]["volume"] == 0
    assert validate(merged)
    assert digest(bars) != digest(merged)
    assert canonical(bars) == canonical(list(reversed(bars)))


def test_prediction_contract_and_duplicate_restart(config, bars):
    config.mode = "replay"
    calls = []
    def transport(method, path, payload=None, timeout=5):
        calls.append((path, copy.deepcopy(payload)))
        return accepted(method, path, payload, timeout)
    a = Agent(config, transport)
    s = session(bars)
    a.process(s, snap(bars, s))
    p = a.s["latest"]
    assert p["status"] == "PREDICTED"
    assert 0 <= p["probability_up"] <= 1
    assert p["direction"] == ("UP" if p["probability_up"] > 0.5 else "DOWN")
    assert p["data_sha256"] == digest(bars)
    assert p["trained_through"] <= p["as_of"]
    assert len(p["model_sha256"]) == 64
    a.process(s, snap(bars, s))
    a.close()
    b = Agent(config, transport)
    b.process(s, snap(bars, s))
    assert len([p for p in calls if p[0] == "/v1/predictions"]) == 1
    assert b.s["last_receipt_id"] == "local-e1"
    assert config.token not in "".join(p.read_text() for p in Path(config.evidence).glob("*.jsonl"))
    b.close()


def test_timeout_retry_preserves_exact_payload(config, bars):
    config.mode = "replay"
    sent = []
    def transport(method, path, payload=None, timeout=5):
        sent.append(copy.deepcopy(payload))
        if len(sent) == 1:
            return None, None, {}
        return accepted(method, path, payload, timeout)
    a = Agent(config, transport)
    s = session(bars)
    a.process(s, snap(bars, s))
    key = "local-test:e1"
    assert not a.s["decisions"][key]["receipt"]
    a.close()
    b = Agent(config, transport)
    b.s["decisions"][key]["retry_at"] = 0
    b.submit(key)
    assert sent[0] == sent[1]
    assert b.s["decisions"][key]["receipt"]
    b.close()


def test_lost_receipt_recovered_after_event_closes(config, bars):
    config.mode = "replay"
    a = Agent(config, lambda *args, **kwargs: (None, None, {}))
    s = session(bars)
    a.process(s, snap(bars, s))
    d = a.s["decisions"]["local-test:e1"]
    original = copy.deepcopy(d["payload"])
    d.update(deadline="2000-01-01T00:00:00Z", retry_at=0)
    a.transport = accepted
    a.submit("local-test:e1", recover=True)
    assert d["receipt"] and d["payload"] == original
    a.close()


def test_missing_receipt_does_not_count_acceptance(config, bars):
    config.mode = "replay"
    a = Agent(config, lambda *args, **kwargs: (201, {}, {}))
    s = session(bars)
    a.process(s, snap(bars, s))
    d = a.s["decisions"]["local-test:e1"]
    assert not d["receipt"] and not d["terminal"]
    d["retry_at"] = 0
    a.transport = accepted
    a.submit("local-test:e1")
    assert d["receipt"]
    a.close()


def test_invalid_snapshot_abstains_and_archives(config, bars):
    config.mode = "replay"
    a = Agent(config, accepted)
    incumbent_hash = a.model[1]["model_sha256"]
    a.s.update(drift_latched=True, drift_detected=True, drift_features=["volume_skewness"])
    bars[-1]["close"] = None
    s = session(bars)
    a.process(s, snap(bars, s))
    p = a.s["latest"]
    assert p["status"] == "ABSTAINED" and p["reason_code"] == "INVALID_DATA"
    assert p["probability_up"] is None and p["direction"] is None
    assert not p["drift_detected"] and not a.status()["data_quality_ok"]
    assert p["model_sha256"] == incumbent_hash
    assert a.s["drift_features"] == ["volume_skewness"] and a.s["retrain"] is None
    assert list((Path(config.evidence) / "snapshots").glob("*.json"))
    a.close()


def test_volume_skew_is_detected_when_only_volume_changes():
    from src.model import check_drift

    reference = read_csv("data/nvda.csv")
    current = copy.deepcopy(reference)
    current[-2]["volume"] *= 10
    _, normal = check_drift(reference, reference)
    detected, changed = check_drift(reference, current)
    assert detected and "volume_skewness" in changed["affected_features"]
    before = normal["measurements"]
    after = changed["measurements"]
    assert not before["volume_skewness"]["detected"]
    assert after["return1"] == before["return1"] and after["volatility20"] == before["volatility20"]
    assert after["volume_skewness"]["absolute_change"] > after["volume_skewness"]["threshold"]


def test_discovered_replay_session_can_send_anonymous_requests(tmp_path, monkeypatch):
    monkeypatch.setenv("ROLL_NO", "")
    monkeypatch.delenv("DATA_MODE", raising=False)
    monkeypatch.setenv("MARKET_API_URL", "https://market.example.test/v1/session/")
    monkeypatch.setenv("SESSION_ID", "")
    monkeypatch.setenv("EVIDENCE_PATH", str(tmp_path))
    monkeypatch.setenv("DATASET_PATH", "data/nvda.csv")
    monkeypatch.delenv("MARKET_API_TOKEN", raising=False)
    from unittest.mock import MagicMock

    from src import config as config_module, runtime

    response = MagicMock()
    response.__enter__.return_value = response
    response.status, response.headers = 200, {}
    response.read.return_value = b'{"mode":"REPLAY","symbol":"NVDA","session_id":"discovered"}'
    urlopen = MagicMock(return_value=response)
    monkeypatch.setattr(config_module, "urlopen", urlopen)
    monkeypatch.setattr(runtime, "urlopen", urlopen)
    config = Config.env()
    assert (config.mode, config.roll, config.session) == ("replay", "23I-0815", "discovered")
    agent = Agent(config)
    assert agent.http("GET", "/v1/session")[1]["session_id"] == "discovered"
    assert len(urlopen.call_args_list) == 2
    for call in urlopen.call_args_list:
        assert call.args[0].full_url == "https://market.example.test/v1/session"
        assert call.args[0].get_header("Authorization") is None
    agent.close()


def test_identity_race_discards_snapshot(config, bars):
    config.mode = "replay"
    a = Agent(config, accepted)
    s = session(bars)
    wrong = snap(bars, s) | {"event_id": "different"}
    a.process(s, wrong)
    assert not a.s["decisions"]
    a.close()


@pytest.mark.parametrize("code", [401, 403, 409, 422])
def test_contract_errors_are_terminal(config, bars, code):
    config.mode = "replay"
    calls = []
    def transport(*args, **kwargs):
        calls.append(args)
        return code, {}, {}
    a = Agent(config, transport)
    s = session(bars)
    a.process(s, snap(bars, s))
    a.submit("local-test:e1")
    assert len(calls) == 1
    assert a.s["decisions"]["local-test:e1"]["terminal"]
    a.close()


def test_deadline_and_retry_after(config, bars):
    config.mode = "replay"
    calls = []
    def transport(*args, **kwargs):
        calls.append(args)
        return 429, {}, {"Retry-After": "30"}
    a = Agent(config, transport)
    s = session(bars)
    a.process(s, snap(bars, s))
    d = a.s["decisions"]["local-test:e1"]
    assert d["retry_at"] >= time.time() + 29
    a.submit("local-test:e1")
    assert len(calls) == 1
    d["retry_at"] = 0
    d["deadline"] = "2000-01-01T00:00:00Z"
    a.submit("local-test:e1")
    assert d["terminal"] and len(calls) == 1
    a.close()


def test_bar_rate_limit_and_auth_listener_stop(config, bars):
    config.mode = "replay"
    s = session(bars)
    def limited(method, path, payload=None, timeout=5):
        return (200, s, {}) if path == "/v1/session" else (429, {}, {"Retry-After": "30"})
    a = Agent(config, limited)
    assert a.tick() >= 29
    assert not a.s["decisions"]
    calls = []
    def unauthorized(*args, **kwargs):
        calls.append(args)
        return 401, {}, {}
    a.transport = unauthorized
    a.run()
    assert len(calls) == 1 and a.s["state"] == "AUTH_ERROR"
    a.close()


def test_offline_never_contacts_central_and_api_contract(config):
    from unittest.mock import patch
    with patch("src.runtime.urlopen", side_effect=AssertionError("offline network")):
        with TestClient(create_app(config)) as c:
            assert c.get("/health").json() == {"status": "ok", "roll_no": "23I-0815"}
            assert c.get("/ready").status_code == 200
            assert c.get("/prediction/latest").status_code == 404
            assert c.get("/agent/status").json()["state"] == "OFFLINE"
            metrics = c.get("/metrics").text
            for name in ("nvda_predictions_total", "nvda_data_validation_failures_total", "nvda_drift_detected",
                         "nvda_model_retrains_total", "nvda_prediction_latency_seconds", "nvda_submission_failures_total"):
                assert name in metrics


def test_quality_gate_accept_reject_and_rollback(tmp_path, bars, monkeypatch):
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    candidate = train(bars[:200], tmp_path)
    assert candidate[1]["evaluation_fit_label_cutoff"] <= candidate[1]["evaluation_start"]
    assert promote(tmp_path, candidate)
    first = load(tmp_path)
    second = train(bars, tmp_path, first)
    assert second[1]["evaluation_start"] > first[1]["trained_through"]
    assert promote(tmp_path, second)
    assert (tmp_path / "previous_model_manifest.json").exists()
    bad = copy.deepcopy(second)
    bad[1]["gate"]["passed"] = False
    bad[1]["model_version"] = "must-not-serve"
    assert not promote(tmp_path, bad)
    assert load(tmp_path)[1]["model_version"] == second[1]["model_version"]
    assert not gate({"brier": 0.4}, {"brier": 0.25})
    with pytest.raises(Blocked):
        train(bars, tmp_path, load(tmp_path))
    path = tmp_path / second[1]["model_path"]
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="hash"):
        load(tmp_path)


def test_real_regime_reversal_candidate_rejected(config, bars, monkeypatch):
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    close = 100.0
    for i, row in enumerate(bars):
        opening = close
        change = -0.02 if i >= 256 or i % 10 == 0 else 0.01
        close *= 1 + change
        row.update(open=opening, close=close, low=min(opening, close) * 0.99, high=max(opening, close) * 1.01)
    config.mode = "replay"
    a = Agent(config, accepted)
    original = a.model[1]["model_sha256"]
    s = session(bars)
    a.process(s, snap(bars, s))
    assert a.s["retrain"] is not None
    a.training_tick()
    result = a.future.result(timeout=90)
    assert result[1]["validation"]["brier"] > result[1]["baseline"]["brier"] + 0.02
    assert not result[1]["gate"]["passed"]
    a.training_tick()
    assert a.s["retrain_counts"]["rejected"] == 1
    assert a.model[1]["model_sha256"] == original
    assert load(config.evidence)[1]["model_sha256"] == original
    a.close()


def test_nan_snapshot_archived_before_abstention(config, bars):
    config.mode = "replay"
    a = Agent(config, accepted)
    bars[-1]["close"] = float("nan")
    s = session(bars)
    a.process(s, snap(bars, s))
    assert a.s["latest"]["reason_code"] == "INVALID_DATA"
    assert a.s["latest"]["data_sha256"] is None
    a.close()


def test_finished_settles_final_label_and_evidence(config, bars):
    config.mode = "replay"
    a = Agent(config, accepted)
    s = session(bars[:-1])
    a.process(s, snap(bars[:-1], s))
    final = s | {"phase": "FINISHED", "as_of": bars[-1]["date"], "event_id": None,
                 "next_session": None, "deadline_utc": None,
                 "evidence_deadline_utc": datetime.fromtimestamp(time.time() + 600, timezone.utc).isoformat()}
    def transport(method, path, payload=None, timeout=5):
        if path == "/v1/session":
            return 200, final, {}
        if path.startswith("/v1/bars"):
            return 200, snap(bars, final), {}
        return accepted(method, path, payload, timeout)
    a.transport = transport
    a.tick()
    assert a.s["final_settled"]
    assert len(a.s["settled"]) == 1
    a.evidence_tick()
    a.evidence_future.result(timeout=5)
    a.evidence_tick()
    assert all(d["receipt"] for d in a.s["outbox"].values())
    assert (Path(config.evidence) / "agent_receipts.jsonl").exists()
    a.close()


def test_stalled_evidence_does_not_block_new_forecast(config, bars):
    config.mode = "replay"
    stalled, release = threading.Event(), threading.Event()
    def transport(method, path, payload=None, timeout=5):
        if path == "/v1/agent-events":
            stalled.set()
            assert release.wait(5)
        return accepted(method, path, payload, timeout)
    a = Agent(config, transport)
    try:
        a.event("ERROR", "SIMULATED_EVIDENCE_DELAY")
        a.evidence_tick()
        assert stalled.wait(2)
        event = session(bars)
        a.process(event, snap(bars, event))
        assert a.s["last_receipt_id"] == "local-e1"
        assert not a.evidence_future.done()
    finally:
        release.set()
        a.close()


def test_training_resumes_after_block_and_interrupted_worker(config, bars):
    config.mode = "replay"
    a = Agent(config, accepted)
    short_event = session(bars[:10])
    a.process(short_event, snap(bars[:10], short_event))
    if a.s["retrain"] is None:
        a.request_retrain(short_event["event_id"], {"reason": "test drift alert"})
    request = a.s["retrain"]
    a.training_tick()
    with pytest.raises(Blocked):
        a.future.result(timeout=15)
    a.training_tick()
    assert a.future is None and a.s["retrain"]["trigger"] == request["trigger"]
    # Reproduce a durable worker-start record whose process died before fitting.
    request["in_flight"] = True
    a.close()
    a = Agent(config, accepted)
    assert a.s["retrain"]["last_attempt"] is None
    full_event = session(bars, "e2")
    a.process(full_event, snap(bars, full_event))
    a.training_tick()
    candidate = a.future.result(timeout=120)
    ready_candidate = a.future
    incumbent = a.model[1]["model_sha256"]
    damaged = copy.deepcopy(bars)
    damaged[-1]["volume"] = None
    bad_event = session(damaged, "missing-volume")
    a.process(bad_event, snap(damaged, bad_event))
    a.training_tick()
    assert a.future is ready_candidate and a.model[1]["model_sha256"] == incumbent
    assert not a.s["latest"]["drift_detected"] and not a.status()["data_quality_ok"]
    recovered = session(bars, "quality-restored")
    a.process(recovered, snap(bars, recovered))
    a.training_tick()
    assert candidate[1]["trigger_evidence_id"] == request["trigger"]
    assert sum(a.s["retrain_counts"].values()) == 1
    a.close()


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_transient_gateway_failure_recovers_same_envelope(config, bars, status):
    config.mode = "replay"
    a = Agent(config, lambda *args, **kwargs: (status, {}, {}))
    event = session(bars)
    a.process(event, snap(bars, event))
    decision = a.s["decisions"]["local-test:e1"]
    assert not decision["terminal"] and not decision["receipt"]
    original = copy.deepcopy(decision["payload"])
    a.transport = accepted
    decision["retry_at"] = 0
    a.submit("local-test:e1")
    assert decision["receipt"] and decision["payload"] == original
    a.close()


def test_matured_bias_requires_labels_and_queues_distinct_drift(config, bars):
    config.mode = "replay"
    a = Agent(config, accepted)
    a.request_retrain("feature-shift", {"feature": "return1"})
    for i, (current, target) in enumerate(zip(bars[:30], bars[1:31])):
        y = target["close"] > current["close"]
        a.s["decisions"][str(i)] = {"receipt": {"status": "ACCEPTED"}, "baseline": 0.5,
            "payload": {"status": "PREDICTED", "as_of": current["date"], "target_date": target["date"],
                        "probability_up": 0.05 if y else 0.95}}
    a.settle(bars[:30], "twenty-nine")
    assert len(a.s["settled"]) == 29 and not a.s["bias_latched"]
    a.settle(bars[:31], "thirtieth")
    a.settle(bars[:31], "repeated")
    assert a.s["bias_latched"] and a.s["retrain"]["event_id"] == "feature-shift"
    assert [item["event_id"] for item in a.s["retrain_queue"]] == ["thirtieth"]
    a.close()
