"""Читает только закрепленные годовые журналы R77 и связывает сохраненные заявки"""

import csv
import gzip
import io
import json
from fractions import Fraction
from hashlib import sha256
from typing import Any


BASE_SHA = "b212f4b1cd87c72b07c805b5fd9db9b253133f83"
ROLE_SHA256 = "f1bc0d436f98236df3058ac344da48fa8bb4ac93dcda257ad7299d27e9ba43f3"
CYCLE = "research/hq_reviews/r77"
MANIFEST = f"{CYCLE}/role.sha256"
CALENDAR = "research/hq_reviews/r71/layout/sessions.csv"
M04 = f"{CYCLE}/m04"
RECORD = f"{M04}/record"
MODELS = ("H", "B", "M")
REGIMES = ("0", "1", "2")
PATH_KEYS = tuple((regime, model) for regime in REGIMES for model in MODELS)
PATH_FILES = {(regime, model): f"{RECORD}/{regime}_year_{model}.json.gz" for regime, model in PATH_KEYS}
INPUTS = (CALENDAR, f"{CYCLE}/CONTRACT.md", f"{CYCLE}/HQ_REVIEW_R77.md", f"{M04}/RESULT.md",
          f"{M04}/paths.csv", f"{M04}/exits.csv", f"{RECORD}/manifest.json", f"{RECORD}/risk.json",
          f"{RECORD}/totals.json", *PATH_FILES.values())
