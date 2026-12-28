"""Датированные состояния M и два представления сценарной матрицы"""

from decimal import Decimal as D, localcontext
from fractions import Fraction as F
import gzip
from itertools import islice
import json
from math import isfinite
from pathlib import Path
import runpy
from types import SimpleNamespace


HQ_DIR = "research/hq_reviews/r16"
STATE_MODULE = "research/mop_dynamic_policy/lot_boundary_n2/state.py"
SCENARIOS_MODULE = "research/mop_dynamic_policy/scenarios.py"
PUBLIC_M2_STEPS = "archive/s09/S09_M2/steps.jsonl"
M2_TAPE = f"{HQ_DIR}/M2_work/identity.json.gz"
M2_BOOK = f"{HQ_DIR}/M2_work/run/identity.json"
JANUARY = "2020-01-31"
ROWS = 60
NAMES = 16


def require(ok, message):
    if not ok:
        raise ValueError(message)


def archived_states(root, n2, book, forecasts, ranks):
    rule = n2.read_json(root, n2.LEDGER_RULE)
    require((rule["first_session"], rule["last_signal"], rule["cash_interest_rate"]) ==
            (n2.ORIGIN, n2.LAST_SIGNAL, "0"), "Изменены календарь или денежное правило")
    calendar = {row["session_date"]: row for row in n2.csv_prefix(root, n2.SESSIONS, "session_date")}
    days = tuple(day for day, row in calendar.items() if row["monthly_signal_at_utc"])
    require(len(days) == 12 and days[:2] == (n2.ORIGIN, JANUARY) and days[-1] == n2.LAST_SIGNAL and
            tuple(book["signals"]) == days and
            (book["order_policy"], book["forecast"], book["method"]) == ("standard", "history", "markowitz"),
            "Нужны ровно 12 архивных сигналов M")
    universe = {}
    for day in days:
        forecast, rank = forecasts[day], ranks[day]
        ids = forecast["ids"]
        require(ids == rank["ids"] and len(ids) == len(set(ids)) == NAMES and
                len(rank["tickers"]) == NAMES and forecast["last_train_exit"] < day and
                rank["matched"] == len(rank["ranks"]) == len(rank["complete_intervals"]) == ROWS and
                rank["probability_per_row"] == 1 / ROWS and
                all(end < day for _, _, end in rank["complete_intervals"]),
                f"Неполная или поздняя поддержка сценариев {day}")
        universe[day] = tuple(ids)

    ids = {sid for names in universe.values() for sid in names}
    ids.update(sid for day, sid, *_ in book["fills"] if n2.ORIGIN <= day < n2.LAST_SIGNAL)
    ids.update(sid for day in days for sid in book["signals"][day]["targets"])
    releases = {row["trade_date"]: row["candidate_first_open_with_proceeds"]
                for row in n2.csv_prefix(root, n2.RELEASES, "trade_date")}
    selected, actions = n2.dated_inputs(root, ids)
    references = n2.signal_inputs(root, days, ids)
    with localcontext(n2.CTX):
        return n2.reconstruct("M", book, rule, calendar, releases, selected, actions, references, universe)


def first_m2_inputs(root, hq, book, states):
    pin = hq.PINS
    tape = json.loads(gzip.decompress(hq.load(root / M2_TAPE, pin["identity_tape"])))
    m2 = json.loads(hq.load(root / M2_BOOK, pin["identity_book"]))
    steps = hq.load(root / PUBLIC_M2_STEPS, pin["m2_files"]["steps.jsonl"])
    before = list(islice((step for line in steps.splitlines()
                          if (step := json.loads(line))["step"] == "solve_before"), 2))
    earliest = tuple(state["day"] for state in states[:2])
    require(len(before) == 2 and
            [(step["label"], step["number"], step["day"]) for step in before] ==
            [("identity", i, day) for i, day in enumerate(earliest, start=1)],
            "Первые два аргумента журнала M2 не соответствуют календарю")
    expected = {step["day"]: step["argument_sha256"] for step in before}
    require(expected == pin["first_inputs"], "Журнал M2 расходится с хешами HQ")

    archive_daily = [row for row in book["daily"] if row["date"] <= JANUARY]
    m2_daily = [row for row in m2["daily"] if row["date"] <= JANUARY]
    require(len(archive_daily) == len(m2_daily) == 22 and archive_daily == m2_daily and
            archive_daily[-1]["date"] == JANUARY, "Дневные состояния до 31.01 расходятся")
    for state in states[:2]:
        day = state["day"]
        m2_signal = m2["signals"][day]
        require(state["held"] == {sid: D(qty) for sid, qty in m2_signal["positions"].items()} and
                (state["cash"], state["unsettled"], state["receivables"], state["nav"]) ==
                tuple(D(m2_signal[key]) for key in ("settled_cash_usd", "unsettled_sales_usd",
                                                    "dividend_receivables_usd", "nav_usd")),
                f"Архив и M2 расходятся до подачи {day}")
        quotes = [(sid, D(str(value))) for stamp, sid, value, _ in tape["marks"]
                  if stamp == day and sid in state["held"]]
        require(len(quotes) == len(state["holding_marks"]) and dict(quotes) == state["holding_marks"],
                f"Отметки удержаний из S04 и M2 расходятся {day}")
    require(len(states[1]["held"]) == 11, "Январская сверка ожидает 11 удержаний")
    return expected, {day: tape["study"][day] for day in earliest}


