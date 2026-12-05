import os
import math
from dataclasses import dataclass
from pathlib import Path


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
        c = cls(os.getenv("ROLL_NO", ""), os.getenv("DATA_MODE", "offline"),
                os.getenv("DATASET_PATH", "/data/nvda.csv"), os.getenv("EVIDENCE_PATH", "/evidence"),
                os.getenv("MARKET_API_URL", "").rstrip("/"), os.getenv("MARKET_API_TOKEN", ""),
                os.getenv("SESSION_ID", ""), float(os.getenv("POLL_SECONDS", "5")),
                int(os.getenv("BARS_LIMIT", "750")))
        if not c.roll or c.mode not in {"offline", "replay"} or not math.isfinite(c.poll) or c.poll <= 0 or not 1 <= c.limit <= 1500:
            raise ValueError("ROLL_NO, DATA_MODE, positive POLL_SECONDS and BARS_LIMIT 1..1500 required")
        if c.mode == "replay" and (not c.url or not c.session):
            raise ValueError("Replay requires MARKET_API_URL and SESSION_ID; the setup window can discover the session")
        if c.mode == "replay" and not c.url.startswith("https://"):
            if not c.url.startswith(("http://127.0.0.1:", "http://localhost:")):
                raise ValueError("Replay requires HTTPS; HTTP allowed only for localhost tests")
        Path(c.evidence).mkdir(parents=True, exist_ok=True)
        return c
