import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.request import Request, urlopen


@dataclass
class Config:
    roll: str = ""
    mode: str = "offline"
    dataset: str = "data/nvda.csv"
    evidence: str = "runtime"
    url: str = ""
    token: str = ""
    session: str = ""
    poll: float = 5
    limit: int = 750

    @classmethod
    def env(cls):
        url = os.getenv("MARKET_API_URL", "").strip().rstrip("/").removesuffix("/v1/session").removesuffix("/v1")
        c = cls(os.getenv("ROLL_NO", "").strip() or "23I-0815",
                os.getenv("DATA_MODE") or ("replay" if url else "offline"),
                os.getenv("DATASET_PATH", "/data/nvda.csv"), os.getenv("EVIDENCE_PATH", "/evidence"),
                url, os.getenv("MARKET_API_TOKEN", "").strip(),
                os.getenv("SESSION_ID", "").strip(), float(os.getenv("POLL_SECONDS", "5")),
                int(os.getenv("BARS_LIMIT", "750")))
        if c.mode not in {"offline", "replay"} or not math.isfinite(c.poll) or c.poll <= 0 or not 1 <= c.limit <= 1500:
            raise ValueError("Valid DATA_MODE, positive POLL_SECONDS and BARS_LIMIT 1..1500 required")
        if c.mode == "replay" and not c.url:
            raise ValueError("Replay requires MARKET_API_URL")
        if c.mode == "replay" and not c.url.startswith("https://"):
            if not c.url.startswith(("http://127.0.0.1:", "http://localhost:")):
                raise ValueError("Replay requires HTTPS; HTTP allowed only for localhost tests")
        if c.mode == "replay" and not c.session:
            headers = {"Authorization": "Bearer " + c.token} if c.token else {}
            request = Request(c.url + "/v1/session", headers=headers)
            try:
                with urlopen(request, timeout=5) as response:
                    session = json.loads(response.read(65537))
            except (OSError, ValueError) as exc:
                raise ValueError("Could not discover the Market API replay session") from exc
            if (not isinstance(session, dict) or (session.get("mode"), session.get("symbol")) != ("REPLAY", "NVDA")
                    or not isinstance(session.get("session_id"), str) or not session["session_id"].strip()):
                raise ValueError("Market API did not return a valid NVDA replay session")
            c.session = session["session_id"]
        Path(c.evidence).mkdir(parents=True, exist_ok=True)
        return c
