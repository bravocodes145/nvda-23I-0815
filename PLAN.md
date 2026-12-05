# Implementation plan

Rayyan Qamar Hashmi, 23I-0815. Teacher specification: NVDA Market Intelligence student pack v2.0, retrieved 2026-12-05.

1. Extract only NVDA from the supplied all_stocks_5yr.csv. Validate six OHLCV fields and version initial and expanded chronological snapshots with DVC and packaged cache.
2. Build causal features and a supervised probabilistic classifier. Evaluate chronologically against a causal historical-frequency baseline; log genuine initial and subsequent MLflow runs. Preserve immutable models, manifests and fallback.
3. Implement the event policy, strict API contracts, durable pending decisions/receipts, delayed labels, drift and performance checks, asynchronous retraining, fixed promotion gates and central evidence retry.
4. Test malformed data, leakage, identity, duplicates/restarts, deadlines, model promotion/rejection and offline network isolation using local fixtures.
5. Compose the API, MLflow, Prometheus, Grafana and Alertmanager with persistent storage. Provision an operational dashboard and configurable private Slack receiver.
6. Push incremental commits; run GitHub Actions tests/build/versioned GHCR publication. Deploy the verified frozen project to one AWS host in ap-southeast-2 and verify public health and monitoring. Keep hosting live at least seven days.
7. Export measured evidence, document decisions/commands/limitations and complete submission.json. Add the instructor's individualized exercise when supplied. Configure later replay credentials without source changes.

Scope: no customer UI, external market feed, paid LLM, Airflow or unrelated lab changes. Kubernetes is optional bonus; attempt only after mandatory behavior is demonstrated.

Acceptance requires executed evidence, not configuration files alone. Live replay and real Slack delivery cannot be claimed before credentials are supplied. No promise of full marks or forecasting skill.
