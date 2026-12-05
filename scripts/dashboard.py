"""Generate the provisioned dashboard from the student API's existing metrics."""
import json
from pathlib import Path

INSPECTION = "https://13-239-232-157.sslip.io"
SOURCE = {"type": "prometheus", "uid": "prometheus"}
NO_VALUE = "No samples"
PROCESSED_EVENT = ' and on(job, instance) (nvda_prediction_latency_seconds_count{job="nvda"} > 0)'


def link(title, url, tooltip):
    return {"type": "link", "title": title, "url": url, "tooltip": tooltip, "targetBlank": True}


def panel(panel_id, title, expression, description, position, *, labels=None, unit=None, legend="", no_value=NO_VALUE):
    x, y, w, h = position
    defaults = {"noValue": no_value}
    if unit:
        defaults["unit"] = unit
    if labels:
        off, on = labels
        defaults["mappings"] = [{"type": "value", "options": {
            "0": {"text": off[0], "color": off[1]}, "1": {"text": on[0], "color": on[1]}
        }}]
    return {"id": panel_id, "title": title, "description": description,
            "type": "stat" if labels else "timeseries", "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "datasource": SOURCE, "targets": [{"refId": "A", "expr": expression,
                                                "legendFormat": legend, "instant": bool(labels),
                                                "range": not labels}],
            "fieldConfig": {"defaults": defaults, "overrides": []},
            "options": {"colorMode": "value", "graphMode": "none", "textMode": "value",
                        "reduceOptions": {"calcs": ["lastNotNull"]}} if labels else {}}


panels = [
    panel(12, "API scrape", 'up{job="nvda"}',
          "Prometheus scrapes the student app's GET /metrics. Use Health and Agent status to inspect the deployment.",
          (0, 0, 6, 4), labels=(("Down", "red"), ("Up", "green"))),
    panel(1, "Serving model", 'nvda_model_ready{job="nvda"}',
          "Model readiness. GET /ready provides the active model version.", (6, 0, 6, 4),
          labels=(("Unavailable", "red"), ("Ready", "green"))),
    panel(2, "Snapshot validation", 'nvda_data_quality_ok{job="nvda"}' + PROCESSED_EVENT,
          "The agent validates the instructor's GET /v1/bars snapshot. Missing or invalid OHLCV is a data-quality failure.",
          (12, 0, 6, 4), labels=(("Invalid data", "red"), ("Healthy", "green")), no_value="Awaiting first snapshot"),
    panel(3, "Drift and performance bias", 'nvda_drift_detected{job="nvda"}' + PROCESSED_EVENT,
          "Current actionable drift or performance bias. This check uses validated data.",
          (18, 0, 6, 4), labels=(("None reported", "green"), ("Detected", "orange")), no_value="Awaiting first snapshot"),
    panel(5, "Accepted predictions and abstentions", 'sum by (status) (nvda_predictions_total{job="nvda"})',
          "Counts decisions accepted by the instructor's POST /v1/predictions. The latest-prediction endpoint shows the last attempt and can return 404 before the first decision.",
          (0, 4, 12, 7), unit="short", legend="{{status}}"),
    panel(7, "Prediction submission failures", 'nvda_submission_failures_total{job="nvda"}',
          "Counts failed attempts to submit to the instructor's POST /v1/predictions.",
          (12, 4, 12, 7), unit="short", legend="Failed attempts"),
    panel(6, "Data validation failures", 'nvda_data_validation_failures_total{job="nvda"}',
          "Counts rejected snapshots. The instructor's GET /v1/session supplies the event and next trading date, and GET /v1/bars supplies the authoritative visible OHLCV.",
          (0, 11, 12, 7), unit="short", legend="Rejected snapshots"),
    panel(8, "Automatic retraining outcomes", 'sum by (outcome) (nvda_model_retrains_total{job="nvda"})',
          "Separates promoted, rejected and failed runs. Pending training is outside these completed outcome counts.",
          (12, 11, 12, 7), unit="short", legend="{{outcome}}"),
    panel(9, "Processing latency p95", 'histogram_quantile(0.95, sum by (le) (rate(nvda_prediction_latency_seconds_bucket{job="nvda"}[5m]))) '
          'and (sum(rate(nvda_prediction_latency_seconds_count{job="nvda"}[5m])) > 0)',
          "Event processing duration excluding polling. The histogram has no percentile until there are observations in the last five minutes.",
          (0, 18, 12, 7), unit="s", legend="p95", no_value="No events in the last 5 minutes"),
    panel(11, "Central evidence pending", 'nvda_evidence_pending{job="nvda"}',
          "Agent records waiting for a receipt from the instructor's POST /v1/agent-events.",
          (12, 18, 12, 7), unit="short", legend="Awaiting receipt"),
    panel(4, "Forecast coverage", 'nvda_prediction_coverage{job="nvda"} and on(job, instance) '
          '(sum by (job, instance) (nvda_predictions_total{job="nvda"}) > 0)',
          "Predicted share of accepted decisions. Coverage is available after the first decision is accepted.",
          (0, 25, 12, 7), unit="percentunit", legend="Coverage", no_value="No accepted decisions"),
    panel(10, "Matured forecast Brier score", 'nvda_matured_brier_score{job="nvda"} and on(job, instance) '
          '(nvda_predictions_total{job="nvda",status="PREDICTED"} > 0)',
          "Brier score for forecasts whose outcomes have arrived. The gauge starts at zero until the first outcome matures.",
          (12, 25, 12, 7), legend="Brier score", no_value="No accepted forecasts"),
]
dashboard = {
    "uid": "nvda-operations", "title": "NVDA Market Intelligence | 23I-0815",
    "description": "Instructor replay monitoring. The application reads the instructor's session and OHLCV endpoints "
                   "and sends decisions and evidence. Grafana reads Prometheus metrics from the student deployment.",
    "schemaVersion": 39, "version": 2, "refresh": "15s", "timezone": "utc",
    "tags": ["nvda", "mlops"], "time": {"from": "now-1h", "to": "now"}, "panels": panels,
    "links": [
        link("Agent status", INSPECTION + "/agent/status", "Last event, action, model, drift and receipt"),
        link("Latest prediction", INSPECTION + "/prediction/latest", "Last attempted decision"),
        link("Readiness", INSPECTION + "/ready", "Serving model and dependency readiness"),
        link("Health", INSPECTION + "/health", "Student process health"),
        link("Raw metrics", INSPECTION + "/metrics", "Student Prometheus metrics endpoint"),
        link("Instructor API contract", "https://github.com/hammadmajeed/mlops_fall_26_open_lab#shared-integration-contract-v1",
             "Instructor session, bars, prediction and evidence endpoints"),
    ],
}
path = Path("monitoring/grafana/dashboards/nvda.json")
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(dashboard, indent=2) + "\n", encoding="utf-8", newline="\n")
