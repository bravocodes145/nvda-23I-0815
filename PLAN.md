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

## Evolution and executed outcomes

- Teacher v2.0 replaced the old preparation rubric: NVDA probabilities and replay contracts, not the prior /records endpoint or an 80% accuracy target.
- Completed two DVC snapshots, genuine initial/subsequent MLflow runs, causal evaluation, immutable models, autonomous policy, central evidence outbox and operational dashboard.
- Runtime and CI failures were corrected from executed evidence: executor shutdown, null session-level evidence IDs, missing fresh-clone .env, container dataset path and missing-receipt recovery.
- The initial t3.small deployment suffered memory pressure. One MLflow worker and an 8 GiB m7i-flex.large replace that assumption; measured price remains within the authorized credit.
- Local HTTP replay demonstrated invalid-data abstention, correction handling, final settlement and automatic promotion. A real degraded candidate was rejected while the incumbent hash remained unchanged.
- Actual Alertmanager-to-Slack delivery succeeded with zero notification failures. Public API, Grafana, metrics, all dashboard queries and configuration checks passed. Container tests passed; actual container training, serving reload and rollback were verified. MLflow artifact download matches the serving SHA-256.
- A five-minute host readiness log supports the requested week of hosting. No future uptime is claimed from a startup check. The unavailable local Kubernetes cluster prevents claiming its optional bonus.
- Outstanding external inputs: instructor's individualized exercise and later replay URL/token/session. Keep source and thresholds frozen for replay; update only connection configuration and autonomous runtime state.
