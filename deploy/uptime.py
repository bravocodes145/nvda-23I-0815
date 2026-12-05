"""Append UTC readiness evidence without storing credentials or creating another service."""
import json
import sys
from datetime import datetime, timezone
from urllib.request import urlopen


def main():
    row = {"timestamp_utc": datetime.now(timezone.utc).isoformat(), "checks": {}}
    for endpoint in ("health", "ready"):
        try:
            with urlopen("http://127.0.0.1:8000/" + endpoint, timeout=5) as response:
                body = json.load(response)
                assert response.status == 200 and (body.get("status") == "ok" or body.get("ready") is True)
                row["checks"][endpoint] = body
        except Exception as error:
            row["checks"][endpoint] = {"error_type": type(error).__name__}
    with open(sys.argv[1], "a", encoding="utf-8") as output:
        output.write(json.dumps(row) + "\n")
    return int(any("error_type" in value for value in row["checks"].values()))


if __name__ == "__main__":
    sys.exit(main())
