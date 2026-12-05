# NVDA Market Intelligence

**Rayyan Qamar Hashmi · 23I-0815**

**Submission SHA** [`12d0c8d47eb728f0fbaaf8ad3767a4238b3d9bdf`](https://github.com/bravocodes145/nvda-23I-0815/commit/12d0c8d47eb728f0fbaaf8ad3767a4238b3d9bdf)

An unattended daily NVDA direction service: causal supervised probabilities, durable replay submissions, delayed-outcome monitoring, drift-triggered retraining and gated model promotion.

The AWS deployment offers [API readiness](https://13-239-232-157.sslip.io/ready), [API documentation](https://13-239-232-157.sslip.io/docs), and a [live Grafana dashboard](http://13.239.232.157:3000/d/nvda-operations). Use [Agent status](https://13-239-232-157.sslip.io/agent/status) to see the current replay state, model version, and latest receipt.

Start with the [evaluator quickstart](EVALUATOR.md) for credential-free reproduction, [challenge.md](challenge.md) for the engineering decisions, and the [screenshot index](evidence/README.md) for each tested requirement. The operational image and serving model are pinned in the evaluator guide.

For official replay, follow the [instructor's v1 contract](https://github.com/hammadmajeed/mlops_fall_26_open_lab#shared-integration-contract-v1) and the connection steps below. The deployment uses the published app image and its persistent model volume. [Release identity and image digest](EVALUATOR.md#release-identity)

## Run from a fresh clone

Requires Git, Docker Compose and Python 3.13 for DVC retrieval. No instructor credentials are required in offline mode.

```sh
git clone https://github.com/bravocodes145/nvda-23I-0815.git
cd nvda-23I-0815
python -m pip install dvc==3.67.1
python -m dvc pull
python -m dvc status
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

Grafana permits read-only anonymous inspection. Administration uses `admin` and the private environment password. Monitoring ports bind to host loopback by default. Set `GRAFANA_BIND=0.0.0.0` only when publishing the viewer dashboard. API host port defaults to 8000. A 404 at `/prediction/latest` before the first attempted decision is expected.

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
python -m pytest -q deploy/test_replay_setup.py deploy/test_market_fixture.py
python -m scripts.replay_demo
python scripts/verify.py
```

The model audit independently restores lineage, checks the two model hashes and MLflow runs, replicates historical scores, and compares two models on earlier walk-forward folds. The restart test kills the real server while a separate loopback fixture withholds accepted responses. The replay demo exercises abstention, repair, retraining and an accepted prediction from the promoted model. [AUDIT.md](AUDIT.md) maps the instructor criteria to commands and evidence.

Run the replay demo in a disposable checkout because it exports new fixture evidence. To keep the deployment verifier's output separate, use `python scripts/verify.py --output local-verification.json`.

### Verification on 5 December 2026

| Check | Observed result |
|---|---|
| Native tests | 59 passed, including the app, restart, setup CLI, and Market API fixture tests. |
| Clean Linux checkout | Both DVC snapshots restored without credentials. All five Compose services started, 46 app tests passed inside the published image, and offline training logged a real MLflow run that passed the gate. |
| Isolated HTTP replay | Four accepted decisions, 28 evidence receipts, zero deadline misses, zero conflicting submissions, and one model promotion. |
| Live host | All 18 deployment checks passed, including 12 Grafana panel queries. Prometheus and Alertmanager configurations validated. The app was ready and awaiting official replay. |
| Public inspection | Nine routes checked, including the expected 404 before the first prediction. All six required metrics and both setup authorization paths verified. |
| Kubernetes bonus | A fresh kind cluster passed scaling from one to three replicas, readiness exclusion, liveness restart, deleted-pod replacement, and scaling back to one. |

The Slack drill evidence records earlier authorized delivery. This verification checked the live Alertmanager configuration and readiness.

## Connect the instructor's Market API

1. At the scheduled replay, open the [HTTPS instructor setup window](https://13-239-232-157.sslip.io/). Paste the instructor's Market API URL and enter the privately shared deployment setup key.
2. The URL is the only required Market API setting. The listener uses roll number `23I-0815` and discovers the NVDA session. Leave **Replay token and session ID** blank unless the provider requires a token or you want to confirm a specific session.
3. Use **Verify connection** to check the API and discover the session. Then use **Connect and start replay**. The listener fetches and submits each eligible event automatically. Follow progress through [Agent status](https://13-239-232-157.sslip.io/agent/status) or [Grafana](http://13.239.232.157:3000/d/nvda-operations).

From a repository checkout, the instructor can use Python 3.10 or newer without AWS access. The terminal prompts for the Market API URL and the deployment setup key. Set `MARKET_API_TOKEN` in the private environment only if the provider requires a bearer token.

```sh
python scripts/connect_replay.py --check
python scripts/connect_replay.py
```

The first command verifies the connection. The second saves the settings and starts replay. Use `--practice` with the separate practice credentials to target the [practice deployment](https://13-239-232-157.sslip.io/demo/). Practice receipts are labeled `DEMO_ONLY`. The practice window hosts a single session; use `python -m scripts.replay_demo` to repeat a complete test locally.

### Direct Compose configuration

Set the instructor-provided URL in `.env` and select replay mode if you copied the offline example.

```dotenv
DATA_MODE=replay
MARKET_API_URL=https://instructor-supplied-base-url
```

Then run `docker compose up --build -d`. The base URL, `/v1` and `/v1/session` are accepted. `ROLL_NO`, `MARKET_API_TOKEN` and `SESSION_ID` can be omitted or blank. If `DATA_MODE` is unset, supplying a URL selects replay. An explicit `DATA_MODE=offline` continues to use the bundled data only. Replay makes autonomous model and data updates using the frozen quality and drift policy.

| Instructor endpoint | How the listener uses it |
|---|---|
| `GET /v1/session` | Reads the session, phase, event, visible cutoff, next trading date, deadline, and polling interval. |
| `GET /v1/bars?limit=750` | Fetches the authoritative OHLCV snapshot through the visible cutoff, including historical bars and corrections. |
| `POST /v1/predictions` | Sends one durable forecast or abstention per event and records the accepted receipt. |
| `POST /v1/agent-events` | Delivers lifecycle evidence through a separate outbox and records its receipts. |

The application uses the instructor's base URL for every replay request. It uses the next trading date returned by the instructor and derives outcomes once the target session closes. The student endpoints in the service table are for inspection.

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

The listener waits for an OPEN event before attempting a new decision. In CLOSED it can recover a receipt for a decision already attempted. In FINISHED it settles outcomes from the final snapshot and delivers outstanding evidence until the separate cutoff.

One API process owns polling and decision state. It saves an immutable payload before each first POST, retries the exact payload and counts acceptance only after a central receipt. Receipts and pending decisions survive restarts. Recent volume, volatility, and other signals are compared with the current model's training reference. Volume skew itself has an explicit statistical check. A new actionable signal queues asynchronous training. The training gate uses chronological labels and promotes a verified candidate automatically.

A snapshot with missing or invalid values is archived and produces an explicit abstention and quality alert. Training and promotion pause during the quality failure, and valid data can resume the queued work. Failed or rejected candidates preserve the incumbent. Hash verification rejects corrupted artifacts, and the previous manifest provides startup fallback. Development rollback uses `docker compose exec app python -m src.cli rollback`. [Detection and quality criteria](DECISIONS.md#drift-bias-and-adaptation) · [Skew and missing-volume replay](evidence/volume-skew-replay.json)

Named volumes retain application evidence, MLflow database/artifacts, Prometheus, Grafana and Alertmanager state. `docker compose down` preserves them. **Do not use `down -v`** when preserving evidence. Docker restart policies restore containers after a host reboot.

## Monitoring and Slack

Prometheus scrapes the student app's `GET /metrics`. [Grafana](http://13.239.232.157:3000/d/nvda-operations) shows all six metrics required by the teacher:

| Metric | Interpretation |
|---|---|
| `nvda_predictions_total` | Accepted decisions split into predictions and abstentions. |
| `nvda_data_validation_failures_total` | Rejected snapshots. |
| `nvda_drift_detected` | Current actionable drift or performance-bias flag. |
| `nvda_model_retrains_total` | Completed retraining runs by promotion, rejection, or failure. |
| `nvda_prediction_latency_seconds` | Processing duration excluding polling, shown as p95. |
| `nvda_submission_failures_total` | Failed prediction-submission attempts. |

Before replay, counters start at zero. Snapshot validation and drift show **Awaiting first snapshot**, and latency needs event observations. Scrape health and model readiness can be verified immediately. The panel also links to the student inspection endpoints and the instructor's API contract.

Alerts cover bad data, drift/bias, submission failures, missing model and API downtime. Save `SLACK_WEBHOOK_URL` privately in `.env`, then `docker compose up -d --force-recreate alertmanager`. The webhook is written into a private container file for Alertmanager's `api_url_file`; it is never part of source or dashboard configuration. With no webhook the receiver is explicitly pending. Actual authorized Slack delivery passed on 2026-12-05: one successful Slack notification, zero notification failures. Redacted evidence is in `evidence/slack-delivery.json`.

Read-only operational verification: `python scripts/verify.py`. Save redacted evidence of actual Slack delivery; a local test receipt does not establish Slack or instructor acceptance.

## Model, provenance and evidence

The fixed family is standardized regularized logistic regression with conservative probability shrinkage. The expanded run's untouched chronological tail (126 forecasts) measured accuracy **0.5714**, balanced accuracy **0.5000**, Brier **0.2447**, baseline Brier **0.2495**, coverage **1.0**. These are development measurements before the accepted model is refit on currently available labeled data. No 80% accuracy claim is made; the current rubric prescribes no such minimum.

See `PLAN.md` for incremental work, `DECISIONS.md` for policy justification and risks, `data/source.json` for extraction hashes, `.dvc/` and `data/*.dvc` for retrievable snapshots, and `evidence/model_manifest.json` for the serving artifact's version/hash/cutoff/MLflow run. `evidence/training_runs.json`, `evidence/promotion_record.json` and the portable MLflow seed retain both genuine runs and their metrics/artifacts. The live tracking server seeds those original run IDs only on a new volume.

The isolated HTTP demo accepted four decisions and forecast all three valid events. Valid volume skew queued training, a missing volume caused abstention without triggering drift, and a later forecast used the promoted model. The demo delivered 28 evidence records with zero deadline failures and zero conflicting submissions. A separate automated test kills the real app during receipt delivery and verifies recovery. See [AUDIT.md](AUDIT.md) for the instructor evidence matrix and [the screenshot index](evidence/README.md) for records of the live dashboard, Slack drill, model checks, and Kubernetes bonus.

Runtime `/evidence` contains immutable `snapshots/`, `models/`, `predictions.jsonl`, `agent_events.jsonl`, `agent_receipts.jsonl`, durable `state-*.json`, `visible_bars.json` and matured performance metrics. Copy it for evaluation with `docker compose cp app:/evidence ./collected-evidence` while retaining the volume. Never publish private environment files. Synthetic development receipts are identified separately; only instructor receipts establish central collection.

GitHub Actions runs tests, restores DVC data, validates Compose, builds and publishes `ghcr.io/bravocodes145/nvda-23i-0815:sha-<full-commit-sha>` using its scoped GITHUB_TOKEN. Each image is tied to a source commit. Submit the repository URL and final SHA separately as instructed; a commit cannot contain its own SHA. `submission.json` maps all required artifacts.

## Remaining instructor inputs and limitations

The individualized instructor prompt is pending. [challenge.md](challenge.md) documents the implemented decisions and verification. Official predictions and receipts await the instructor's replay URL and scheduled events. Forecasts express uncertainty, and unsafe data can lead to an abstention.

The deployment uses one host and one replay worker. The retention window extends through 20 December 2026 at 05:00 PKT (00:00 UTC). The instance and encrypted volume carry that date, and EC2 protection against accidental API termination is enabled. A systemd timer records readiness every five minutes to `/opt/nvda/uptime.jsonl`, and Docker restart policies restore the stack after reboot. Incremental compute for 14 days is about USD 40.22 before storage and public IPv4. The host has no automatic shutdown schedule.

## Kubernetes bonus

To reproduce on a disposable kind cluster with `kubectl` and Python installed, run `kind create cluster --name nvda-bonus` followed by `python k8s/verify.py --context kind-nvda-bonus`. The manifest pins the verified image and defines startup, readiness and liveness probes. The executable test scales from one replica to three, excludes an unhealthy pod from the Service, observes liveness restart, replaces a deleted pod and scales back to one. Every probed pod serves the same model hash. [Kubernetes evidence](evidence/kubernetes-verification.json).

Kubernetes runs the inspection API in offline mode with per-pod scratch state seeded from the immutable image. Official replay uses the single Compose agent with persistent evidence and one writer for predictions and model promotions.
