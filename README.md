# NVDA Market Intelligence

**Rayyan Qamar Hashmi · 23I-0815**

An unattended daily NVDA direction service: causal supervised probabilities, durable replay submissions, delayed-outcome monitoring, drift-triggered retraining and gated model promotion.

AWS deployment: [API health](http://13.239.232.157:8000/health), [API documentation](http://13.239.232.157:8000/docs), [live Grafana dashboard](http://13.239.232.157:3000/d/nvda-operations). Host details and minimum retention date are in `deploy/host.json`.

Start with the [evaluator quickstart](EVALUATOR.md) for credential-free reproduction and the [screenshot index](evidence/README.md) for each tested requirement. The operational image and serving model are pinned in the evaluator guide.

At the scheduled replay, the instructor can connect their Market API through the [HTTPS setup window](https://13-239-232-157.sslip.io/). Use the privately shared setup key.

## Run from a fresh clone

Requires Git, Docker Compose and Python 3.13 for DVC retrieval. No instructor credentials are required in offline mode.

```sh
git clone https://github.com/bravocodes145/nvda-23I-0815.git
cd nvda-23I-0815
python -m pip install dvc==3.67.1
python -m dvc pull
cp .env.example .env
# Set a private GRAFANA_ADMIN_PASSWORD in .env.
docker compose up --build -d
docker compose ps
```

PowerShell uses `Copy-Item .env.example .env` instead of `cp`. The packaged DVC remote contains both training snapshots; no data-storage credentials or original multi-stock CSV are needed. A trained, hash-verified model and two genuine MLflow runs ship with the project.

| Service | Local address |
|---|---|
| API / OpenAPI | http://localhost:8000/docs |
| Health / readiness | http://localhost:8000/health · http://localhost:8000/ready |
| Latest attempted envelope | http://localhost:8000/prediction/latest |
| Agent state | http://localhost:8000/agent/status |
| Metrics | http://localhost:8000/metrics |
| Grafana dashboard | http://localhost:3000/d/nvda-operations |
| Prometheus / Alertmanager | http://localhost:9090 · http://localhost:9093 |
| MLflow | http://localhost:5000 |

Grafana permits read-only anonymous inspection. Administration uses `admin` and the private environment password. Monitoring ports bind to host loopback by default. Set `GRAFANA_BIND=0.0.0.0` only when publishing the viewer dashboard. API host port defaults to 8000. A 404 at `/prediction/latest` before the first replay submission is expected.

## Test and train

Single commands inside the deployed image:

```sh
docker compose exec app python -m pytest -q
docker compose exec app python -m src.cli train
```

The offline train command reproduces the fixed chronological protocol from `/data/nvda.csv` and promotes only if its baseline gate passes. It does not claim another independent evaluation of already used data. Replay training instead uses only `/evidence/visible_bars.json` and requires at least 30 new matured labels after the incumbent cutoff for an honest comparison. A blocked replay attempt is reported rather than bypassing the gate. The autonomous agent resumes blocked requests when safe new data arrives. CLI retraining is for development; no manual intervention is needed during graded replay.

For native development: `python -m pip install -r requirements.txt`, then `python -m pytest -q`. `python -m src.cli bootstrap` recreates the two initial chronological experiments. Application and tracking state are separate from source.

Evaluator commands from a fresh checkout after `python -m dvc pull`:

```sh
python -m scripts.audit_model --output model-audit.json
python -m pytest -q tests/test_restart_http.py
python -m scripts.replay_demo
python scripts/verify.py
```

The model audit independently restores lineage, checks the two model hashes and MLflow runs, replicates historical scores, and compares two models on earlier walk-forward folds. The restart test kills the real server while a separate loopback fixture withholds accepted responses. The replay demo exercises abstention, repair, retraining and an accepted prediction from the promoted model. [AUDIT.md](AUDIT.md) maps the instructor criteria to commands and evidence.

## Replay configuration

Save the instructor's details privately in `.env`:

```dotenv
ROLL_NO=23I-0815
DATA_MODE=replay
MARKET_API_URL=https://instructor-supplied-base-url
MARKET_API_TOKEN=private-individual-token
SESSION_ID=instructor-supplied-session
```

Then run the same `docker compose up --build -d`. The listener starts automatically, polls authenticated `/v1/session`, fetches authoritative `/v1/bars`, submits to `/v1/predictions` and delivers operational evidence to `/v1/agent-events`. It makes no external market-data requests. URL has no `/v1` suffix. All dates/target dates come from the instructor. Source and quality thresholds must be frozen before replay; only connection configuration and autonomous runtime state change afterward.

`POLL_SECONDS` is a positive fallback; the server's `poll_seconds` takes precedence. `BARS_LIMIT` is 1–1500, default 750. `EVIDENCE_PATH` is the persistent container directory. All required variables and optional host-port settings are listed in `.env.example`. Drift settings are frozen constants in `src/model.py`; change them only before submission freeze and document the reason in `DECISIONS.md`.

## Architecture and recovery

```text
CSV / authenticated visible bars
             |
       validate + archive
             |
    causal features + drift policy -----> asynchronous training --> quality gate
             |                                                   | pass / fail
     hash-verified serving model <----- atomic promotion <--------+ / retain incumbent
             |
 durable envelope --> central prediction receipt --> delayed labels
             |
 local JSONL + durable central evidence outbox

API /metrics --> Prometheus --> Grafana
                     |
                Alertmanager --> private Slack webhook
```

State strings are OFFLINE, WAITING, OPEN, CLOSED, FINISHED, COMPLETE, AUTH_ERROR, CONFIG_ERROR and API_UNAVAILABLE. Actions use the instructor's FETCH, VALIDATE, DRIFT_CHECK, RETRAIN_REQUESTED, TRAIN, QUALITY_CHECK, PROMOTE, REJECT, PREDICT, SUBMIT, ABSTAIN and ERROR enum.

One API process owns polling and decision state. It saves an immutable payload before each first POST, retries the exact payload and counts acceptance only after a central receipt. Receipts and pending decisions survive restarts. Invalid snapshots are preserved and produce explicit abstentions. Candidate training never blocks polling. Rejected/failed candidates retain the serving model. Hash verification rejects corrupted artifacts; the previous manifest provides startup fallback. The model reloads automatically after a verified manifest change. Development rollback: `docker compose exec app python -m src.cli rollback`.

Named volumes retain application evidence, MLflow database/artifacts, Prometheus, Grafana and Alertmanager state. `docker compose down` preserves them. **Do not use `down -v`** when preserving evidence. Docker restart policies restore containers after a host reboot.

## Monitoring and Slack

The provisioned dashboard covers accepted decisions, validation failures, drift, coverage, latency, submission failures, matured Brier, retraining outcomes, model availability and the evidence backlog. Required metric names are exposed before any event. Counters for accepted decisions, validation/submission failures and retraining outcomes are restored from durable application state.

Alerts cover bad data, drift/bias, submission failures, missing model and API downtime. Save `SLACK_WEBHOOK_URL` privately in `.env`, then `docker compose up -d --force-recreate alertmanager`. The webhook is written into a private container file for Alertmanager's `api_url_file`; it is never part of source or dashboard configuration. With no webhook the receiver is explicitly pending. Actual authorized Slack delivery passed on 2026-12-05: one successful Slack notification, zero notification failures. Redacted evidence is in `evidence/slack-delivery.json`.

Read-only operational verification: `python scripts/verify.py`. Save redacted evidence of actual Slack delivery; a local test receipt does not establish Slack or instructor acceptance.

## Model, provenance and evidence

The fixed family is standardized regularized logistic regression with conservative probability shrinkage. The expanded run's untouched chronological tail (126 forecasts) measured accuracy **0.5714**, balanced accuracy **0.5000**, Brier **0.2447**, baseline Brier **0.2495**, coverage **1.0**. These are development measurements before the accepted model is refit on currently available labeled data. No 80% accuracy claim is made; the current rubric prescribes no such minimum.

See `PLAN.md` for incremental work, `DECISIONS.md` for policy justification and risks, `data/source.json` for extraction hashes, `.dvc/` and `data/*.dvc` for retrievable snapshots, and `evidence/model_manifest.json` for the serving artifact's version/hash/cutoff/MLflow run. `evidence/training_runs.json`, `evidence/promotion_record.json` and the portable MLflow seed retain both genuine runs and their metrics/artifacts. The live tracking server seeds those original run IDs only on a new volume.

The audit suite passed **44 tests**, including a real process kill before prediction and evidence receipt delivery. The isolated HTTP demo accepted four decisions, forecast all three valid events, and accepted a later forecast from the promoted model. It delivered 28 evidence records with zero deadline failures and zero conflicting submissions. The monitoring drill verified live Slack delivery and alert recovery from an application validation failure. See [AUDIT.md](AUDIT.md) for the complete evidence matrix, including 18 deployment/query checks and actual container training, reload and rollback.

Runtime `/evidence` contains immutable `snapshots/`, `models/`, `predictions.jsonl`, `agent_events.jsonl`, `agent_receipts.jsonl`, durable `state-*.json`, `visible_bars.json` and matured performance metrics. Copy it for evaluation with `docker compose cp app:/evidence ./collected-evidence` while retaining the volume. Never publish private environment files. Synthetic development receipts are identified separately; only instructor receipts establish central collection.

GitHub Actions runs tests, restores DVC data, validates Compose, builds and publishes `ghcr.io/bravocodes145/nvda-23i-0815:sha-<full-commit-sha>` using its scoped GITHUB_TOKEN. Each image is tied to a source commit. Submit the repository URL and final SHA separately as instructed; a commit cannot contain its own SHA. `submission.json` maps all required artifacts.

## Remaining instructor inputs and limitations

The individualized exercise remains pending in `challenge.md`. Live replay and instructor evidence receipts need the later URL, token and session. Private replay outcomes and forecasting marks cannot be promised. The service expresses uncertainty and may abstain on unsafe data; it is not an investment recommendation and offers no guaranteed returns.

The deployment uses one host and one replay worker. The retention window extends through 20 December 2026 at 05:00 PKT (00:00 UTC). The instance and encrypted volume carry that date, and EC2 protection against accidental API termination is enabled. A systemd timer records readiness every five minutes to `/opt/nvda/uptime.jsonl`, and Docker restart policies restore the stack after reboot. Incremental compute for 14 days is about USD 40.22 before storage and public IPv4. The host has no automatic shutdown schedule.

## Kubernetes bonus

To reproduce on a disposable kind cluster with `kubectl` and Python installed, run `kind create cluster --name nvda-bonus` followed by `python k8s/verify.py --context kind-nvda-bonus`. The manifest pins the verified image and defines startup, readiness and liveness probes. The executable test scales from one replica to three, excludes an unhealthy pod from the Service, observes liveness restart, replaces a deleted pod and scales back to one. Every probed pod serves the same model hash. [Kubernetes evidence](evidence/kubernetes-verification.json).

Kubernetes runs the inspection API in offline mode with per-pod scratch state seeded from the immutable image. Official replay uses the single Compose agent with persistent evidence and one writer for predictions and model promotions.
