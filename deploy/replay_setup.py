"""Host-only setup for the frozen Compose app."""
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path("/opt/nvda/repo")
APP = ("docker", "compose")
CONFIG = ("MARKET_API_URL", "MARKET_API_TOKEN", "SESSION_ID")
LOCK = threading.Lock()


class SetupError(ValueError):
    pass


def public_target(value):
    if not value.isascii() or re.search(r"[\s\\]", value):
        raise SetupError("Enter a public HTTPS Market API URL.")
    try:
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment):
            raise ValueError
        addresses = socket.getaddrinfo(url.hostname, url.port or 443, type=socket.SOCK_STREAM)
        if not addresses or any(
            not ipaddress.ip_address(address[4][0]).is_global
            or ipaddress.ip_address(address[4][0]).is_multicast for address in addresses
        ):
            raise ValueError
    except (ValueError, OSError) as exc:
        raise SetupError("Enter a public HTTPS Market API URL.") from exc
    return url, addresses


def check_session(base, token, session):
    origin = os.getenv("REPLAY_SETUP_ORIGIN", "")
    demo = os.getenv("REPLAY_SETUP_DEMO_URL", "")
    candidate = base.rstrip("/").removesuffix("/v1/session").removesuffix("/v1")
    if demo and candidate != demo:
        raise SetupError("This practice window accepts only its demo Market API URL.")
    if not demo and origin and candidate.lower().startswith(origin.lower() + "/demo-market"):
        raise SetupError("Open the practice window to connect the demo Market API.")
    url, addresses = public_target(candidate)
    path = url.path.rstrip("/")
    for address in dict.fromkeys(addr[4][0] for addr in addresses):
        conn = http.client.HTTPSConnection(url.hostname, url.port or 443, timeout=5)
        try:
            with socket.create_connection((address, url.port or 443), timeout=5) as raw:
                conn.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=url.hostname)
                headers = {"Authorization": "Bearer " + token} if token else {}
                if demo:
                    headers["X-Replay-Preflight"] = "1"
                conn.request("GET", path + "/v1/session", headers=headers)
                response = conn.getresponse()
                if response.status in (401, 403):
                    raise SetupError("The Market API requires a valid replay token. Enter the instructor's token.")
                if response.status != 200:
                    raise SetupError(f"Market API rejected the session check (HTTP {response.status}).")
                data = json.loads(response.read(65537))
        except (OSError, http.client.HTTPException, json.JSONDecodeError, UnicodeError):
            continue
        finally:
            conn.close()
        if not isinstance(data, dict) or (data.get("symbol"), data.get("mode")) != ("NVDA", "REPLAY"):
            raise SetupError("The URL and token must identify the supplied NVDA replay session.")
        actual = data.get("session_id")
        if not valid_config_value(actual) or (session and actual != session):
            raise SetupError("The Market API returned a missing or mismatched session ID.")
        return urlunsplit(("https", url.netloc, path, "", "")), actual
    raise SetupError("AWS could not reach the Market API over HTTPS.")


def valid_config_value(value):
    return (isinstance(value, str) and re.fullmatch(r"[\x21-\x7e]{1,1500}", value)
            and "'" not in value and "\\" not in value)


