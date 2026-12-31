"""Однократная проверка отрезков на подготовленных состояниях B"""

import csv
import json
import sys
from math import fsum, log
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r143 import feed
from r143.feed import EPS, require
from r143.results.astra.api import _estimate
from r143.results.astra.report import public_bounds, section


def validate_group(row, side):
    # Независимая запись максимума через длину и дисбаланс допустимых изменений
    group = row["groups"][side]
    ids = group["ids"]
    goals = row["goals"]
    x, h, c = goals["base"], row["h"], row["c"]
    mass, ref = fsum(x[i] for i in ids), fsum(h[i] for i in ids)
    cap = 0.1 * (1 - row["fee"])
    for direction in ("hist", "equal"):
        room = []
        for i in ids:
            u = mass * (h[i] / ref) if direction == "hist" else mass / len(ids)
            low, high = (c[i], cap) if side == "buy" else (0, min(c[i], cap))
            room.append(min(max(x[i], high), max(u, low)) - x[i])
        limit = (fsum(map(abs, room)) - abs(fsum(room))) / 2
        require(abs(group[direction] - limit) <= EPS, "Максимум переноса")
        for arm in (("hist", "full") if direction == "hist" else ("equal",)):
            moved = tuple(goals[arm][i] - x[i] for i in ids)
            target = group["hist"] if arm == "full" else group["moved"]
            require(abs(fsum(moved)) <= EPS
                    and abs(fsum(map(abs, moved)) / 2 - target) <= EPS
                    and all(min(0, d) - EPS <= z <= max(0, d) + EPS
                            for d, z in zip(room, moved, strict=True)),
                    "Баланс стороны или пересечение ориентира")
    require(group["moved"] == min(group["hist"], group["equal"]), "Общий объем")


def check_bound(rows, arm):
    values, terms = _estimate(rows, arm)
    d0, d1 = values["tangent0"], values["tangent1"]
    end, upper = values["endpoint"], values["upper"]
    # Разность производных равна среднему квадрату изменения с двумя базами
    pairs = [(r["g"][arm], r["g"]["base"]) for r in rows]
    curvature = fsum((a - b) ** 2 / (a * b) for a, b in pairs) / len(rows)
    direct = fsum(log(a) - log(b) for a, b in pairs) / len(rows)
    require(abs(curvature - (d0 - d1)) <= EPS and abs(direct - end) <= EPS,
            "Производные или средний выигрыш")
    require(d1 - EPS <= end <= d0 + EPS
            and max(0.0, end) - EPS <= upper <= max(0.0, d0) + EPS, "Порядок границ")
    return values, terms


def coverage(rows, arm):
    field = "moved" if arm == "hist" else "hist"
    pairs = [(r["groups"]["buy"][field], r["groups"]["sell"][field]) for r in rows]
    return dict(arm=arm, months=len(rows),
                moved=sum(b + s > 0 for b, s in pairs),
                material=sum(b + s > EPS for b, s in pairs),
                buy=sum(b > 0 for b, s in pairs), sell=sum(s > 0 for b, s in pairs),
                both=sum(b > 0 and s > 0 for b, s in pairs),
                buy_material=sum(b > EPS for b, s in pairs),
                sell_material=sum(s > EPS for b, s in pairs))


def analyze(rows) -> dict:
    require(len(rows) == feed.N, "Неполный горизонт")
    for row in rows:
        for side in ("buy", "sell"):
            validate_group(row, side)
    arms = ("hist", "full")
    counts = [coverage(rows, arm) for arm in arms]
    scope = dict(months=len(rows), ready=sum(bool(r["ready"]) for r in rows),
                 matched=counts[0]["moved"], material=counts[0]["material"])
    results = {arm: check_bound(rows, arm) for arm in arms}
    return dict(scope=scope, status="PASS", delta_log_bp=10000 * feed.DELTA,
                bounds=public_bounds(rows, results), coverage=counts,
                independent_policy="UNKNOWN")


def main():
    repo, out, data = map(Path, sys.argv[1:])
    if repo.resolve() != Path(__file__).resolve().parents[5] or repo.resolve() in out.resolve().parents:
        raise ValueError("Ожидается корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    summary = analyze(tuple(feed.walk(data)))
    for table in ("coverage", "bounds"):
        rows = summary[table]
        with (out / (table + ".csv")).open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8")
    (out / "section.md").write_text(section(summary).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
