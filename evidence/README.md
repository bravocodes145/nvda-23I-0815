# Verification screenshots

The images show the live application, the published workflow, the restored tracking UI, or selected fields of the attached execution records. The raw records give timestamps, test names, hashes and receipt provenance for independent verification.

| What to inspect | Screenshot | Underlying evidence |
|---|---|---|
| Public FastAPI contract | [API](screenshots/01-live-api.png) | [Live OpenAPI documentation](http://13.239.232.157:8000/docs) and [readiness](http://13.239.232.157:8000/ready) |
| Grafana dashboard and Prometheus plots | [Grafana](screenshots/02-live-grafana.png) | [Live dashboard](http://13.239.232.157:3000/d/nvda-operations) and [deployment checks](deployment-verification.json) |
| Successful CI, tests, build and image publication | [GitHub Actions](screenshots/03-github-ci.png) | [Frozen runtime workflow](https://github.com/bravocodes145/nvda-23I-0815/actions/runs/47491685579) |
| Both DVC snapshots, model lineage, held-out metrics and leakage check | [Data and evaluation](screenshots/04-dvc-and-model.png) | [Independent model audit](model-audit.json), [initial DVC pointer](../data/initial.csv.dvc) and [expanded DVC pointer](../data/nvda.csv.dvc) |
| Both genuine development runs in restored MLflow UI | [MLflow runs](screenshots/05-mlflow-runs.png) | [Packaged tracking database](mlflow-seed/), [run exports](training_runs.json) and [served artifact hash verification](mlflow-artifact-verification.json) |
| Public clone, DVC pull, clean Compose startup, 44 tests and training | [Clean evaluator run](screenshots/06-evaluator-clean-run.png) | [Observed output](evaluator-clean-run.txt) and [full test result](audit-tests.xml) |
| Four local fixture events, deadlines, auth, idempotence and crash recovery | [Replay and restart](screenshots/07-replay-and-restart.png) | [Replay summary](local-http-demo.json), [raw fixture records and receipts](local-replay/) and [restart test](../tests/test_restart_http.py) |
| Genuine retraining, rejection, promotion, serving reload and rollback | [Model adaptation](screenshots/08-drift-training-and-fallback.png) | [Rejection trace](rejection-test/agent_events.jsonl), [train and reload](container-train-reload.json) and [rollback](container-rollback.json) |
| Validation failure, Slack delivery and alert recovery | [Slack delivery](screenshots/09-slack-alert-delivery.png) | [Monitoring drill](monitoring-drill.json), [Slack message excerpts](slack-message-proof.json) and [original delivery test](slack-delivery.json) |
| Kubernetes scaling, readiness, liveness and replacement | [Kubernetes proof](screenshots/10-kubernetes.png) | [Observed pod and Service states](kubernetes-verification.json) and [verification command](../k8s/verify.py) |
| Host health, readiness samples and extended retention | [AWS hosting](screenshots/11-uptime-and-secrets.png) | [Hosting audit](hosting-audit.json) and [host configuration](../deploy/host.json) |
| Initial plan, incremental commits, AI prompts and submission paths | [Engineering process](screenshots/12-process-and-submission.png) | [Plan](../PLAN.md), [decisions](../DECISIONS.md), [prompts](../prompts.jsonl) and [submission manifest](../submission.json) |
| Public tree and reachable Git history checked for credential patterns | [Secret scan](screenshots/13-git-secret-scan.png) | [Redacted scan result](secret-scan.json) and [runtime boundaries](hosting-audit.json) |
| Accepted counts, latency, drift and model lifecycle metrics | [Metrics exposition](screenshots/14-live-metrics.png) | [Live Prometheus text endpoint](http://13.239.232.157:8000/metrics) |
| Instructor Market API connection window | [Live setup window](screenshots/15-instructor-setup.png) | [HTTPS deployment](https://13-239-232-157.sslip.io/) and [setup tests](../deploy/test_replay_setup.py) |
| Practice Market API, separate from grading | [Practice setup](screenshots/16-market-api-practice.png) | [Observed replay results](market-demo-verification.json) and [fixture tests](../deploy/test_market_fixture.py) |
| Browser routing and command-line connection check | [Verified practice connection](screenshots/17-replay-connection-verified.png) | [Observed checks](replay-cli-verification.json) and [CLI instructions](../EVALUATOR.md#connect-from-the-command-line) |
| Volume skew retrains automatically and missing volume preserves the incumbent | [Volume skew and quality checks](screenshots/18-volume-skew-quality.png) | [Replay measurements and outcomes](volume-skew-replay.json), [HTTP fixture](../scripts/replay_demo.py) and [detection policy](../DECISIONS.md#drift-bias-and-adaptation) |

Fixture receipts are labeled as local test evidence. For exact model decisions and paths, follow the links to the raw records. The configured retention date is separate from the time already observed by readiness checks.
