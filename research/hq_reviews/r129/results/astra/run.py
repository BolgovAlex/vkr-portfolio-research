"""Воспроизводимый выпуск Astra, доступ только к потоку сигналов R129"""

import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r129 import feed
from r129.results.astra import api, metrics


def assemble(root):
    dates, fields, weights = [], [], []
    patterns = defaultdict(Counter)
    state = api.initial()
    short, = feed.signals(root, through=feed.FIRST)
    first = api.step(short, state)
    for day, signal in zip(feed.DAYS, feed.signals(root), strict=True):
        if signal["day"] != day:
            raise ValueError(f"{day} - порядок сигналов")
        result, next_state, stats = api.inspect_step(signal, state)
        reverse = {**signal, "members": dict(reversed(list(signal["members"].items())))}
        if (result, next_state) != api.step(reverse, state):
            raise ValueError(f"{day} - результат зависит от порядка меток")
        if day == feed.FIRST and (result, next_state) != first:
            raise ValueError("Различие на первом префиксе")
        date, obs, cash = metrics.count_day(signal, result, stats, state["errors"], patterns)
        dates.append(date)
        fields.extend(obs)
        weights.extend(cash)
        state = next_state
    # Общие контрольные числа открываются только после принятия всех решений
    with (Path(feed.__file__).parent / "shared/signals.csv").open(encoding="utf-8") as file:
        for d, ref in zip(dates, csv.DictReader(file), strict=True):
            if (ref["day"] != d["day"] or int(ref["full_id"]) != d["full"]
                    or any(int(ref[k]) != d[k] for k in ("members", "core"))):
                raise ValueError(f"{d['day']} - не совпал исходный состав")
    combos = [dict(absent=k, rows=sum(c.values()), restored=c["restored"],
                   partial=c["partial"], none_filled=c["none_filled"])
              for k, c in sorted(patterns.items())]
    totals = metrics.summarize(dates, fields, weights)
    totals["checks"] = dict(standalone_first=True, reversed_order=len(dates),
                            original_counts=len(dates))
    return totals, {"dates": dates, "fields": [metrics.public_field(r) for r in fields],
                    "weights": weights, "patterns": combos}


def main(root, out, data):
    if Path(__file__).resolve().parents[5] != root.resolve():
        raise ValueError("Первый аргумент - корень этой копии")
    from r129.results.astra.chapter import section
    summary, tables = assemble(data)
    text = section(summary, tables)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                      encoding="utf-8")
    (out / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