def current_weights(state, context):
    ids = (*state["universe"], *sorted(state["held"].keys() - set(state["universe"])))
    require(state["nav"] > 0 and all(state["marks"][sid] > 0 for sid in ids),
            f"Неположительная оценка {state['day']}")
    exact = {sid: F(state["held"].get(sid, 0)) * F(state["marks"][sid]) / F(state["nav"])
             for sid in ids}
    with localcontext(context):
        native = {sid: F(float(state["held"].get(sid, D(0)) * state["marks"][sid] / state["nav"]))
                  for sid in ids}
    require(all(v >= 0 for v in exact.values()) and sum(exact.values()) <= 1 and
            native == {sid: F(float(value)) for sid, value in exact.items()},
            f"Текущие доли расходятся при преобразовании в binary64 {state['day']}")
    return {"exact": exact, "binary64": native}


def interpolate_matrices(hq, forecast, rank, day):
    quantiles = forecast["forecasts"]["history"]
    ranks = rank["ranks"]
    require(len(quantiles) == NAMES and
            all(len(q) == 3 and all(isfinite(x) for x in q) and q[0] <= q[1] <= q[2] for q in quantiles) and
            all(len(row) == NAMES and all(0 <= u <= 1 for u in row) for row in ranks),
            f"Некорректная форма рангов или квантилей {day}")
    matrices = {
        tag: [[hq.interpolate(u, q, once) for u, q in zip(row, quantiles, strict=True)] for row in ranks]
        for tag, once in (("separate", False), ("once", True))
    }
    require(all(isfinite(x) and x >= -1 for matrix in matrices.values() for row in matrix for x in row),
            f"Доходность вне принятой модели {day}")
    return matrices


def check_native_matrices(root, hq, args, forecast, rank, current, extra):
    import numpy as np

    scenarios = runpy.run_path(str(root / SCENARIOS_MODULE))
    matrix = scenarios["build_scenarios"](
        np.asarray(rank["ranks"]), np.asarray(forecast["forecasts"]["history"]), left_scale=1,
    ).tolist()
    fingerprint = hq.argument(matrix, current, extra)
    return {
        "numpy": np.__version__,
        "matches": [tag for tag, reference in args.items() if fingerprint == reference],
        "argument_sha256": fingerprint,
    }


def load(root: Path, *, check_native=False):
    """Вызов после закрепленной проверки SHA-256 исходных файлов"""
    root = root.resolve()
    if not __debug__:
        raise ValueError("Нужны включенные проверки")
    n2 = SimpleNamespace(**runpy.run_path(str(root / STATE_MODULE)))
    hq = SimpleNamespace(**runpy.run_path(str(root / HQ_DIR / "kkt.py")))

    def json_of(path):
        return json.loads(hq.load(root / path, hq.PINS["files"][path]))

    book = json_of(n2.BOOKS)["branches"]["markowitz_standard"]
    rank_tape = json_of(n2.RANKS)
    forecast_tape = json_of(n2.FORECAST)
    require(forecast_tape["input_sha256"]["result.json"] == hq.PINS["files"][n2.RANKS],
            "Пакет прогнозов указывает другую версию рангов")
    forecasts, ranks = forecast_tape["signals"], rank_tape["signals"]
    states = archived_states(root, n2, book, forecasts, ranks)
    m2_args, m2_study = first_m2_inputs(root, hq, book, states)
    if check_native:
        hq.load(root / SCENARIOS_MODULE, hq.PINS["files"][SCENARIOS_MODULE])
    for state in states:
        day = state["day"]
        forecast, rank = forecasts[day], ranks[day]
        state["tickers"] = dict(zip(state["universe"], rank["tickers"], strict=True))
        state["current_weights"] = current_weights(state, n2.CTX)
        current = [float(weight) for weight in state["current_weights"]["binary64"].values()]
        extra = len(current) - NAMES
        matrices = interpolate_matrices(hq, forecast, rank, day)
        state["matrices"] = matrices
        args = {tag: hq.argument(matrix, current, extra) for tag, matrix in matrices.items()}
        differences = [abs(a - b) for row, other in zip(matrices["separate"], matrices["once"], strict=True)
                       for a, b in zip(row, other, strict=True)]
        checks = {
            "argument_sha256": args,
            "changed_cells": sum(delta > 0 for delta in differences),
            "max_cell_delta": max(differences),
        }
        if day in m2_args:
            ids, probability, archived_matrix = m2_study[day]
            require(tuple(ids) == state["universe"] and probability == [1 / ROWS] * ROWS and
                    hq.argument(archived_matrix, current, extra) == args["separate"] == m2_args[day],
                    f"Раздельное округление не восстанавливает первые аргументы M2 {day}")
            checks["m2"] = {"argument_sha256": m2_args[day], "matrix_and_pre_submission_state_matched": True}
            if day == JANUARY:
                checks["m2"]["common_daily_rows_through_january"] = 22
            if check_native:
                checks["native"] = check_native_matrices(root, hq, args, forecast, rank, current, extra)
        state["input_checks"] = checks
    return states
