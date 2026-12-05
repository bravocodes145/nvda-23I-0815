"""Exercise the offline Kubernetes deployment in its dedicated demo namespace."""
import argparse
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path


def wait_for(check, what, timeout=180):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(1)
    raise TimeoutError(what)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", required=True)
    parser.add_argument("--kubeconfig")
    parser.add_argument("--output", default="evidence/kubernetes-verification.json")
    args = parser.parse_args()
    namespace = "nvda-23i-0815-demo"
    command = ["kubectl", "--context", args.context, "--namespace", namespace]
    if args.kubeconfig:
        command.extend(["--kubeconfig", args.kubeconfig])

    def kube(*parts):
        return subprocess.check_output([*command, *parts], text=True, timeout=60)

    def get(*parts):
        return json.loads(kube("get", *parts, "-o", "json"))

    def pod_map():
        return {pod["metadata"]["name"]: pod for pod in get("pods", "-l", "app=nvda")["items"]}

    def routed_pods():
        slices = get("endpointslice", "-l", "kubernetes.io/service-name=nvda")["items"]
        return sorted({endpoint["targetRef"]["name"] for item in slices
                       for endpoint in (item["endpoints"] or []) if endpoint["conditions"].get("ready")})

    def stage(count, without=None):
        pods = pod_map()
        ready = routed_pods()
        if len(pods) == count and ready == sorted(pods) and without not in pods:
            return [pods[name] for name in ready]
        return None

    def probe(pod):
        name = pod["metadata"]["name"]
        code = """import hashlib, json
from pathlib import Path
from urllib.request import urlopen
root = Path('/evidence')
manifest = json.loads((root / 'model_manifest.json').read_text())
model_hash = hashlib.sha256((root / manifest['model_path']).read_bytes()).hexdigest()
assert model_hash == manifest['model_sha256']
checks = {'model_sha256': model_hash}
for host, path in [('127.0.0.1', 'health'), ('127.0.0.1', 'ready'),
                   ('127.0.0.1', 'agent/status'), ('nvda', 'ready')]:
    with urlopen(f'http://{host}:8000/{path}', timeout=5) as response:
        assert response.status == 200
        checks[f'{host}/{path}'] = json.load(response)
print(json.dumps(checks))
"""
        container = pod["status"]["containerStatuses"][0]
        checks = json.loads(kube("exec", name, "--", "python", "-c", code))
        assert checks["127.0.0.1/health"] == {"status": "ok", "roll_no": "23I-0815"}
        assert checks["127.0.0.1/ready"]["ready"] and checks["nvda/ready"]["ready"]
        assert checks["127.0.0.1/agent/status"]["state"] == "OFFLINE"
        return {"pod": name, "uid": pod["metadata"]["uid"], "image": container["imageID"],
                "restart_count": container["restartCount"], "checks": checks}

    kube("apply", "-f", str(Path(__file__).with_name("offline.yaml")))
    initial = wait_for(lambda: stage(1), "initial rollout")
    before = [probe(pod) for pod in initial]
    print("One ready replica", flush=True)
    replacement = []
    liveness = {}
    try:
        kube("scale", "deployment/nvda", "--replicas=3")
        expanded = wait_for(lambda: stage(3), "scale to three")
        scaled = [probe(pod) for pod in expanded]
        assert {entry["checks"]["model_sha256"] for entry in scaled} == {before[0]["checks"]["model_sha256"]}
        print("Three ready replicas on the Service", flush=True)

        name = scaled[0]["pod"]
        healthy_peer = scaled[1]["pod"]
        print("Pausing one demo API process to exercise probes", flush=True)
        server_pid = "int(open('/tmp/nvda-server.pid').read())"
        kube("exec", name, "--", "python", "-c", f"import os, signal; os.kill({server_pid}, signal.SIGSTOP)")
        try:
            degraded = wait_for(lambda: (ready if name not in (ready := routed_pods()) and len(ready) == 2
                                         else None), "service exclusion during failed readiness", timeout=45)
            peer = probe(pod_map()[healthy_peer])
            recovered = wait_for(
                lambda: (pods if (pods := stage(3)) and
                         next(pod for pod in pods if pod["metadata"]["name"] == name)
                         ["status"]["containerStatuses"][0]["restartCount"] > scaled[0]["restart_count"] else None),
                "container restart after failed liveness", timeout=90)
            revived = probe(next(pod for pod in recovered if pod["metadata"]["name"] == name))
        finally:
            subprocess.run([*command, "exec", name, "--", "python", "-c",
                            f"import os, signal; os.kill({server_pid}, signal.SIGCONT)"],
                           capture_output=True, timeout=10, check=False)
        events = get("events", "--field-selector", f"involvedObject.uid={scaled[0]['uid']}")["items"]
        failures = [event["message"] for event in events if event["reason"] == "Unhealthy"]
        assert any("Readiness probe failed" in message for message in failures), failures
        assert any("Liveness probe failed" in message for message in failures), failures
        liveness = {"paused_pod": name, "ready_service_pods_during_failure": degraded,
                    "healthy_peer": peer, "recovered_pod": revived, "probe_failures": failures}
        assert revived["uid"] == scaled[0]["uid"]
        print("Readiness excluded the paused replica and liveness restarted it", flush=True)
        kube("delete", f"pod/{name}", "--timeout=60s")
        replacement = [probe(pod) for pod in wait_for(lambda: stage(3, without=name), "pod replacement")]
        assert len({entry["uid"] for entry in replacement} - {entry["uid"] for entry in scaled}) == 1
        print("Deployment controller replaced the deleted pod", flush=True)
    finally:
        kube("scale", "deployment/nvda", "--replicas=1")

    after = [probe(pod) for pod in wait_for(lambda: stage(1), "scale down to one")]
    assert all(entry["checks"]["model_sha256"] == before[0]["checks"]["model_sha256"]
               for entry in [*replacement, *after])
    report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "Offline Kubernetes laboratory run",
        "context": args.context,
        "namespace": namespace,
        "scale": {"initial": before, "expanded": scaled, "pod_replacement": replacement, "final": after},
        "probe_recovery": liveness,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"One ready replica after scale-down. Evidence saved in {output}.")


if __name__ == "__main__":
    main()
