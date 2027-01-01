"""Применение к единой панели R168"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r168 import feed
from r168.results.astra.api import distribution


def main(root, out, data):
    feed.require(root.resolve() == Path(__file__).resolve().parents[5], "Корень копии")
    rows = feed.panel(Path(data))
    result = distribution(rows)
    out.mkdir(parents=True, exist_ok=False)
    text = json.dumps({"result": result}, indent=2, allow_nan=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