START_MICRO = 100_000 * 1_000_000
CENT_MICRO = 10_000
FEE_BP = 3


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def input_bytes(repo):
    manifest = (repo / MANIFEST).read_bytes()
    require(sha256(manifest).hexdigest() == ROLE_SHA256, "Изменилась опись R77")
    checks = {}
    for line in manifest.decode("utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        require(name not in checks, f"Повтор в описи {name}")
        checks[name] = digest
    data = {}
    for name in INPUTS:
        raw = (repo / name).read_bytes()
        require(sha256(raw).hexdigest() == checks.get(name), f"Хеш входа расходится с R77 {name}")
        data[name] = raw
    journal = json.loads(data[f"{RECORD}/manifest.json"])
    for path in PATH_FILES.values():
        name = path.removeprefix(RECORD + "/")
        require(checks[path] == journal.get(name), f"Хеш входа расходится с журналом {name}")
    return data, {MANIFEST: ROLE_SHA256, **{name: checks[name] for name in INPUTS}}


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"))))


def index(rows, columns, label):
    result = {}
    for row in rows:
        key = tuple(row[column] for column in columns)
        require(key not in result, f"Повтор ключа {key} в {label}")
        result[key] = row
    return result


def indexed_phase(segment, phase):
    selected = (row for row in segment["prices"]["records"] if row.get("phase") == phase)
    return index(selected, ("security_id",), f"цены фазы {phase}")


def projection(row, expected, key):
    if row is None:
        return None
    status = row.get("status", "OK")
    if status == "UNKNOWN":
        return None
    require(status == "OK", f"Недопустимый статус цены {key}")
    nominal, value, scale = (row.get(field) for field in ("nominal_cents", "cents", "scale"))
    if nominal is None or value is None or scale is None:
        return None
    require(type(nominal) is int and nominal > 0 and type(value) is int and value == expected,
            f"Не совпала сохраненная цена {key}")
    require(isinstance(scale, str), f"Не задан точный масштаб {key}")
    factor = Fraction(scale)
    require(factor > 0 and round(nominal * factor) == expected, f"Неверная проекция цены {key}")
    digest = row.get("source_sha256")
    require(isinstance(digest, str) and len(digest) == 64 and all(char in "0123456789abcdef" for char in digest),
            f"Неверный отпечаток цены {key}")
    return nominal, scale, digest


def submitted_row(regime, model, obs, order, fill, mark):
    signal, day, issue = obs["signal"], obs["date"], order["security_id"]
    key = f"{regime}/{model}/{signal}/{day}/{issue}"
    change, filled = order["change"], fill["filled"]
    limit, close, fee = order["limit_cents"], fill["price_cents"], fill["fee_micro"]
    required_exit = order["required_exit"]
    require(type(change) is int and change != 0 and type(filled) is int and filled in (0, change) and
            type(required_exit) is bool and fill["required_exit"] is required_exit and fill["change"] == change,
            f"Расходятся подача и исполнение {key}")
    require(all(type(value) is int and value > 0 for value in (mark, limit, close)), f"Некорректная цена {key}")
    require(not required_exit or (change < 0 and order["held"] == -change), f"Не подтвержден полный выход {key}")
    limit_pass = close <= limit if change > 0 else close >= limit
    require(bool(filled) == limit_pass and type(fee) is int and fee == FEE_BP * abs(filled) * close and
            (filled or fill.get("release") is None), f"Конфликт лимита, комиссии или отказа {key}")
    return {"regime": regime, "model": model, "signal": signal, "date": day, "security_id": issue,
            "shares": abs(change), "change": change, "filled": filled, "required_exit": required_exit,
            "side": "buy" if change > 0 else "sell", "mark_cents": mark, "limit_cents": limit, "close_cents": close,
            "fee_micro": fee, "gross_micro": CENT_MICRO * abs(filled) * close,
            "base_micro": CENT_MICRO * abs(filled) * mark, "drift_micro": CENT_MICRO * filled * (close - mark)}


def blocked_prices(row, signal_phase, execution_phase):
    issue = row["security_id"]
    mark = projection(signal_phase.get((issue,)), row["mark_cents"], (row["signal"], issue, "signal"))
    close = projection(execution_phase.get((issue,)), row["close_cents"], (row["date"], issue, "execution"))
    mark_nominal, mark_factor, mark_hash = mark or (None, None, None)
    close_nominal, close_factor, close_hash = close or (None, None, None)
    row.update(nominal_mark_cents=mark_nominal, nominal_close_cents=close_nominal,
               signal_scale=mark_factor, execution_scale=close_factor,
               signal_source_sha256=mark_hash, execution_source_sha256=close_hash,
               price_attribution_status="OK" if mark is not None and close is not None else "UNKNOWN")


def read_path(raw, regime, model, path, calendar) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    record = json.loads(gzip.decompress(raw))
    label = f"{regime}/{model}"
    require(record["initial"]["model"] == model and record["initial"]["nav_micro"] == START_MICRO,
            f"Неверная принадлежность или стартовая база {label}")
    observations = record["observations"]
    count = int(path["sessions"])
    require(count > 0 and [(o["signal"], o["date"]) for o in observations] == calendar[:count] and
            observations[-1]["date"] == path["last_verified"], f"Расходится сохраненная граница {label}")
    first_session = {}
    for signal, day in calendar:
        first_session.setdefault(signal, day)
    signals = index(record["signals"], ("signal",), f"пакеты {label}")
    require(set(signals) == {(o["signal"],) for o in observations} and len(signals) == int(path["signals"]),
            f"Пакеты расходятся с календарем {label}")

    rows = []
    for obs in observations:
        signal, day = obs["signal"], obs["date"]
        payload = obs["record"]["payload"]
        orders = payload["orders"]
        market = payload["market"]
        fills = market["fills"]
        require(market["status"] == "OK" and market["real_execution"] == market["observed_slippage"] == "UNKNOWN",
                f"Статус условной цены расходится с контрактом {label}/{day}")
        if day != first_session[signal]:
            require(not (orders or fills), f"Подача вне первой сессии {label}/{day}")
            continue
        source = signals[(signal,)]
        packet = source["decision_row"]["payload"]["packet"]
        order_index = index(orders, ("security_id",), f"подача {label}/{day}")
        packet_index = index(packet["orders"], ("security_id",), f"пакет {label}/{day}")
        fill_index = index(fills, ("security_id",), f"исполнение {label}/{day}")
        require(packet["status"] == "OK" and order_index == packet_index and fill_index.keys() == order_index.keys(),
                f"Пакет, подача и исполнение расходятся {label}/{day}")
        blocked = []
        for key, order in sorted(order_index.items()):
            row = submitted_row(regime, model, obs, order, fill_index[key], packet["marks_cents"].get(key[0]))
            rows.append(row)
            if row["required_exit"] and not row["filled"]:
                blocked.append(row)
        if blocked:
            mark_prices = indexed_phase(source, "signal")
            exec_prices = indexed_phase(obs, "execution")
            for row in blocked:
                blocked_prices(row, mark_prices, exec_prices)

    refusals = [row for row in rows if not row["filled"]]
    blocked = [row for row in refusals if row["required_exit"]]
    complete = path["status"] == "COMPLETE"
    if complete:
        require(not blocked and "local" not in record and bool(path["terminal_micro"]) and
                record["end"]["completed"] == len(calendar) == count,
                f"Неверная отметка завершения {label}")
    else:
        local = record["local"]
        require("end" not in record and not path["terminal_micro"] and path["status"] == local["reason"] == "REQUIRED_EXIT"
                and local["status"] == "UNKNOWN" and local["terminal_micro"] is None and local["completed"] == count and
                local["blocked_at"] == local["last_verified"] == path["last_verified"] and
                bool(blocked) and {row["date"] for row in blocked} == {path["last_verified"]} and
                {row["security_id"] for row in blocked} == set(local["evidence"]),
                f"Отказы не совпадают с границей остановки {label}")
    expected = {"orders": len(rows), "rejected": len(refusals), "unfilled_exits": len(blocked),
                "cost_micro": sum(row["fee_micro"] for row in rows), "gross_micro": sum(row["gross_micro"] for row in rows)}
    require(all(value == int(path[name]) for name, value in expected.items()), f"Расходятся количества или расходы {label}")
    return rows, {"regime": regime, "model": model, "status": path["status"], "sessions": count,
                  "last_verified": path["last_verified"], "terminal_status": "OK" if complete else "UNKNOWN"}
