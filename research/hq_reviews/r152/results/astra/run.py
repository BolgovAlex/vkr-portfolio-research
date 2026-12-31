"""R152 Astra. Оценка двух сохраненных прогнозов на одной корзине E"""

import csv
import json
import sys
from math import fsum, isclose, log
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r152 import feed
from r152.feed import require
from r152.results.astra.api import _observe, _primary
from r152.results.astra.disclosure import calibration_safe, intervals_safe, signed_sums
from r152.results.astra.example import example
from r152.results.astra.report import section


def direction(contrast):
    return "B" if contrast < 0 else "H" if contrast > 0 else "TIE"


def decide(stats, points):
    """Проверка порога без поля реализованного исхода"""
    threshold = (log(points["E"]["A"]) - log(points["HALF"]["A"])
                 + stats["E"]["H"]["mu"] - stats["HALF"]["H"]["mu"])
    gaps = {law: stats["E"][law]["v"] - stats["HALF"][law]["v"] for law in feed.LAWS}
    choices = {law: "E" if threshold - gaps[law] > feed.EPS else "HALF" for law in feed.LAWS}
    changed = min(gaps.values()) < threshold - feed.EPS <= max(gaps.values())
    require(changed == (choices["B"] != choices["H"]), "Граница переключения")
    return choices


def check_scores(observations, api):
    active = [x for x in observations if x is not None]
    # Независимая запись разности S через отношение прогнозов
    alt = fsum(log(x["B"] / x["H"]) + x["observed"] * (x["H"] - x["B"]) /
               (x["H"] * x["B"]) for x in active) / len(active)
    require(isclose(alt, api["mean"], rel_tol=1e-11, abs_tol=1e-13), "Парный контраст")
    require(api["n"] == len(active), "Знаменатель")
    return active


def analyze(rows) -> dict:
    obs = []
    switched = closer = closer_switched = 0
    gap_check = []
    for row, start, end in zip(rows, feed.DAYS[:-1], feed.DAYS[1:], strict=True):
        require((row["day"], row["end"]) == (start, end), "Календарь")
        if not row["ready"]:
            require(all(row["choice"][k] == "HALF" for k in feed.LAWS), "Денежный месяц")
            obs.append(None)
            continue
        stats = row["stats"]
        choices = decide(stats, row["points"])
        require(choices == row["choice"], "Фиксация до оценки")
        changed = choices["B"] != choices["H"]

        record = _observe(row)
        if record is None:
            raise ValueError("Активная корзина")
        obs.append(record)
        better = record["gap_B"] < record["gap_H"]
        closer += int(better)
        switched += int(changed)
        closer_switched += int(changed and better)
        gap_h, gap_b = (stats["E"][k]["v"] - stats["HALF"][k]["v"] for k in ("H", "B"))
        actual = record["observed"] - feed.loss(row["y"]["HALF"])
        gap_check.append((gap_b - gap_h) * (gap_b + gap_h - 2 * actual))

    api, primary, values = _primary(obs)
    active = check_scores(obs, api)
    n = len(active)
    require(len(obs) == 270 and n == 205, "Охват разработки")
    require(isclose(fsum(gap_check) / n, api["gap_mse"], rel_tol=1e-11, abs_tol=1e-18),
            "MSE разности")
    intervals = {6: primary, 3: feed.interval(values, 3), 12: feed.interval(values, 12)}
    require(all(x["mean"] == api["mean"] and x["n"] == n for x in intervals.values()),
            "Общий набор месяцев")
    report: dict = dict(calendar=len(obs), active=n, cash=len(obs) - n, switches=switched,
                  b_closer_gap=closer, b_closer_and_switch=closer_switched,
                  execution="UNKNOWN", annual_var="UNKNOWN", independent_return="UNKNOWN")
    if intervals_safe(values, intervals):
        report["score"] = dict(status="PASS", mean=api["mean"],
                               decision="B" if api["high"] < 0 else "H" if api["low"] > 0
                               else "UNKNOWN",
                               bounds=[dict(block=b, low=x["low"], high=x["high"])
                                       for b, x in intervals.items()])
    else:
        report["score"] = dict(status="SUPPRESSED")

    def column(key):
        return [v[key] for v in active]

    h, b, observed = map(column, ("H", "B", "observed"))
    if calibration_safe(h, b, observed):
        report["calibration"] = dict(status="PASS", v_h_bp=fsum(h) / n * 1e4,
                                     v_b_bp=fsum(b) / n * 1e4, observed_bp=fsum(observed) / n * 1e4,
                                     actual_over_h=fsum(observed) / fsum(h),
                                     actual_over_b=fsum(observed) / fsum(b))
    else:
        report["calibration"] = dict(status="SUPPRESSED")
    errors = [column(key) for key in ("level_H", "level_B", "gap_H", "gap_B")]
    if signed_sums(errors):
        table = []
        report["mse"] = dict(status="PASS", units="bp^2", rows=table)
        for name, x, y in (("E", errors[0], errors[1]), ("E-HALF", errors[2], errors[3])):
            diff = fsum(v - u for u, v in zip(x, y, strict=True)) / n
            table.append(dict(target=name, H=fsum(x) / n * 1e8,
                              B=fsum(y) / n * 1e8, B_minus_H=diff * 1e8,
                              smaller=direction(diff)))
    else:
        report["mse"] = dict(status="SUPPRESSED")
    report["status"] = ("PASS" if all(report[x]["status"] == "PASS"
                                      for x in ("score", "calibration", "mse")) else "SUPPRESSED")
    return report


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    result = analyze(tuple(feed.walk(data)))
    tables = {"intervals": result["score"].get("bounds"), "mse": result["mse"].get("rows"),
              "synthetic": example()}
    for name, records in tables.items():
        if records:
            with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=list(records[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(records)
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