def replace_env(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def activate(fields, check_only=False):
    env_path = ROOT / ".env"
    original = env_path.read_bytes()
    image = (ROOT.parent / "deployed-sha").read_text().strip()
    if not re.fullmatch(r"[a-f0-9]{40}", image):
        raise RuntimeError("Invalid frozen deployment revision")
    env = {**os.environ, "IMAGE_TAG": "sha-" + image}

    def compose(*args, timeout=20):
        return subprocess.run([*APP, *args], cwd=ROOT, env=env, check=True, timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout

    active = json.loads(compose("config", "--format", "json"))["services"]["app"]["environment"]
    if (active["DATA_MODE"] or ("replay" if active.get("MARKET_API_URL") else "offline")) != "offline":
        raise SetupError("Replay is already configured. Contact the deployment operator to change it.")
    values = {key: (fields.get(key) or "").strip() for key in CONFIG}
    for key in CONFIG[1:]:
        values[key] = values[key] or active.get(key, "")
    if not values["MARKET_API_URL"]:
        raise SetupError("Enter the Market API URL.")
    if any(val and not valid_config_value(val) for val in values.values()):
        raise SetupError("Connection values contain unsupported characters.")
    values["MARKET_API_URL"], values["SESSION_ID"] = check_session(*(values[key] for key in CONFIG))
    if check_only:
        return
    values["DATA_MODE"] = "replay"
    names = re.compile(r"^\s*(?:export\s+)?(" + "|".join(values) + r")\s*=")
    lines = [line for line in original.decode("utf-8").splitlines() if not names.match(line)]
    lines.extend(f"{key}='{value}'" for key, value in values.items())
    command = ("up", "-d", "--no-deps", "--no-build", "--force-recreate", "--wait", "--wait-timeout", "75", "app")
    replace_env(env_path, ("\n".join(lines) + "\n").encode())
    try:
        compose("config", "--quiet")
        compose(*command, timeout=95)
    except (subprocess.SubprocessError, OSError):
        replace_env(env_path, original)
        compose(*command, timeout=95)
        raise SetupError("The app did not start in replay mode. Its offline configuration was restored.")


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, *_):
        pass

    def reply(self, status, body, kind="application/json", nonce=""):
        if kind == "application/json":
            body = json.dumps({"message": body})
        body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; connect-src 'self'; "
                         f"style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path not in ("/", "/connect"):
            return self.reply(404, "Page not found.")
        nonce = secrets.token_urlsafe(24)
        page = Path(__file__).with_name("replay_setup.html").read_text(encoding="utf-8")
        demo = os.getenv("REPLAY_SETUP_DEMO_URL")
        scope = "Practice deployment · Demo receipts only" if demo else "Instructor deployment · Graded replay"
        if demo:
            page = page.replace("23I-0815 · Rayyan Qamar Hashmi", "Practice deployment · Demo receipts only")
        page = page.replace("PAGE_SCOPE", scope).replace("PAGE_NONCE", nonce)
        self.reply(200, page, "text/html; charset=utf-8", nonce)

    def do_POST(self):
        if self.path != "/connect":
            return self.reply(404, "Page not found.")
        if self.headers.get("Origin") != os.environ["REPLAY_SETUP_ORIGIN"]:
            return self.reply(403, "Use the public HTTPS setup link or the replay CLI.")
        header = self.headers.get("Authorization", "")
        key = header.removeprefix("Bearer ").strip()
        if not header.startswith("Bearer ") or not hmac.compare_digest(
            hashlib.sha256(key.encode()).hexdigest(), os.environ["REPLAY_SETUP_KEY_SHA256"]
        ):
            message = ("Use the practice setup key in this window. The Market API token goes in its own field."
                       if os.getenv("REPLAY_SETUP_DEMO_URL")
                       else "Use the instructor setup key here. Demo keys work in the Practice window.")
            return self.reply(403, message)
        if not LOCK.acquire(blocking=False):
            return self.reply(409, "A connection is already being configured.")
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 6144 or self.headers.get_content_type() != "application/json":
                return self.reply(400, "Invalid setup request.")
            fields = json.loads(self.rfile.read(length))
            if not isinstance(fields, dict):
                return self.reply(400, "Invalid setup fields.")
            check_only = fields.pop("check_only", False)
            if (not isinstance(check_only, bool)
                    or not isinstance(fields.get("MARKET_API_URL"), str)
                    or any(key not in CONFIG or (val is not None and not isinstance(val, str))
                           for key, val in fields.items())):
                return self.reply(400, "Invalid setup fields.")
            activate(fields, check_only)
        except SetupError as exc:
            return self.reply(422, str(exc))
        except (ValueError, UnicodeError):
            return self.reply(400, "Invalid setup request.")
        except (OSError, subprocess.SubprocessError, KeyError):
            return self.reply(503, "Setup could not finish. Contact the deployment operator.")
        finally:
            LOCK.release()
        if check_only:
            return self.reply(200, "Connection verified. Replay remains in its current mode.")
        self.reply(200, "Replay connected. The app is polling the Market API.")


if __name__ == "__main__":
    if not re.fullmatch(r"[a-f0-9]{64}", os.environ["REPLAY_SETUP_KEY_SHA256"]):
        raise ValueError("A private instructor setup key hash is required")
    ROOT = Path(os.getenv("REPLAY_SETUP_ROOT", str(ROOT)))
    ThreadingHTTPServer(("127.0.0.1", int(os.getenv("REPLAY_SETUP_PORT", "8086"))), Handler).serve_forever()
