"""Сверка готового V и проверка двух прогнозов при неизменных долях"""

import csv
import json
import sys
from math import fsum, isclose
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r153 import feed
from r153.results.astra.api import _observe, _primary
from r153.results.astra.disclosure import components_safe, intervals_safe, signed_sums
from r153.results.astra.example import certificate, example
from r153.results.astra.report import section


def check_signal(w, paths, reported):
    """Сертификат вычисляется по H без B и без исхода месяца"""
    feed.require(8 <= len(w) <= 16 and min(w) >= 0 and max(w) <= feed.CAP
                 and abs(fsum(w) - feed.TOTAL) <= 1e-12, "Ограничения V")
    bound = certificate(paths, w)
    feed.require(-1e-12 <= reported <= feed.TOL and abs(bound - reported) <= 1e-12,
                 "Разрыв по историческим сценариям")


def compare(rows) -> dict:
    observations = []
    for row, day, end in zip(rows, feed.DAYS[:-1], feed.DAYS[1:], strict=True):
        feed.require((row["day"], row["end"]) == (day, end), "Изменился календарь")
        if row["ready"]:
            check_signal(row["w"]["V"], row["paths"]["H"], row["gap"])
        obs = _observe(row)
        if obs is not None:
            feed.require(obs["var_H"] <= row["gap"] + 1e-12, "Сравнение с допустимым E")
        observations.append(obs)

    api, primary, values = _primary(observations)
    active = [r for r in observations if r is not None]
    n = len(active)
    feed.require(len(observations) == 270 and primary["n"] == n == 205, "Охват")
    columns = {key: [r[key] for r in active] for key in active[0]}
    means = {key: fsum(series) / n for key, series in columns.items()}
    for law in feed.LAWS:
        feed.require(isclose(means["loss_" + law],
                             means["level_" + law] + means["jensen_" + law],
                             rel_tol=1e-11, abs_tol=1e-14), "Две части разности")
    cross = fsum((r["loss_B"] - r["loss_H"]) *
                 (r["loss_B"] + r["loss_H"] - 2 * r["actual"]) for r in active) / n
    feed.require(isclose(cross, api["mse"], rel_tol=1e-11, abs_tol=1e-18),
                 "Разность квадратов")
    intervals = {6: primary, 3: feed.interval(values, 3), 12: feed.interval(values, 12)}
    feed.require(all(x["mean"] == api["mse"] and x["n"] == n for x in intervals.values()),
                 "Разные месяцы в сравнении")

    h, b = columns["loss_H"], columns["loss_B"]
    pair = list(zip(h, b, strict=True))
    counts = dict(calendar=len(observations), active=n, cash=len(observations) - n,
                  certificates=n, zero_H=h.count(0), zero_B=b.count(0),
                  one_zero=sum((x == 0) != (y == 0) for x, y in pair),
                  opposite=sum(x < 0 < y or y < 0 < x for x, y in pair),
                  opposite_above_eps=sum(min(x, y) < -feed.EPS and max(x, y) > feed.EPS
                                         for x, y in pair),
                  h_less_var_more_loss=sum(r["var_H"] < -feed.EPS and r["loss_H"] > feed.EPS
                                           for r in active),
                  b_closer=sum(v < 0 for v in columns["mse"]),
                  h_closer=sum(v > 0 for v in columns["mse"]))
    result: dict = dict(counts=counts, execution="UNKNOWN", annual_var="UNKNOWN",
                        independent_return="UNKNOWN")
    checks = (components_safe(columns),
              signed_sums([columns[key] for key in ("var_H", "var_B", "sq_H", "sq_B")]),
              intervals_safe(values, intervals, columns))
    if not all(checks):
        return dict(**result, status="SUPPRESSED", accuracy="UNKNOWN")

    result["status"] = "PASS"
    result["forecasts"] = [
        dict(law=law, variance_bp2=api["var_" + law] * 1e8,
             loss_bp=api["loss_" + law] * 1e4, level_bp=means["level_" + law] * 1e4,
             jensen_bp=means["jensen_" + law] * 1e4, mse_bp2=means["sq_" + law] * 1e8)
        for law in feed.LAWS]
    result["intervals"] = [
        dict(block=block, n=entry["n"], b_minus_h_bp2=entry["mean"] * 1e8,
             low_bp2=entry["low"] * 1e8, high_bp2=entry["high"] * 1e8)
        for block, entry in intervals.items()]
    result["accuracy"] = "B" if api["high"] < 0 else "H" if api["low"] > 0 else "UNKNOWN"
    return result


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    rows = tuple(feed.walk(Path(data)))
    result = compare(rows)
    for name in ("forecasts", "intervals", "synthetic"):
        records = example() if name == "synthetic" else result.get(name)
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
