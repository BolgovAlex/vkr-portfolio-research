"""Публикация сводных оценок с защитой разностей и границ интервалов"""

from math import isclose, log

import numpy as np

from r144.results.astra.api import _BP, _mean
from r144.feed import EPS


class Release:
    def __init__(self):
        self.estimates = []
        self.intervals = []
        self._shown = {1: [], 2: []}

    def controls(self, rows, switched_gain):
        # Соседние итоги сравнения действий могут появиться в общей главе
        mix_b = np.array([r["choice"]["mix"] == "B" for r in rows])
        d = np.array([r["d"] for r in rows]) * _BP
        selected = np.where(mix_b, d, 0.0)
        self._shown[1].extend([selected, selected - d])
        for direction in (mix_b, ~mix_b):
            self._shown[1].append(np.where(direction, switched_gain, 0.0))
        for control in ("B", "fee"):
            b = np.array([r["choice"][control] == "B" for r in rows])
            self._shown[1].append(selected - np.where(b, d, 0.0))
        against_m = [(log(r["g"][r["choice"]["mix"]]) - log(r["g"]["M"])) * _BP
                     for r in rows]
        self._shown[1].append(np.array(against_m))

    def _value(self, data, power, constant=0.0):
        # Вклад месяца хранится до деления на общий знаменатель
        cutoff = EPS * _BP**power
        support = int(np.count_nonzero(np.abs(data) > cutoff))
        if support < 5:
            return None, support, "SUPPRESSED"
        for other in self._shown[power]:
            for residual in (other - data, other + data):
                if np.any(residual) and np.count_nonzero(abs(residual) > cutoff) < 5:
                    return None, support, "SUPPRESSED"
        self._shown[power].append(data)
        return round(_mean(data) + constant, 9), support, "OK"

    def add(self, key, data, power, constant=0.0):
        mean, support, status = self._value(data, power, constant)
        self.estimates.append(dict(measure=key, unit="log_bp" if power == 1 else "log_bp_squared",
                                   mean=mean, support=support, status=status))

    def interval(self, key, power, length, limits, evidence):
        row: dict = dict(measure=key, unit="log_bp" if power == 1 else "log_bp_squared", block=length)
        for side, limit, terms in zip(("low", "high"), limits, evidence, strict=True):
            if not isclose(limit, _mean(terms), rel_tol=1e-11, abs_tol=1e-8):
                raise ValueError("Разложение процентиля")
            value, support, status = self._value(terms, power)
            row[side] = round(limit, 9) if value is not None else None
            row[side + "_support"] = support
            row[side + "_status"] = status
        if row["low"] is None or row["high"] is None:
            row["sign"] = "UNKNOWN"
        else:
            row["sign"] = "NEGATIVE" if limits[1] < 0 else "POSITIVE" if limits[0] > 0 else "UNCLEAR"
        self.intervals.append(row)


def section(result):
    estimates = {r["measure"]: r["mean"] for r in result["estimates"]}
    main = {r["measure"]: r for r in result["intervals"] if r["block"] == 6}
    title = "### Помогает ли более точный прогноз выбрать структуру Келли"
    if None in estimates.values() or any(r["sign"] == "UNKNOWN" for r in main.values()):
        return title + "\n\nЧасть оценок скрыта по правилу опоры. Доступные результаты приведены в таблицах"
    return title + f"\n\nНа {result['scope']['months']} переходах разность MSE смеси и H равна {estimates['delta_H']:.4f} в квадрате логарифмического базисного пункта"
