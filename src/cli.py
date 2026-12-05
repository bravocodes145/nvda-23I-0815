import argparse
import hashlib
import json
import os
from pathlib import Path

import pandas as pd

from src.config import Config
from src.data import FIELDS, atomic_json, digest, read_csv
from src.model import load, promote, train


def prepare(source, output):
    bars = read_csv(source)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    # Genuine chronological expansion, rather than changing a hash without new observations.
    pd.DataFrame(bars[:900], columns=FIELDS).to_csv(output / "initial.csv", index=False)
    pd.DataFrame(bars, columns=FIELDS).to_csv(output / "nvda.csv", index=False)
    atomic_json(output / "source.json", {"source_file": Path(source).name,
                "source_sha256": hashlib.sha256(Path(source).read_bytes()).hexdigest(),
                "selection": "Name == NVDA; six original OHLCV fields; original adjustment basis unchanged",
                "initial_rows": min(900, len(bars)), "expanded_rows": len(bars),
                "first_date": bars[0]["date"], "last_date": bars[-1]["date"],
                "initial_canonical_sha256": digest(bars[:900]), "expanded_canonical_sha256": digest(bars)})
    print(json.dumps({"rows": len(bars), "date_range": [bars[0]["date"], bars[-1]["date"]]}))


def bootstrap(root="evidence"):
    root = Path(root)
    first = train(read_csv("data/initial.csv"), root)
    if not promote(root, first):
        raise RuntimeError("Initial model failed the fixed quality gate")
    second = train(read_csv("data/nvda.csv"), root, first)
    passed = promote(root, second)
    runs = [first[1], second[1]]
    atomic_json(root / "training_runs.json", runs)
    atomic_json(root / "promotion_record.json", {"initial": first[1], "subsequent": second[1],
                "subsequent_promoted": passed, "serving": load(root)[1]})
    print(json.dumps({"runs": [{"version": r["model_version"], "validation": r["validation"],
                                "promoted": r["gate"]["passed"]} for r in runs]}))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["prepare", "bootstrap", "train", "rollback"])
    p.add_argument("--source")
    p.add_argument("--output", default="data")
    args = p.parse_args()
    if args.command == "prepare":
        prepare(args.source, args.output)
    elif args.command == "bootstrap":
        bootstrap()
    else:
        c = Config.env()
        root = Path(c.evidence)
        if args.command == "rollback":
            previous = json.loads((root / "previous_model_manifest.json").read_text())
            atomic_json(root / "model_manifest.json", previous)
            print(json.dumps(load(root)[1]))
            return
        if c.mode == "replay":
            path = root / "visible_bars.json"
            if not path.exists():
                raise ValueError("Replay training needs an authoritative visible snapshot first")
            bars = json.loads(path.read_text())
        else:
            bars = read_csv(c.dataset)
        try:
            incumbent = load(root) if c.mode == "replay" else None
        except FileNotFoundError:
            incumbent = None
        candidate = train(bars, root, incumbent)
        promote(root, candidate)
        print(json.dumps(candidate[1]))


if __name__ == "__main__":
    main()
