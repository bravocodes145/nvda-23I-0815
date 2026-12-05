# Instructor verification

The audit uses the instructor's [student pack v2.0](https://github.com/hammadmajeed/mlops_fall_26_open_lab/tree/0bf671aa1baf45462680d611899cf468232abb0f) and starts at submission commit `935d902`. The service is assessed as one replay listener with a separate, read-only inspection API surface. The table records evidence, not awarded marks.

| Instructor rubric | Marks | Baseline evidence and status | Independent acceptance check |
|---|---:|---|---|
| Plan, decisions, iteration, individual exercise | 3 + 3 + 2 + 2 | PASS for plan, decisions and commits. Exercise deferred by student. | `git log --oneline`, `PLAN.md`, `DECISIONS.md`. Exercise NOT YET ASSESSABLE here. |
| Ingestion, validation, reproducible data | 3 + 4 + 3 | PARTIAL. Previous runs restored both versions. Audit large numeric values, malformed snapshots and independent hashes. | Fresh `dvc pull`, compare SHA-256 and replay corrections. |
| Chronological design, model evaluation, graded replay | 5 + 4 + 6 | PASS for the existing held-out development evaluation. Official replay NOT YET ASSESSABLE. | Recompute metrics independently, perturb future bars and compare with causal baseline. |
| MLflow lineage, reload, gate/rollback | 4 + 3 + 3 | PARTIAL. Two genuine tracked runs, artifact download and rollback verified. A crash between retraining start and completion can strand the request. | Artifact hashes, blocked and resumed training, rejection and real promotion tests. |
| Compose/persistence, CI/build, registry, configuration | 6 + 5 + 2 + 2 | PASS on prior AWS deployment. Recheck current release from a fresh checkout. | Image by commit SHA, `docker compose ps`, exposed endpoints and matching serving hash. |
| Agent actions, submissions, central evidence | 6 + 5 + 4 | FAIL on the identified crash window between remote acceptance and local receipt. Evidence POSTs also share the polling thread. | An independent local server accepts then withholds a response. Kill and restart the actual app, verify stable payloads and one accepted decision. Stall evidence while releasing the next OPEN event. |
| Metrics/dashboard, Slack, drift and adaptation | 4 + 3 + 4 + 4 | PARTIAL. Prior Slack delivery and promotion/rejection are measured. Distinct drift alerts and runtime failure cases require checks. | Full isolated metric-to-Slack path, sustained drift, newly affected features, matured bias and retry after failed training. |
| Executable tests, passing fresh build | 4 + 1 | PASS for 29 prior tests. Add checks for reproduced gaps. | Run against a clean checkout and identical released image. |
| Prompt decomposition, constraints, debugging, verification, reflection | 1 + 1 + 1 + 1 + 1 | PASS for prior prompt log and decisions. Record audit corrections and outcomes. | `prompts.jsonl`, `DECISIONS.md` and Git history. |
| Optional Kubernetes deployment and scaling | 3 + 2 | FAIL at baseline. | Healthy pods with readiness/liveness probes, service response, actual scaling and pod replacement. |

The existing packet provided evidence for most of the 92 marks assessable before the deferred exercise and official replay. The audit prioritizes exactly-once receipt recovery, prediction deadlines, and drift recovery because they affect both the implementation and official replay coverage. Public Git, DVC and the registry must remain independently accessible.
