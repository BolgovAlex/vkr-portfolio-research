"""Вымышленные срезы для проверки длины, старых позиций и совместности границ"""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import adapter as a


def save(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def fixture(folder):
    # Из календарной основы нужны лишь даты и идентификаторы активного списка
    days, pairs = a.calendar(a.LIMIT)
    active = {(r["signal"], int(r["ordinal"])): r["security_id"]
              for r in a.records(a.CAL / "universe.csv") if r["active"] == "1"}
    first = (active[a.START, 1], active[a.START, 2])
    panel, daily, positions = [], [], []
    for signal, entry, end in pairs:
        for i in range(1, 17):
            unknown = signal == a.START and i in (1, 2)
            panel.append(dict(signal=signal, entry=entry, exit=end, security_id=active[signal, i],
                              ordinal=i, status="UNKNOWN" if unknown else "OK",
                              reasons="SYNTHETIC_GAP" if unknown else "", y_exact="" if unknown else "0",
                              history_q05="-0.2", history_q50="0", history_q95="0.2",
                              boosted_market_q05="-0.1" if unknown else "-0.2",
                              boosted_market_q50="0.1" if unknown else "0",
                              boosted_market_q95="0.3" if unknown else "0.2"))
    for model in a.BOOKS:
        quantities = (10, 20) if model == "B" else (20, 10)
        for day in days:
            daily.append(dict(model=model, date=day, cash=70000000, rights=0, pending=0,
                              equity=30000000, nav=100000000, price=0, earned=0, fee=0, buy=0, sell=0))
            for sid, count in zip(first, quantities):
                positions.append(dict(model=model, date=day, security_id=sid, shares=count, cents=100))
    save(folder / "daily.csv", daily)
    save(folder / "positions.csv", positions)
    save(folder / "toy.csv", panel)


def example():
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        fixture(folder)
        with patch.object(a, "PANEL", folder / "toy.csv"):
            result = a.analyze(folder, a.LIMIT)
    return dict(scope="SYNTHETIC_ONLY", dates=253, **{k: result[k] for k in ("status", "end", "issues", "summary")},
                first_interval=[r for r in result["rows"]["effects"] if r["signal"] == a.START])
