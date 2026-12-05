"""Generate the provisioned dashboard from its inspectable metric queries."""
import json
from pathlib import Path

queries = [
    ("Serving model ready", "nvda_model_ready", "stat"),
    ("Data quality", "nvda_data_quality_ok", "stat"),
    ("Drift / performance bias", "nvda_drift_detected", "stat"),
    ("Forecast coverage", "nvda_prediction_coverage", "stat"),
    ("Accepted decisions by status", "sum by (status) (nvda_predictions_total)", "timeseries"),
    ("Data validation failures", "nvda_data_validation_failures_total", "timeseries"),
    ("Submission failures", "nvda_submission_failures_total", "timeseries"),
    ("Retraining outcomes", "sum by (outcome) (nvda_model_retrains_total)", "timeseries"),
    ("Processing latency p95 (seconds)", "histogram_quantile(0.95, sum by (le) (rate(nvda_prediction_latency_seconds_bucket[5m])))", "timeseries"),
    ("Matured prediction Brier score", "nvda_matured_brier_score", "timeseries"),
    ("Central evidence pending", "nvda_evidence_pending", "timeseries"),
    ("API scrape health", 'up{job="nvda"}', "timeseries"),
]
panels = []
for i, (title, expr, kind) in enumerate(queries):
    panels.append({"id": i + 1, "title": title, "type": kind,
                   "gridPos": {"x": (i % 2) * 12, "y": (i // 2) * 7, "w": 12, "h": 7},
                   "datasource": {"type": "prometheus", "uid": "prometheus"},
                   "targets": [{"refId": "A", "expr": expr, "legendFormat": "{{status}}{{outcome}}"}],
                   "fieldConfig": {"defaults": {"decimals": 3}, "overrides": []},
                   "options": {"reduceOptions": {"calcs": ["lastNotNull"]}}})
dashboard = {"uid": "nvda-operations", "title": "NVDA Market Intelligence | 23I-0815",
             "schemaVersion": 39, "version": 1, "refresh": "15s", "timezone": "utc",
             "tags": ["nvda", "mlops"], "time": {"from": "now-1h", "to": "now"}, "panels": panels}
path = Path("monitoring/grafana/dashboards/nvda.json")
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(dashboard, indent=2) + "\n", encoding="utf-8")
