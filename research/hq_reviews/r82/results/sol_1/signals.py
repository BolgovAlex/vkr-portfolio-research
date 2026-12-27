"""Датированный статический срез и парная чувствительность истории"""

import csv
from datetime import date
from decimal import Decimal, localcontext
from importlib import import_module
from itertools import permutations
import json

from adapter import r59, r59_account, scenarios, schedule


PAIR_FIELDS = ("year", "signal", "method", "mode", "source", "destination", "sd_bp", "sd_no_cov_bp", "sd_delta_bp")
MARK_FIELDS = ("year", "signal", "security_id", "ordinal", "rows", "status", "reason", "cents", "depends_if")
MATRIX_FIELDS = ("year", "signal", "method", "mode", "sha256", "expected_sha256",
                 "last_train_exit", "last_interval_end", "replaced", "status", "reason")
DECIMALS = 14
moments = import_module(f"{r59.__package__}.solver.certificate").moments


def read_json(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError(f"{path.name}: повтор ключа JSON")
        return result

    def finite_only(value):
        raise ValueError(f"{path.name}: нечисловое значение {value}")

    return json.loads(path.read_bytes(), object_pairs_hook=unique, parse_constant=finite_only)


def signal_snapshot(year, signal, forecast_path, marks_path):
    """Выдать history и отметки одного сигнала отдельно от операций счета"""
    key = f"{year}/{signal}"
    slot = schedule().get((year, signal))
    if slot is None:
        return dict(status="STOP", issues=[dict(key=key, reason="дата вне сигналов старта")])

    entry = read_json(forecast_path).get(signal, {}).get("history")
    if entry is None:
        return dict(status="UNKNOWN", issues=[dict(key=key, reason="нет снимка history")])
    try:
        forecast = entry["forecast"]
        active = forecast["ids"]
        if (forecast["signal"] != signal or set(forecast["forecasts"]) != {"history"}
                or not isinstance(active, list) or len(active) != 16
                or any(not isinstance(sid, str) or not sid for sid in active) or len(set(active)) != 16):
            raise ValueError("сигнал, метод или состав не совпадают")
        expected_hashes = entry["matrix_sha256"]
        if not isinstance(expected_hashes, dict):
            raise ValueError("нет описи матриц")
        observed_dates = [forecast["last_train_exit"], *forecast["training_dates"]]
        observed_dates.extend(day for interval in forecast["intervals"] for day in interval)
        if any(date.fromisoformat(day).isoformat() != day or day >= signal for day in observed_dates):
            raise ValueError("история включает дату сигнала или будущую дату")
    except (TypeError, KeyError, ValueError) as error:
        return dict(status="STOP", issues=[dict(key=key, reason=str(error))])

    with marks_path.open(encoding="utf-8", newline="") as stream:
        chosen = [row for row in csv.DictReader(stream) if (row["year"], row["signal"]) == (year, signal)]
    by_id = {row["security_id"]: row for row in chosen}
    if len(by_id) != len(chosen):
        return dict(status="STOP", issues=[dict(key=key, reason="повтор ключа сигнальной отметки")])
    numbered = {row["security_id"]: row["ordinal"] for row in chosen if row["ordinal"]}
    if any(sid not in active or ordinal != str(active.index(sid) + 1) for sid, ordinal in numbered.items()):
        return dict(status="STOP", issues=[dict(key=key, reason="порядок активных отметок отличается от прогноза")])

    marks, issues = [], []
    for sid in active + sorted(by_id.keys() - set(active)):
        row = by_id.get(sid)
        is_active = sid in active
        if row is None:
            row = dict(year=year, signal=signal, security_id=sid, ordinal=str(active.index(sid) + 1),
                       rows="", status="UNKNOWN", reason="MISSING_ROW", cents="")
        if is_active and not row["ordinal"]:
            return dict(status="STOP", issues=[dict(key=f"{key}/{sid}", reason="нет активного номера")])
        value = row["cents"]
        if row["status"] == "CONDITIONAL":
            if row["rows"] != "1" or not value.isascii() or not value.isdecimal() or int(value) <= 0:
                return dict(status="STOP", issues=[dict(key=f"{key}/{sid}", reason="неверная ценовая отметка")])
        elif row["status"] not in ("UNKNOWN", "STOP") or value:
            return dict(status="STOP", issues=[dict(key=f"{key}/{sid}", reason="противоречие статуса и отметки")])
        if is_active and row["status"] != "CONDITIONAL":
            issues.append(dict(key=f"{key}/{sid}", reason=row["reason"], status=row["status"]))
        marks.append(dict(row, depends_if="ACTIVE_ON_SIGNAL" if is_active else "HELD_POSITIVE_ON_SIGNAL"))
    status = "STOP" if any(item["status"] == "STOP" for item in issues) else "UNKNOWN" if issues else "OK"
    return dict(year=year, signal=signal, next_session=slot["next_session"], replaced=slot["replaced"],
                forecast=forecast, matrix_sha256=expected_hashes, marks=marks, status=status, issues=issues)


def bp_sd(variance):
    return (Decimal(variance.numerator) / Decimal(variance.denominator)).sqrt() * 100


def pair_statistics(covariance, names, base):
    rows, peak = [], None
    with localcontext() as context:
        context.prec = 70
        for i, j in permutations(range(len(names)), 2):
            v_source, v_destination, cov = covariance[i][i], covariance[j][j], covariance[i][j]
            sum_var = v_source + v_destination
            var_delta = sum_var - 2 * cov
            sd, sd_no_cov = bp_sd(var_delta), bp_sd(sum_var)
            diff = sd - sd_no_cov
            row = dict(base, source=names[i], destination=names[j], sd_bp=f"{sd:.{DECIMALS}f}",
                       sd_no_cov_bp=f"{sd_no_cov:.{DECIMALS}f}", sd_delta_bp=f"{diff:.{DECIMALS}f}")
            rows.append(row)
            if peak is None or abs(diff) > peak[0]:
                peak = abs(diff), dict(row, variance_source=str(v_source), variance_destination=str(v_destination),
                                       covariance=str(cov), variance_delta=str(var_delta),
                                       variance_no_cov=str(sum_var), covariance_term=str(-2 * cov),
                                       covariance_decimal=f"{Decimal(cov.numerator) / Decimal(cov.denominator):.16f}")
    return rows, peak


def audit_matrices(year, signal, snapshot):
    checks, pairs, maxima = [], [], []
    base = dict(year=year, signal=signal, method="history")
    if "forecast" not in snapshot:
        return ([dict(base, mode=mode, status=snapshot["status"], reason=snapshot["issues"][0]["reason"])
                 for mode in r59_account.INTERPOLATIONS], pairs, maxima)
    forecast = snapshot["forecast"]
    try:
        names, matrices = scenarios.build(forecast, signal, forecast["ids"])
    except (TypeError, KeyError, ValueError) as error:
        return ([dict(base, mode=mode, status="STOP", reason=str(error))
                 for mode in r59_account.INTERPOLATIONS], pairs, maxima)
    for mode in r59_account.INTERPOLATIONS:
        matrix = matrices[mode]
        expected = snapshot["matrix_sha256"].get(mode)
        actual = r59_account.matrix_hash(matrix)
        status = "OK" if expected == actual else "UNKNOWN" if expected is None else "STOP"
        reason = "нет закрепленного хеша" if expected is None else "хеш матрицы отличается" if status == "STOP" else ""
        checks.append(dict(base, mode=mode, sha256=actual, expected_sha256=expected,
                           last_train_exit=forecast["last_train_exit"],
                           last_interval_end=max(interval[-1] for interval in forecast["intervals"]),
                           replaced=snapshot["replaced"], status=status, reason=reason))
        if status == "OK":
            _, _, covariance = moments(matrix, names)
            records, max_record = pair_statistics(covariance, names, dict(base, mode=mode))
            pairs.extend(records)
            maxima.append(max_record)
    return checks, pairs, maxima
