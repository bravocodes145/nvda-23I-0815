import hashlib
import json
import socket
import subprocess
import threading
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from deploy import replay_setup as setup
from scripts import connect_replay as cli


@pytest.mark.parametrize("url", ["http://example.test", "https://127.0.0.1", "https://example.test?q=1"])
def test_rejects_nonpublic_market_url(url):
    with pytest.raises(setup.SetupError):
        setup.public_target(url)


def test_demo_market_cannot_be_used_by_grading_window(monkeypatch):
    origin = "https://portal.example.test"
    monkeypatch.setenv("REPLAY_SETUP_ORIGIN", origin)
    with pytest.raises(setup.SetupError, match="practice window"):
        setup.check_session(origin + "/demo-market/v1/", "token", "session")
    monkeypatch.setenv("REPLAY_SETUP_DEMO_URL", origin + "/demo-market")
    with pytest.raises(setup.SetupError, match="demo Market API URL"):
        setup.check_session("https://other.example.test", "token", "session")


@pytest.mark.parametrize("action", ["check", "activate", "rollback", "discover"])
def test_activation_preserves_configuration_and_handles_restart(tmp_path, monkeypatch, action):
    root = tmp_path / "repo"
    root.mkdir()
    env = root / ".env"
    original = b"DATA_MODE=offline\nSLACK_WEBHOOK_URL=unchanged\n"
    env.write_bytes(original)
    (tmp_path / "deployed-sha").write_text("a" * 40)
    monkeypatch.setattr(setup, "ROOT", root)
    expected = ("https://api.example.test/v1/", "existing-token", "replay-1")
    canonical = "https://api.example.test"
    configured = expected[1:] if action != "discover" else ("", "")

    def verify(*args):
        assert args == (expected[0], *configured)
        return canonical, expected[2]

    monkeypatch.setattr(setup, "check_session", verify)
    restart_attempts = []

    def compose(command, **kwargs):
        assert command[:2] == ["docker", "compose"]
        assert kwargs["env"]["IMAGE_TAG"] == "sha-" + "a" * 40
        if command[2:] == ["config", "--format", "json"]:
            return SimpleNamespace(stdout=json.dumps({"services": {"app": {"environment": {
                "DATA_MODE": "offline", "MARKET_API_TOKEN": configured[0], "SESSION_ID": configured[1],
            }}}}).encode())
        if command[2] == "up":
            assert command[-1] == "app"
            restart_attempts.append(env.read_text())
            if action == "rollback" and len(restart_attempts) == 1:
                raise subprocess.CalledProcessError(1, command)
        return SimpleNamespace(stdout=b"")

    monkeypatch.setattr(setup.subprocess, "run", compose)
    if action == "check":
        setup.activate({"MARKET_API_URL": expected[0]}, check_only=True)
        assert env.read_bytes() == original and not restart_attempts
    elif action == "rollback":
        with pytest.raises(setup.SetupError, match="offline configuration was restored"):
            setup.activate({"MARKET_API_URL": expected[0]})
        assert env.read_bytes() == original and len(restart_attempts) == 2
    else:
        fields = {"MARKET_API_URL": expected[0]}
        if action == "discover":
            fields.update(MARKET_API_TOKEN=None, SESSION_ID=None)
        setup.activate(fields)
        assert len(restart_attempts) == 1
        assert f"MARKET_API_URL='{canonical}'" in restart_attempts[0]
        assert f"SESSION_ID='{expected[2]}'" in restart_attempts[0]
        assert "DATA_MODE='replay'" in restart_attempts[0]
        assert "SLACK_WEBHOOK_URL=unchanged" in restart_attempts[0]


def test_setup_requires_instructor_key_and_same_origin(monkeypatch):
    key = "isolated-fixture-key"
    origin = "https://portal.example.test"
    monkeypatch.setenv("REPLAY_SETUP_ORIGIN", origin)
    monkeypatch.setenv("REPLAY_SETUP_KEY_SHA256", hashlib.sha256(key.encode()).hexdigest())
    calls = []
    monkeypatch.setattr(setup, "activate", lambda fields, check: calls.append((fields, check)))
    server = setup.ThreadingHTTPServer(("127.0.0.1", 0), setup.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urlopen(base + "/") as page:
            assert "Connect Market API" in page.read().decode()
            assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
        body = {"MARKET_API_URL": "https://api.example.test", "MARKET_API_TOKEN": None, "SESSION_ID": None}
        for sent_key, sent_origin, check, expected in (("wrong", origin, False, 403),
                                                       (key, "https://other.test", False, 403),
                                                       (" " + key + " ", origin, True, 200),
                                                       (key, origin, False, 200)):
            request = Request(base + "/connect", data=json.dumps({**body, "check_only": check}).encode(), headers={
                "Content-Type": "application/json", "Origin": sent_origin, "Authorization": "Bearer " + sent_key,
            })
            try:
                with urlopen(request) as response:
                    assert response.status == expected
            except HTTPError as exc:
                assert exc.code == expected
        assert calls == [(body, True), (body, False)]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize("practice", [False, True])
def test_cli_routes_to_requested_deployment(monkeypatch, practice):
    requests = []

    class Connection:
        def __init__(self, host, timeout):
            assert host == cli.HOST

        def request(self, method, path, data, headers):
            requests.append((method, path, json.loads(data), headers))

        def getresponse(self):
            return SimpleNamespace(status=200, read=lambda size: b'{"message":"verified"}')

        def close(self):
            pass

    monkeypatch.setattr(cli.http.client, "HTTPSConnection", Connection)
    assert cli.submit(practice, True, "https://market.example.test", "session", "key", "token") == (200, "verified")
    method, path, fields, headers = requests[0]
    assert (method, path) == ("POST", "/demo/connect" if practice else "/connect")
    assert fields["MARKET_API_TOKEN"] == "token"
    assert fields["check_only"] is True
    assert headers == {"Content-Type": "application/json", "Origin": cli.ORIGIN,
                       "Authorization": "Bearer key"}


def test_check_session_validates_reply_over_pinned_ip(monkeypatch):
    host = "api.example.test"
    ip = "8.8.8.8"
    requests = []
    monkeypatch.setattr(setup.socket, "getaddrinfo", lambda *args, **kwargs: [
        (socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 443)),
    ])

    class Connection:
        def __init__(self, server, port, timeout):
            assert (server, port) == (host, 443)

        def request(self, method, path, headers):
            requests.append((method, path, headers))

        def getresponse(self):
            return SimpleNamespace(status=200, read=lambda limit: b'{"session_id":"s1","symbol":"NVDA","mode":"REPLAY"}')

        def close(self):
            pass

    class RawSocket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    def connect(address, timeout):
        assert address == (ip, 443)
        return RawSocket()

    monkeypatch.setattr(setup.http.client, "HTTPSConnection", Connection)
    monkeypatch.setattr(setup.socket, "create_connection", connect)
    monkeypatch.setattr(setup.ssl, "create_default_context", lambda: SimpleNamespace(
        wrap_socket=lambda raw, server_hostname: raw if server_hostname == host else None))
    url = f"https://{host}/market/v1/session/"
    assert setup.check_session(url, "fixture", "s1") == (f"https://{host}/market", "s1")
    assert requests == [("GET", "/market/v1/session", {"Authorization": "Bearer fixture"})]
    assert setup.check_session(url, "", "") == (f"https://{host}/market", "s1")
    assert requests[-1] == ("GET", "/market/v1/session", {})
    with pytest.raises(setup.SetupError, match="session ID"):
        setup.check_session(url, "fixture", "different")
