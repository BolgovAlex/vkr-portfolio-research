"""Сертификаты по сигналам без доступа к последующим закрытиям"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r169 import feed
from r169.results.astra.api import certify


def main(root, out, data):
    feed.require(root.resolve() == Path(__file__).resolve().parents[5], "Корень копии")
    rows = feed.panel(Path(data))
    result = certify(rows)
    feed.require(len(rows) == 270, "STOP - календарь")
    for key, counts in result.items():
        feed.require(counts["active"] == counts["certified"] == 205, "STOP - опора")
        # Основной счетчик независимо от сравнения номеров ступеней
        failures = 0
        for row in rows:
            if row["ready"]:
                book = row["books"][key]
                plan = feed.trade(book, book["k"]["MAX"])
                failures += int(not feed.fits(plan, book["risk"]["ROBUST"]))
        feed.require(counts["cut"] == failures, "STOP - проверка пакета MAX")
    out.mkdir(parents=True, exist_ok=False)
    text = json.dumps({"result": result}, indent=2, allow_nan=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
