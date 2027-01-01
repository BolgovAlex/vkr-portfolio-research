"""Проверка общей кассы и сокращения поручений при нулевом зачете"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r167 import feed
from r167.results.astra.api import frontier


def primary(rows, hb):
    """Эффекты переходов по одним и тем же сигналам HB при равных долях"""
    flags = {mode: 0 for mode in ("POOL", "LOCK", "NET")}
    for row in rows:
        h, b = row["books"]["H"], row["books"]["B"]
        gaps = feed.gaps(h, b, row["pairs"]["HB"], feed.ZERO)
        for before, after in (("SEPARATE", "POOL"), ("POOL", "LOCK"), ("LOCK", "NET")):
            flags[after] += int(gaps[before] > feed.EPS >= gaps[after])
    cell = hb["grid"]["0"]
    feed.require(
        flags["LOCK"] + flags["NET"] == cell["net_ok"] - cell["pool_ok"],
        "STOP - разложение новых допусков",
    )
    return {mode: n > 0 for mode, n in flags.items()}


def main(root, out, data):
    feed.require(root.resolve() == Path(__file__).resolve().parents[5], "Корень копии")
    rows = feed.panel(Path(data))
    result = frontier(rows)
    print(primary(rows, result["HB"]))
    out.mkdir(parents=True, exist_ok=False)
    text = json.dumps({"result": result}, indent=2, allow_nan=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
