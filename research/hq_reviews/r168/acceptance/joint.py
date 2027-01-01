"""Одна сборка распределения риска и решений по предупреждениям"""

from pathlib import Path
import json
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r168 import feed
from r168.feed import require
from r168.results.astra.api import distribution
from r168.results.sol_1.api import quantiles
from r168.results.sol_2.api import alerts
from r168.results.sol_3.api import probability
from r168.results.sol_4.api import regions


def check_scores(stats, primary, gains):
    require(
        stats["n"] == 205 and min(stats["support"]) >= 5, "Опора основного результата"
    )
    block = primary["blocks"]["6"]
    require(
        all(round(stats[k] * 10000, 6) == block[k] for k in ("mean", "low", "high")),
        "Граница основной ошибки",
    )
    success = stats["mean"] > 0 and stats["low"] > 0
    require(
        primary["decision"] == ("CANDIDATE" if success else "NOT_ESTABLISHED"),
        "Решение",
    )
    book = primary["books"]["M"]
    require(block["mean"] == book["gain"] == gains["full"], "Сводки M")
    require(
        abs(book["gain"] - book["pure"] / 2 - book["diversity"]) <= 2e-6
        and abs(gains["full"] - gains["downside"] - gains["upside"]) <= 2e-6,
        "Разложение CRPS",
    )
    return block


def decisions(rows):
    counter = {k: dict(hit=0, miss=0, false_alarm=0, quiet=0) for k in feed.LAWS}
    values = []
    events = 0
    for row in rows:
        if not row["ready"]:
            values.append(None)
            continue
        x = row["books"]["M"]
        h, b, m = (x["samples"][k] for k in feed.LAWS)
        p, q = (sum(z <= -0.05 for z in v) for v in (h, b))
        n = len(h)
        require(n == len(b) and n * 2 == len(m), "Совместные строки")
        signals = {"H": 10 * p >= n, "B": 10 * q >= n, "MIX": 5 * (p + q) >= n}
        y = x["y"]
        event = y <= -0.05
        events += int(event)
        values.append(feed.crps(h, y) - feed.crps(m, y))
        for law, warn in signals.items():
            field = (
                ("hit" if warn else "miss")
                if event
                else ("false_alarm" if warn else "quiet")
            )
            counter[law][field] += 1
    for fields in counter.values():
        fields["loss"] = 9 * fields["miss"] + fields["false_alarm"]
    return values, events, counter


def calculate(root):
    rows = feed.panel(root)
    values, events, dec = decisions(rows)
    parts = []
    for role, fn in zip(
        ("astra", "sol_1", "sol_2", "sol_3", "sol_4"),
        (distribution, quantiles, alerts, probability, regions),
        strict=True,
    ):
        saved = json.loads(
            (HERE.parent / "results" / role / "output" / "summary.json").read_text()
        )
        result = fn(rows)
        require(result == saved["result"], "Интерфейс " + role)
        require(
            (result["calendar"], result["active"], result["events"])
            == (270, 205, events),
            "Знаменатели",
        )
        parts.append(result)
    a, b, c, d, e = parts
    block = check_scores(feed.interval(values, 6), a, e["gains"])
    require(e["better"] + e["worse"] + e["tied"] == 205, "Сравнения ошибки")
    require(
        dec == c["alerts"] and c["never"] == events * 9 and c["always"] == 205 - events,
        "Ошибки предупреждений",
    )
    predicted = {k: v["hit"] + v["false_alarm"] for k, v in dec.items()}
    require(
        predicted == d["scores"]["loss5"]["alerts"] == e["alerts"],
        "Количество предупреждений",
    )
    return dict(
        calendar=270,
        active=205,
        events=events,
        crps_bp=block,
        decision=a["decision"],
        alerts=dec,
        quantile5={k: b["quantiles"]["5"][k]["below"] for k in feed.LAWS},
    )


if __name__ == "__main__":
    print(json.dumps(calculate(Path(sys.argv[1])), sort_keys=True, indent=2))
