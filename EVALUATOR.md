# Evaluator quickstart

**Rayyan Qamar Hashmi · 23I-0815**

The public repository includes source, tests, both DVC snapshots, real MLflow run exports and the frozen model. [API readiness](http://13.239.232.157:8000/ready) and [Grafana](http://13.239.232.157:3000/d/nvda-operations) are available for inspection. [Screenshots and underlying records](evidence/README.md) are grouped by requirement.

## Boot the published image offline

Use a clean checkout with Docker and Compose. The published image already contains the two datasets and the verified model. From a shell:

```sh
git clone https://github.com/bravocodes145/nvda-23I-0815.git
cd nvda-23I-0815
cp .env.example .env
chmod 600 .env
```

Set a unique local `GRAFANA_ADMIN_PASSWORD` in `.env`. Add `IMAGE_TAG=sha-01296d019c32d027a2b0a053efa45fff392784f9` to select the exact hosted runtime image. Keep `DATA_MODE=offline` and leave the replay and Slack values blank. Then run:

```sh
docker compose config --quiet
docker compose pull
docker compose up --no-build -d --wait
docker compose exec app python -m pytest -q
docker compose exec app python -m src.cli train
```

PowerShell uses `Copy-Item .env.example .env`. Restrict `.env` to your user on Windows. Use `http://localhost:8000/docs` for the API, `:3000/d/nvda-operations` for Grafana and `:5000` for MLflow. The latest prediction endpoint returns 404 until the first replay attempt. `docker compose down` retains volumes and their evidence. See the [clean evaluator run](evidence/evaluator-clean-run.txt) for the actual command results.

MLflow may warn about the missing Git executable inside the trained image. The command still logs the run and model artifact. The deployment commit and the original training lineage are recorded separately.

## Reproduce DVC and the model audit

In the same clone using Python 3.13:

```sh
python -m pip install -r requirements.txt
python -m dvc pull
python -m dvc status
python -m scripts.audit_model --output model-audit.json
IMAGE_TAG=local docker compose up --build -d
```

The packaged DVC remote provides both snapshots through Git over HTTPS. It requires no cloud credentials. The audit checks snapshot hashes, both seeded MLflow runs, the serving artifact and chronological probabilities. `python -m scripts.replay_demo` exercises the four-event HTTP fixture. `python -m pytest -q tests/test_restart_http.py` exercises actual process kills and idempotent recovery. On PowerShell, use `$env:IMAGE_TAG='local'` before rebuilding from source.

## Runtime credentials

During the scheduled replay, open the [instructor setup window](https://13-239-232-157.sslip.io/). Paste the public HTTPS Market API URL and enter the privately shared deployment setup key. The window discovers the NVDA session from the API and uses any saved bearer token. If the Market API requires a token and none is saved, it prompts for the instructor's token under **Replay token and session ID**. Use [Agent status](https://13-239-232-157.sslip.io/agent/status) to monitor the listener.

The setup window accepts the instructor's base URL, the `/v1` URL, or the `/v1/session` URL. AWS must be able to reach it over HTTPS. Once a replay is configured, connection changes require the deployment operator so the browser cannot interrupt an active session.

The [practice window](https://13-239-232-157.sslip.io/demo/) uses a separate app, volume and [demo API](https://13-239-232-157.sslip.io/demo-market/v1/session). Use the demo setup key, token and session ID supplied privately by the operator. All demo submissions and receipts are labeled `DEMO_ONLY`. The instructor window supports any public HTTPS host implementing the course's four replay endpoints. A data-only quote provider needs an adapter that also implements the session and submission endpoints.

The browser identifies the demo Market API URL and sends it to the practice deployment. **Verify connection** checks the credentials and session without starting replay.

To reproduce the setup service on the AWS host, configure `REPLAY_SETUP_ORIGIN` and the SHA-256 hash of a strong private access key as `REPLAY_SETUP_KEY_SHA256` in `/opt/nvda/replay-setup/setup.env` (mode `0600`). Then run `bash deploy/install-replay-setup.sh <operations-commit>` on the host. The installer reads the grading image from the existing deployment and publishes the window through Caddy on TCP 443.

| Evaluator task | Access needed |
|---|---|
| Clone, pull DVC or GHCR, inspect code, run offline tests and training | Public repository and registry. No credentials required. |
| Inspect live health, model readiness, metrics or Grafana dashboard | Public read-only endpoints. |
| Inspect the actual Slack alert messages | Join the invited Slack workspace. The redacted alert records and screenshots are also in the repository. |
| Repeat Slack delivery to a separate channel | Use your own approved Slack webhook in your local `.env`. |
| Perform official replay | Use the HTTPS setup window and the privately shared setup key. Supply the instructor's URL and the Market API bearer token if required. The session ID is discovered unless explicitly provided. |

`.env.example` contains only public defaults and placeholders. `.env` is ignored by Git and excluded from Docker build context. Put secrets directly in the local runtime environment or the designated host's restricted `.env` through its existing secure admin session. On the AWS host that file is mode `0600`. Only Alertmanager receives the Slack webhook and the app receives the replay token when configured. Keep credentials out of GitHub commits, issues, releases, comments, screenshots, logs and public Slack messages. Use `docker compose config --quiet` when validating a secret-bearing environment.

For live replay, preserve the submitted policy and inject only the instructor-issued configuration at runtime. The AWS operator uses Systems Manager and keeps MLflow, Prometheus and Alertmanager bound to loopback. Instructors can reproduce those tools on their own machine and inspect the exported artifacts without cloud administration access.

### Connect from the command line

Run from the repository with Python 3.10 or newer. The CLI needs no dependencies or AWS access. It prompts for the Market API URL and privately shared deployment setup key and discovers the session.

```sh
python scripts/connect_replay.py --check
python scripts/connect_replay.py
```

The first command verifies the setup during the authorized window. The second saves the connection and starts the listener. `--market-api-url` skips the URL prompt. If the provider requires a token, supply `MARKET_API_TOKEN` through the private environment. `--session-id` is an optional explicit session override. If you use a standalone download of [connect_replay.py](scripts/connect_replay.py), run it as `python connect_replay.py`.

For a non-grading check, run `python scripts/connect_replay.py --practice --check` and use the practice key and token.

## Release identity

- Running source and image tag `01296d019c32d027a2b0a053efa45fff392784f9`.
- Image digest `ghcr.io/bravocodes145/nvda-23i-0815@sha256:ba88312aa4224a824cb9a5ea5112e6c61956999b60cd8ab20511933a0f9bc572`.
- Serving artifact `nvda-707f20b8c975`. SHA-256 and tracking lineage are in [the model manifest](evidence/model_manifest.json).
- [Successful release workflow](https://github.com/bravocodes145/nvda-23I-0815/actions/runs/47498646967). The earlier clean-run artifact documents the preceding release. The [volume-skew replay](evidence/volume-skew-replay.json) documents the updated quality gate behavior.
