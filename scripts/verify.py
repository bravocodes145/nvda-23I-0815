"""Read-only deployment verification; saves actual response evidence, never credentials."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlencode

p = argparse.ArgumentParser()
p.add_argument("--api", default="http://localhost:8000")
p.add_argument("--prometheus", default="http://localhost:9090")
p.add_argument("--grafana", default="http://localhost:3000")
p.add_argument("--output", default="evidence/deployment-verification.json")
args = p.parse_args()
report = {"timestamp_utc": datetime.now(timezone.utc).isoformat(), "checks": {}}
for name, url in {
    "health": args.api + "/health", "ready": args.api + "/ready", "agent": args.api + "/agent/status",
    "prometheus_targets": args.prometheus + "/api/v1/targets", "grafana_health": args.grafana + "/api/health",
    "dashboard": args.grafana + "/api/dashboards/uid/nvda-operations",
}.items():
    with urlopen(url, timeout=15) as r:
        report["checks"][name] = {"http_status": r.status, "response": json.load(r)}
assert report["checks"]["ready"]["response"]["ready"]
targets = report["checks"]["prometheus_targets"]["response"]["data"]["activeTargets"]
assert all(t["health"] == "up" for t in targets), targets
dashboard = report["checks"]["dashboard"]["response"]["dashboard"]
for panel in dashboard["panels"]:
    query = panel["targets"][0]["expr"]
    with urlopen(args.prometheus + "/api/v1/query?" + urlencode({"query": query}), timeout=15) as r:
        result = json.load(r)
    assert result["status"] == "success", query
    report["checks"]["panel_" + str(panel["id"])] = result
Path(args.output).parent.mkdir(parents=True, exist_ok=True)
Path(args.output).write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps({"passed": len(report["checks"]), "evidence": args.output}))
