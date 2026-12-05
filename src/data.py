import hashlib
import json
import math
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

FIELDS = ["date", "open", "high", "low", "close", "volume"]
FEATURES = ["return1", "return5", "return10", "range", "body", "volatility20", "volume_ratio", "volume_change"]


def canonical(bars):
    return json.dumps(sorted(bars, key=lambda r: r["date"]), sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def digest(bars):
    return hashlib.sha256(canonical(bars)).hexdigest()


def validate(bars, as_of=None):
    if not isinstance(bars, list) or not bars:
        raise ValueError("Empty or non-array bars")
    previous = ""
    for r in bars:
        if not isinstance(r, dict) or set(r) != set(FIELDS):
            raise ValueError("Expected exactly six OHLCV fields")
        d = r["date"]
        if not isinstance(d, str) or date.fromisoformat(d).isoformat() != d or d <= previous:
            raise ValueError("Dates must be ISO, unique and ascending")
        previous = d
        for k in FIELDS[1:]:
            try:
                valid = type(r[k]) in (int, float) and math.isfinite(r[k])
            except OverflowError:
                valid = False
            if not valid:
                raise ValueError(f"Nonfinite or nonnumeric {k}")
        if not (0 < r["low"] <= min(r["open"], r["close"]) <= max(r["open"], r["close"]) <= r["high"]):
            raise ValueError("Invalid positive OHLC ordering")
        if r["volume"] < 0 or int(r["volume"]) != r["volume"]:
            raise ValueError("Volume must be a nonnegative integer")
        if as_of and d > as_of:
            raise ValueError("Future observation")
    if as_of and bars[-1]["date"] != as_of:
        raise ValueError("Snapshot must end at as_of")
    return bars


def read_csv(path):
    df = pd.read_csv(path)
    if "Name" in df:
        df = df.loc[df.Name == "NVDA", FIELDS]
    bars = df[FIELDS].to_dict("records")
    return validate(bars)


def features(bars):
    df = pd.DataFrame(bars)
    close, volume = df.close.astype(float), df.volume.astype(float)
    ret = close.pct_change(fill_method=None)
    x = pd.DataFrame({"return1": ret, "return5": close.pct_change(5, fill_method=None),
                      "return10": close.pct_change(10, fill_method=None),
                      "range": (df.high - df.low) / close,
                      "body": (close - df.open) / close,
                      "volatility20": ret.rolling(20).std(),
                      "volume_ratio": volume / volume.rolling(20).mean().replace(0, 1),
                      "volume_change": np.log1p(volume).diff()})
    return x.replace([np.inf, -np.inf], np.nan)


def labeled(bars):
    x = features(bars)
    close = pd.Series([r["close"] for r in bars])
    # The last observation has no next-session label; never turn it into DOWN.
    y = (close.shift(-1) > close).astype(int)
    mask = x.notna().all(axis=1)
    mask.iloc[-1] = False
    indexes = np.flatnonzero(mask)
    return x.loc[mask], y.loc[mask], indexes


def merge_history(previous, snapshot):
    return [r for r in previous if r["date"] < snapshot[0]["date"]] + snapshot


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, allow_nan=False, indent=2)
        f.flush()
        import os
        os.fsync(f.fileno())
    temporary.replace(path)
