# Engineering challenge and decision rationale

The individualized instructor prompt is pending. This record documents the project's engineering decisions and the checks an evaluator can reproduce. The full policy and measurements are in [DECISIONS.md](DECISIONS.md).

## Replay that starts from a URL

The instructor confirmed that the Market API can accept requests without a token or supplied session ID. Using an empty session ID in persistent state would mix activity from different replays. The app defaults to the registered roll number `23I-0815` and discovers the session with `GET /v1/session` before opening its session-specific state. It sends a bearer header only when a token is configured. The deployment setup key authorizes changes to the public AWS instance and is separate from the Market API. Browser and CLI setup validate the URL and session before activation. The CLI allows a non-mutating connection check.

Reproduce with `python -m pytest -q tests/test_system.py -k anonymous` and `python -m pytest -q deploy/test_replay_setup.py`. These checks cover URL-only discovery, a request without an `Authorization` header, optional JSON `null` fields, and setup authorization. The [evaluator guide](EVALUATOR.md) gives the browser, CLI and direct Compose steps.

## Distinguishing drift from broken data

The pipeline validates the visible OHLCV snapshot before calculating drift. Missing closes, duplicate dates and invalid OHLC produce a recorded abstention and pause training. This keeps corrupted records out of both drift measurements and the incumbent model. A valid but unusually skewed volume window is eligible for drift detection. The 30-bar skew is compared with historical 30-bar windows in the incumbent's reference. Measuring the change in asymmetry directly makes the volume-skew case observable without relying on a generic distribution change. The agent also checks return, volatility and volume distributions, and measures performance after labels mature. See the [volume-skew replay](evidence/volume-skew-replay.json) and [local HTTP replay](evidence/local-http-demo.json).

## Adapting without breaking serving

Drift queues training automatically. The agent preserves the incumbent while labels mature and continues forecasting during training. Chronological holdouts and an incumbent-relative Brier gate protect against deploying a degraded candidate. An accepted candidate replaces the manifest atomically, and the serving process reloads the hash-verified model. The [local HTTP replay](evidence/local-http-demo.json) traces acceptance through the next served forecast. The [rejection evidence](evidence/rejection-test/agent_events.jsonl) records a rejected candidate. The [model audit](evidence/model-audit.json) ties the score and artifacts to versioned data.

## Durable delivery and reproducibility

The listener stores an exact decision envelope before POST and counts acceptance only after a valid receipt. After a lost response it resends the same envelope so the Market API can return the original receipt. A separate evidence outbox lets forecasts meet their own deadlines. `python -m pytest -q tests/test_restart_http.py` exercises real process termination after server acceptance. One Compose listener owns replay state, and DVC restores the development data without credentials. Kubernetes scaling and pod recovery are demonstrated separately on the inspection service. See the [evidence index](evidence/README.md) for test outputs and screenshots.

Instructor-issued events and receipts are verified during the scheduled official replay. Local fixture receipts demonstrate the recovery and adaptation paths.
