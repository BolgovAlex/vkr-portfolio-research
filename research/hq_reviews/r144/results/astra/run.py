"""Единый проход по зафиксированному набору решений R144"""

import csv
import json
import sys
from math import isclose, log
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r143.results.sol_1.api import block_indices, bounds
from r144 import feed
from r144.results.astra.api import _BP, _mean, _panel, _primary
from r144.results.astra.report import Release, protect_oracle, section


def outcomes(rows, loss):
    by_b = np.array([r["choice"]["H"] == "B" for r in rows])
    mix_b = np.array([r["choice"]["mix"] == "B" for r in rows])
    switched = by_b != mix_b
    wrong_h = np.where(mix_b, 0.0, loss)
    wrong_b = np.where(mix_b, loss, 0.0)
    d = np.array([r["d"] for r in rows]) * _BP
    reference = np.maximum(0.0, np.where(by_b, -d, d))
    gain = reference - loss
    # Вторая запись через логарифмы фактически выбранных множителей
    for i, row in enumerate(rows):
        choice, g = row["choice"], row["g"]
        feed.require(choice["H"] in ("H", "B"), "Неизвестный выбор по H")
        selected = log(g[choice["mix"]])
        best = log(max(g["H"], g["B"]))
        feed.require(abs((best - selected) * _BP - loss[i]) < 1e-8
                     and abs((selected - log(g[choice["H"]])) * _BP - gain[i]) < 1e-8,
                     "Разложение потери от выбора")
    scope = dict(months=len(rows), ready=sum(bool(r["ready"]) for r in rows),
                 mix_B=int(mix_b.sum()), H_B=int(by_b.sum()), switches=int(switched.sum()))
    counts = dict(wrong_H=int((wrong_h > 0).sum()), wrong_B=int((wrong_b > 0).sum()),
                  tied_outcome=int((d == 0).sum()), better=int((gain > 0).sum()),
                  worse=int((gain < 0).sum()))
    return scope, counts, switched, gain, wrong_h, wrong_b


def check_main(rows, primary):
    # Проверка в исходных долях через d из множителей и прогноз из двух компонент
    direct = []
    for row in rows:
        d = log(row["g"]["B"]) - log(row["g"]["H"])
        h, b = row["pred"]["H"], row["pred"]["B"]
        direct.append(((h + b) / 2 - d)**2 - (h - d)**2)
    feed.require(isclose(primary["mse_mix"] - primary["mse_H"], _mean(direct),
                         rel_tol=1e-11, abs_tol=1e-18), "Разность MSE")
    feed.require(primary["low"] <= primary["high"], "Границы интервала")


def analyze(rows) -> dict:
    feed.require(len(rows) == len(feed.DAYS) - 1 == 270, "Горизонт")
    err, sq, loss = _panel(rows)
    scope, counts, switched, gain, wrong_h, wrong_b = outcomes(rows, loss)
    advantage = (sq["H"] - sq["B"]) / 2
    averaging = ((err["H"] - err["B"]) / 2)**2
    diff = {k: sq["mix"] - sq[k] for k in ("H", "fee", "B")}
    feed.require(np.allclose(-diff["H"], averaging + advantage, rtol=1e-12, atol=1e-8),
                 "Тождество MSE по месяцам")
    slack = abs(err["mix"]) - loss
    feed.require(np.all(slack + feed.EPS * _BP >= -1e-10), "Нарушена граница потери")
    release = Release()
    release.controls(rows, gain)
    for k in err:
        release.add("mse_" + k, sq[k], 2)
        release.add("bias_" + k, err[k], 1)
        release.add("mae_" + k, abs(err[k]), 1)
    for k in diff:
        release.add("delta_" + k, diff[k], 2)
    release.add("averaging", averaging, 2)
    release.add("component", advantage, 2)
    for label, mask in (("same", ~switched), ("changed", switched)):
        release.add("delta_H_" + label, np.where(mask, diff["H"], 0.0), 2)
    release.add("regret", loss, 1)
    release.add("wrong_H", wrong_h, 1)
    release.add("wrong_B", wrong_b, 1)
    release.add("gain_by_H", gain, 1)
    # Постоянный допуск не создает опору для публикации зазора
    release.add("slack", slack, 1, constant=feed.EPS * _BP)

    for length in (6, 3, 12):
        indices = block_indices(len(rows), length)
        for key, series, power in [("delta_" + k, v, 2) for k, v in diff.items()] + [
                ("gain_by_H", gain, 1)]:
            limits, evidence = bounds(series, indices)
            if length == 6 and key == "delta_H":
                check_main(rows, _primary(sq, loss, limits))
            release.interval(key, power, length, limits, evidence)
    return dict(scope=scope, counts=counts, estimates=release.estimates,
                intervals=release.intervals, status="PASS", independent_policy="UNKNOWN",
                execution="UNKNOWN")


def main():
    root, out, data = map(Path, sys.argv[1:])
    if root.resolve() != Path(__file__).resolve().parents[5] or root.resolve() in out.resolve().parents:
        raise ValueError("Нужны корень копии и новый внешний каталог")
    out.mkdir(parents=True, exist_ok=False)
    result = protect_oracle(analyze(tuple(feed.walk(data))))
    for table in ("estimates", "intervals"):
        records = result[table]
        with (out / (table + ".csv")).open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=list(records[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8")
    (out / "section.md").write_text(section(result).strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
