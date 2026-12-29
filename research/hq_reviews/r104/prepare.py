"""R104. Раздельные входы для учебной программы и сводка архивных разрывов."""

import csv
import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "r103"
ROOT = HERE.parents[2]


def need(ok, key):
    if not ok:
        raise ValueError(f"STOP {key}")


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write(path, items):
    with path.open("x", encoding="utf-8", newline="") as file:
        w = csv.DictWriter(file, list(items[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(items)


def check_months(reference, panel):
    need(len(reference) == len(panel) == 300, "размер")
    output = []
    for i, (r, h) in enumerate(zip(reference, panel, strict=True)):
        stamp = f"{1997 + i // 12:04d}-{1 + i % 12:02d}"
        need(r["signal"] == h["signal"] and h["return_month"] == stamp, "ось")
        measures = {k: int(v) for k, v in r.items() if k != "signal"}
        n = measures["missing"]
        need(
            min(measures.values()) >= 0 and int(h["h60"]) >= n == int(h["h60_no_end"]),
            "пул",
        )
        need(n >= measures["exit_missing"] == int(h["h60_exit_no_end"]), "выход")
        need(n >= measures["next_missing"] >= measures["no_later"], "ранняя отметка")
        need(n <= measures["lag_sum"] <= n * 23, "давность")
        output.append(
            dict(signal=r["signal"], return_month=stamp, h60=int(h["h60"]), **measures)
        )
    need(
        sum(r["h60"] for r in output) == 113429
        and sum(r["missing"] for r in output) == 284,
        "область",
    )
    return output


def price(mark, bp):
    need(type(mark) is int and type(bp) is int and mark > 0 and bp > -10000, "отметка")
    result = (mark * (10000 + bp) + 5000) // 10000
    need(result > 0, "тик")
    return result


def marks(i):
    # Две независимые от прогноза треугольные последовательности с разной длиной
    return (
        1000 + 17 * (11 - abs((i + 11) % 44 - 22)),
        2000 + 29 * (13 - abs((i + 13) % 52 - 26)),
    )


def lesson(signals, outcomes):
    need(len(signals) == len(outcomes) == 300, "срок")
    current = []
    future = []
    for i, (s, f) in enumerate(zip(signals, outcomes, strict=True)):
        month = f"{1997 + i // 12:04d}-{1 + i % 12:02d}"
        need(s["month"] == f["month"] == month, "месяц")
        a, b = marks(i)
        x, y = marks(i + 1)
        current.append(
            {"month": month, "h": s["h"], "b": s["b"], "mark_a": a, "mark_b": b}
        )
        a_bp = (int(f["price_a"]) - 1000) * 10
        b_bp = (int(f["price_b"]) - 2000) * 5
        future.append(
            {
                "month": month,
                "price_a": price(a, a_bp),
                "price_b": price(b, b_bp),
                "unit_a": int(f["unit_a"]),
                "unit_b": int(f["unit_b"]),
                "close_a": x,
                "close_b": y,
            }
        )
    return current, future


def main(dest):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        need(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == sha, name)
    table = check_months(
        rows(HERE / "reference/monthly.csv"),
        rows(OLD / "acceptance/output/months.csv")[-300:],
    )
    lags = rows(HERE / "reference/lags.csv")
    need(
        {(r["exit"], r["lag_sessions"]) for r in lags}
        == {(str(i), v) for i in range(2) for v in ("1", "2-5", "6-10", ">10")}
        and len(lags) == 8,
        "интервалы",
    )
    for col in list(lags[0])[2:]:
        need(sum(int(r[col]) for r in lags) == sum(r[col] for r in table), col)
    s, f = lesson(
        rows(OLD / "shared/test_signal.csv"), rows(OLD / "shared/test_later.csv")
    )
    dest.mkdir()
    write(dest / "gaps.csv", table)
    write(dest / "signal.csv", s)
    write(dest / "later.csv", f)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
