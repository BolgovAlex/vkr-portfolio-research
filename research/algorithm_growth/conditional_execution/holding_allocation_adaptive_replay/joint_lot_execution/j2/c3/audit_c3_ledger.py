#!/usr/bin/env python3
"""Independent C3 July cash ledger and M05 package check, with no keeper."""
import argparse
from collections import Counter, defaultdict
import csv
from decimal import Decimal as D, localcontext
import gzip
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

AREA = Path("research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution")
REVISION = "3dccc0e80b4bf016c3c5bc487a6864156e1df8bc"
MANIFEST = "98264fb57a71657d000af4a720d9b8dd8751ad44d496afe312f72cbb6bb5407f"
C21 = "8e35e9dd96a7da7f4bf021bee29f1de5b16c0b5ea699c963a6632ad82cbcd1c7"
A3 = {
    "attempt.json": "b6354878aeaf59ca31bec825d2a25f5bd9362aebd1de59c191530c6edc7a3564",
    "first-decision.json": "8fe94183c53b4d78fb03373c6b9655e6b6f3226ac426d586e15020bcfd0cbf44",
    "common-book.json": "070e5a15fee7ddbb4f5c8511d0c91a6ee2e799e6bf079c89b5b4e4bcfcd9a631",
    "second-decision.json": "158cb9b142292835204b2d9105b8e8c3909f178d2b91a59875b648a4c0367b07",
    "result.json": "f249f3a00d8612706447cd10ca287dbe1388372ab27b2ce2277a1539766edc90",
}
FREEZE = frozenset(A3) | {"second-inputs.json", "second-window.npy", "second-admission.json", "candidates.jsonl"}
FIRST, EXECUTION, LAST = "2021-06-30", "2021-07-01", "2021-07-30"
ORIGIN = "2020-12-31"
FEE = D("0.0003")
MARK = "nominal_close_candidate_usd"
MARKS = "research/data_foundation/s04/development_daily_paths.parquet"
EVENTS = "research/data_foundation/s04/development_path_events.parquet"
CORRECTIONS = "research/s04_close_acceptance/dividend_corrections.parquet"
CALENDAR = "data/long_history/market/sessions.csv"
BENCH = "data/release_v1/market_inputs/benchmark_daily.csv"
REGIME = "research/algorithm_growth/annual_joint_caps/calibration.json"
VOLUME = "research/s04_close_acceptance/status/daily_volume_matches.csv.gz"
HALTS = "research/s04_close_acceptance/status/known_execution_halts.csv"
GAPS = "research/s04_close_acceptance/terminal/s04_nonterminal_bar_gaps.csv"
R2 = "research/s04_cash_continuity"
R3 = "research/s04_evidence_r3"
R4 = "research/s04_evidence_r4"
SETTLEMENT = "research/s04_next/trade_dates.csv"
SIGNALS = "research/stage_close/s04_causal/nominal_signal_marks.parquet"


class Discrepancy(RuntimeError):
    """First failed comparison without naming individual instruments."""


def require(condition, context):
    if not condition:
        raise Discrepancy(context)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify_files(root, files):
    for name, value in files.items():
        require(len(value) == 64 and digest(root / name) == value, f"SHA-256: {name}")


def frozen_pin(frozen, pin, pin_sha):
    require(digest(pin) == pin_sha, "SHA-256 внешнего списка")
    receipt = read_json(pin)
    require(receipt["format"] == "p37-c3-external-freeze-pins-v1"
            and receipt["launch_commit"] == REVISION, "происхождение внешнего списка")
    files = receipt["files_sha256"]
    sizes = receipt["bytes_by_file"]
    require(set(files) == set(sizes) == FREEZE, "состав внешнего списка")
    require(all((frozen / name).stat().st_size == sizes[name] for name in files), "размер во внешнем списке")
    verify_files(frozen, files)
    return files


def read_json(path):
    return json.loads(path.read_bytes())


class Sources:
    def __init__(self, repo, engine):
        self.repo, self.engine = repo, engine
        self.manifest = read_json(repo / AREA / "manifest.json")["inputs_sha256"]
        self.checked = {}

    def pinned(self, name, repo=False):
        root, key = (self.repo, "$REPO") if repo else (self.engine, "$ENGINE")
        full_key = f"{key}/{name}"
        path = root / name
        if full_key not in self.checked:
            actual = digest(path)
            require(actual == self.manifest[full_key], f"SHA-256 источника {name}")
            self.checked[full_key] = actual
        return path


def rows_csv(path, date_field, lower, upper):
    """Filter the ISO key in bytes before decoding any quote or event fields."""
    low, high = lower.encode(), upper.encode()
    opener = gzip.open if path.suffix == ".gz" else Path.open
    with opener(path, "rb") as stream:
        header = next(stream).decode("utf-8-sig")
        index = next(csv.reader([header])).index(date_field)
        header_rows = next(csv.reader([header]))
        for line in stream:
            fields = line.rstrip(b"\r\n").split(b",", index + 1)
            require(len(fields) > index, f"формат даты {path.name}")
            stamp = fields[index].strip(b'"')[:10]
            if low <= stamp <= high:
                row = next(csv.reader([line.decode("utf-8")]))
                require(len(row) == len(header_rows), f"формат CSV {path.name}")
                yield dict(zip(header_rows, row, strict=True))


def parquet_slice(path, columns, keys, lower=FIRST, upper=LAST, date_field="date"):
    rows = pd.read_parquet(
        path, columns=columns, filters=[
            (date_field, ">=", pd.Timestamp(lower)),
            (date_field, "<=", pd.Timestamp(upper)),
            ("security_id", "in", list(keys)),
        ]
    )
    require(rows[date_field].between(pd.Timestamp(lower), pd.Timestamp(upper)).all(),
            f"граница выдачи {path.name}")
    return rows


def factor_marks(sources, keys):
    sessions = [r["date"] for r in rows_csv(sources.pinned(CALENDAR), "date", ORIGIN, LAST)]
    require(sessions[0] == ORIGIN and sessions[-1] == LAST
            and sessions == sorted(set(sessions)), "календарь фактора")
    benchmark = {r["date"]: float(r["adjusted_close"]) for r in
                 rows_csv(sources.pinned(BENCH), "date", ORIGIN, LAST)}
    accepted = read_json(sources.pinned(REGIME, repo=True))
    donor = accepted["regimes"][1]
    require(donor["id"] == 1 and donor["through"] < "2017", "датировка донора")
    scales = {
        day: level / (benchmark[day] / benchmark[ORIGIN])
        for day, level in zip(sessions, donor["levels"][:len(sessions)], strict=True)
        if FIRST <= day <= LAST
    }

    cols = ("signal_date", "security_id", "date")
    daily = parquet_slice(sources.pinned(MARKS), [*cols, MARK], keys)
    require(not daily.duplicated(list(cols)).any(), "повтор якоря цены")
    require((daily.signal_date < daily.date).all(), "цена до сигнала якоря")
    daily = daily.sort_values(list(cols)).drop_duplicates(["date", "security_id"], keep="last")
    native = {(str(row.date.date()), row.security_id): getattr(row, MARK)
              for row in daily.itertuples(index=False)}
    anchor = {(row.date, row.security_id, row.signal_date)
              for row in daily.itertuples(index=False)}
    overlays = Counter()

    def overlay(path, price_field, *, new=False):
        for row in rows_csv(sources.pinned(path), "date", FIRST, LAST):
            if row["security_id"] not in keys or not row[price_field]:
                continue
            key = row["date"], row["security_id"]
            value = float(row[price_field])
            require(np.isfinite(value) and value > 0, f"неположительная цена {path}")
            require((key not in native) if new else
                    key in native and pd.isna(native[key]), f"пересечение цен {path}")
            native[key] = value
            overlays[path] += 1

    overlay(GAPS, "cta_consolidated_close_usd")
    overlay(f"{R2}/exits/continuation_marks.csv", MARK, new=True)
    overlay(f"{R3}/market/xel_mark_overlay.csv", "nominal_close_usd")
    overlay(f"{R4}/aph/carried_marks.csv", "nominal_close_usd")
    marks = {
        (day, key): D(str(np.round(price * scales[day], 2)))
        for (day, key), price in native.items() if not pd.isna(price)
    }
    require(all(v > 0 for v in marks.values()), "неположительная приведенная цена")
    return scales, marks, anchor, dict(overlays)


def raw_events(sources, keys, anchors):
    names = ["signal_date", "security_id", "date", "event_type", "event_status",
             "cash_usd", "split_ratio", "payable_on", "basis_failure", "cash_failure",
             "source_symbol"]
    raw = parquet_slice(sources.pinned(EVENTS), names, keys)
    fixes = parquet_slice(sources.pinned(CORRECTIONS), names, keys)
    indexes = ["date", "security_id", "signal_date"]
    require(not raw.duplicated(indexes).any() and not fixes.duplicated(indexes).any(),
            "неоднозначное событие")
    corrected = {tuple(row[k] for k in indexes): row for row in fixes.to_dict("records")}
    require(set(corrected) <= set(raw.set_index(indexes).index), "событие коррекции без основы")
    rows = {}
    used_primary = 0

    def add(row):
        nominal = row["date"], row["security_id"]
        require(nominal not in rows, "неоднозначное принятое событие")
        rows[nominal] = row

    for row in raw.to_dict("records"):
        key = tuple(row[k] for k in indexes)
        if key not in anchors:
            continue
        if key in corrected:
            fix = corrected[key]
            require(row["cash_failure"] and not fix["cash_failure"], "причина коррекции права")
            row = fix
            used_primary += 1
        row["date"] = str(row["date"].date())
        add(row)

    for row in rows_csv(sources.pinned(f"{R2}/exits/continuation_events.csv"), "date", FIRST, LAST):
        if row["security_id"] in keys:
            for field in ("basis_failure", "cash_failure"):
                row[field] = row[field].lower() == "true"
            add(row)

    used_cash = Counter()
    for path in (f"{R2}/cash_overlay.csv", f"{R3}/cash/cash_overlay.csv"):
        for fix in rows_csv(sources.pinned(path), "date", FIRST, LAST):
            if fix["security_id"] not in keys:
                continue
            row = rows.get((fix["date"], fix["security_id"]))
            if (row is not None and row["source_symbol"] == fix["symbol"]
                    and not row["basis_failure"] and row["cash_failure"]
                    and row["event_type"] == "dividends"
                    and row["event_status"] == "unresolved_cash_amount_or_payment"):
                row.update(event_status="confirmed_nominal_cash_from_issuer",
                           payable_on=fix["pay_date"], cash_usd=fix["amount_usd"],
                           cash_failure=False)
                used_cash[path] += 1

    # A position affected by a July restored split would require its special tape.
    # Prove this is not the case before using the general nominal-price path.
    signals = parquet_slice(sources.pinned(SIGNALS), ["signal_date", "security_id", "source_symbol"],
                            keys, lower=FIRST, upper=FIRST, date_field="signal_date")
    symbols = set(signals.source_symbol) | {r["source_symbol"] for r in rows.values()}
    require(not any(row["source_symbol"] in symbols
                    for row in rows_csv(sources.pinned(f"{R2}/split_terms.csv"), "event_date", FIRST, LAST)),
            "июльское право требует отдельной реконструкции split_terms")
    require("CUSIP.67066G104" not in keys, "июльская переоценка NVDA требует отдельного правила")
    aon = read_json(sources.pinned(f"{R3}/cash/aon_2018_dividend_correction.json"))
    require(not (aon["security_id"] in keys and any(
        FIRST <= aon[field] <= LAST for field in ("superseded_archive_ex_date", "effective_ex_date")
    )), "непримененная коррекция AON")
    return rows, {"primary_cash": used_primary, "issuer_cash": dict(used_cash)}


def execution_inputs(sources, keys):
    fills_allowed = set()
    for row in rows_csv(sources.pinned(VOLUME), "day", EXECUTION, EXECUTION):
        key = row["security_id"]
        if key in keys:
            require(key not in fills_allowed and any(D(v) > 0 for k, v in row.items()
                    if k.endswith("_total_volume") and v), "положительный независимый объем")
            fills_allowed.add(key)
    halted = {row["security_id"] for row in rows_csv(sources.pinned(HALTS), "date", EXECUTION, EXECUTION)
              if row["security_id"] in keys and row["blocks_close"].lower() == "true"}
    for row in rows_csv(sources.pinned(f"{R2}/exits/exit_execution.csv"), "date", EXECUTION, EXECUTION):
        key = row["security_id"]
        if key not in keys:
            continue
        if row["blocks_close"].lower() == "true":
            halted.add(key)
        if row["sell_reference_supported"].lower() == "true" and row["positive_regular_session_volume"].lower() == "true":
            require(key not in fills_allowed, "дублирующая возможность исполнения")
            fills_allowed.add(key)
    release = [row["candidate_first_open_with_proceeds"] for row in
               rows_csv(sources.pinned(SETTLEMENT), "trade_date", EXECUTION, EXECUTION)]
    require(len(release) == 1 and release[0] > EXECUTION, "движение расчетов")
    return fills_allowed, halted, release[0]


def ledger(sources, book, first, second):
    require(first["signal"]["day"] == FIRST and second["signal"]["day"] == LAST
            and not first["signal"]["held"] and D(first["signal"]["cash"]) == D(100000)
            and D(first["signal"]["nav"]) == D(100000), "начальное состояние книги")
    orders = [(key, D(q), D(limit)) for key, q, limit in first["package"]["orders"]]
    keys = set(key for key, _, _ in orders)
    require(len(keys) == len(orders), "дублирующее поручение")
    scales, marks, anchors, overlays = factor_marks(sources, keys)
    events, event_sources = raw_events(sources, keys, anchors)
    allowed, halted, release = execution_inputs(sources, keys)
    daily = {r["date"]: r for r in book["daily"]}
    require(list(daily) == list(scales) and len(scales) == 22, "22 исходных закрытия")
    require(book["engine"]["unknown"] is None, "первая книга заблокирована")
    cash = peak = D(first["signal"]["cash"])
    held, claims, pending = {}, {}, defaultdict(D)
    fills, rights, statuses = [], [], {}
    gross = fees = D(0)
    states = {}
    for day in scales:
        prior_cash, prior_sales = cash, sum(pending.values(), D(0))
        sale_release = pending.pop(day, D(0))
        cash += sale_release
        cash_at_open = cash
        accrued = paid = buy_outflow = sales_new = D(0)
        for key in sorted(held):
            row = events.get((day, key))
            if row is None:
                continue
            q0, ratio, amount = held[key], D(str(row["split_ratio"])), D(str(row["cash_usd"]))
            require(not (row["basis_failure"] or row["cash_failure"]) and ratio > 0
                    and amount.is_finite() and amount >= 0, f"{day}: неопределенное право")
            held[key] *= ratio
            due = str(pd.Timestamp(row["payable_on"]).date()) if amount else None
            if amount:
                require(day <= due, f"{day}: дата оплаты права")
                claims[key, day] = due, q0 * amount
                accrued += q0 * amount
            rights.append((day, key, row["event_status"], row["event_type"], q0, ratio, amount, due))
        if day == EXECUTION:
            for key, qty, limit in orders:
                px, event = marks.get((day, key)), events.get((day, key))
                if key in halted:
                    status = "source_halt_at_close"
                elif key not in allowed:
                    status = "no_independent_positive_volume_on_session"
                elif px is None or (event and (event["basis_failure"] or event["cash_failure"]
                                               or D(str(event["split_ratio"])) != 1)):
                    status = "unknown_price_or_event"
                elif (qty > 0 and px > limit) or (qty < 0 and px < limit):
                    status = "outside_presubmitted_limit"
                elif qty > 0 and cash < qty * px * (1 + FEE):
                    status = "insufficient_settled_cash"
                else:
                    status = "filled"
                    turnover = abs(qty) * px
                    fee = turnover * FEE
                    gross += turnover
                    fees += fee
                    if qty > 0:
                        buy_outflow += turnover + fee
                        cash -= turnover + fee
                    else:
                        require(held.get(key, D(0)) >= abs(qty), "поставка незакрытой продажи")
                        sales_new += turnover - fee
                        pending[release] += turnover - fee
                    held[key] = held.get(key, D(0)) + qty
                    if not held[key]:
                        del held[key]
                    fills.append((day, key, qty, px, fee))
                statuses[key] = status
        for claim, (due, _) in list(claims.items()):
            if due <= day:
                paid += claims.pop(claim)[1]
        cash += paid
        missing_prices = [key for key in held if (day, key) not in marks]
        require(not missing_prices, f"{day}: {len(missing_prices)} отсутствующих оценок")
        marked = sum((q * marks[day, key] for key, q in held.items()), D(0))
        rights_at_close = sum((amount for _, amount in claims.values()), D(0))
        sales_at_close = sum(pending.values(), D(0))
        nav = cash + sales_at_close + rights_at_close + marked
        peak = max(peak, nav)
        totals = dict(nav_usd=nav, settled_cash_usd=cash, unsettled_sales_usd=sales_at_close,
                      dividend_receivables_usd=rights_at_close, marked_positions_usd=marked)
        states[day] = totals
        for name, value in totals.items():
            require(D(daily[day][name]) == value, f"{day}: {name}")
        require(len(held) == daily[day]["position_count"] and
                len(claims) == daily[day]["receivable_count"], f"{day}: число лотов или прав")
        require(abs(D(daily[day]["drawdown"]) - (1 - nav / peak)) < D("1e-38"), f"{day}: просадка")
        if day in book["checkpoints"]:
            point = book["checkpoints"][day]
            require({key: D(q) for key, q in point["positions"].items()} == held
                    and all(D(point[k]) == v for k, v in totals.items()), f"{day}: контрольная точка")
        flows = dict(prior_settled_cash_usd=prior_cash, prior_unsettled_sales_usd=prior_sales,
                     sale_proceeds_released_at_open_usd=sale_release, settled_cash_at_open_after_release_usd=cash_at_open,
                     buy_cash_outflow_usd=buy_outflow, new_sale_receivable_usd=sales_new, dividends_accrued_usd=accrued,
                     dividends_paid_usd=paid, settled_cash_at_close_usd=cash, unsettled_sales_at_close_usd=sales_at_close,
                     dividend_receivables_at_close_usd=rights_at_close, marked_positions_at_close_usd=marked,
                     nav_at_close_usd=nav)
        for name, value in flows.items():
            require(D(book["cash_transitions"][day][name]) == value, f"{day}: проводка {name}")
    require(fills == [(day, key, D(q), D(px), D(cost)) for day, key, q, px, cost in book["fills"]],
            "поименное исполнение")
    execution = book["execution"][FIRST]["orders"]
    require(statuses == {s["security_id"]: s["status"] for s in execution}, "статус поручения")
    require(orders == [(s["security_id"], D(s["lots"]), D(s["limit_usd"])) for s in execution],
            "поименное первое поручение")
    require(rights == [
        (r["date"], r["security_id"], r["status"], r["event_type"], D(r["opening_lots"]),
         D(r["split_ratio"]), D(r["cash_per_share_usd"]), r["payable_on"]) for r in book["dated_rights"]
    ], "поименные права")
    require(claims == {(x["security_id"], x["ex_date"][:10]):
            (x["payable_on"][:10], D(x["receivable_usd"])) for x in book["open_dividends"]},
            "поименные открытые требования")
    require(fees == D(book["accounting"]["fees_usd"]) and gross == D(book["accounting"]["traded_notional_usd"]),
            "валовый оборот и комиссия")
    require(not pending and not book["sale_proceeds_by_release"], "расчет выручки")
    signal = second["signal"]
    require({key: D(q) for key, q in signal["held"].items()} == held
            and all(marks[LAST, key] == D(signal["prices"][key]) for key in held)
            and D(signal["nav"]) == states[LAST]["nav_usd"]
            and D(signal["cash"]) == states[LAST]["settled_cash_usd"], "предрешающее состояние 30.07")
    return {
        "scope": [FIRST, LAST], "sessions": len(states), "fills": len(fills),
        "gross_usd": gross, "fees_usd": fees, "positions": len(held), "open_rights": len(claims),
        "terminal": states[LAST], "status_counts": dict(Counter(statuses.values())),
        "first_execution_positive_volume_keys": len(allowed),
        "first_execution_halt_keys": len(halted),
        "final_marked_positions_checked": len(held),
        "matched_cash_transition_cells": len(states) * len(flows),
        "date_and_name_predicates": True, "price_overlays": overlays,
        "event_overlays": event_sources, "source_sha256": dict(sorted(sources.checked.items())),
        "authorized_keeper_requests": 0,
    }


def code_identity(repo):
    require(subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"],
                                    text=True).strip() == REVISION, "HEAD C3")
    require(not subprocess.check_output(["git", "-C", str(repo), "status", "--porcelain",
                                         "--untracked-files=no"], text=True).strip(),
            "чистый HEAD C3")
    require(digest(repo / AREA / "manifest.json") == MANIFEST, "манифест A2")
    require(digest(repo / AREA / "j2/manifest_c21.json") == C21, "манифест C2.1")


def order_vector(orders):
    values = tuple((name, D(q), D(limit)) for name, q, limit in orders)
    require(len({name for name, _, _ in values}) == len(values)
            and all(q and q == int(q) and limit > 0 for _, q, limit in values),
            "целые уникальные лоты штата")
    return values


def project_states(held, prices, nav, cash, orders):
    modes = [
        ("all_fills", orders),
        ("no_sales", [row for row in orders if row[1] > 0]),
        ("no_buys", [row for row in orders if row[1] < 0]),
        ("no_fills", ()),
    ]
    output = {}
    for label, included in modes:
        positions = dict(held)
        commission = spend = slippage = D(0)
        for name, qty, limit in included:
            positions[name] = positions.get(name, D(0)) + qty
            fee = abs(qty) * limit * FEE
            commission += fee
            slippage += qty * (limit - prices[name])
            if qty > 0:
                spend += qty * limit + fee
        capital = nav - slippage - commission
        reserve_cash = cash - spend
        require(all(q >= 0 for q in positions.values()) and capital > 0 and reserve_cash >= 0,
                f"проектирование книги, состояние {label}")
        output[label] = {
            "weights": {key: float(q * prices[key] / capital) for key, q in positions.items() if q},
            "nav_after_marked_cost": capital, "settled_cash_after": reserve_cash,
        }
    return output


def compare_risk_grid(actual, expected, label):
    require(set(actual) == set(expected), f"М05, набор состояний {label}")
    for state, values in actual.items():
        require(set(values) == set(expected[state]), f"М05, состав показателей {label} {state}")
        for key, value in values.items():
            saved = expected[state][key]
            require(D(value) == D(saved) if key.endswith("_usd") else value == saved,
                    f"М05, значение {label} {state} {key}")


def check_limits(metrics, profile, config, independent):
    thresholds = {
        "expected_shortfall": profile["annual_loss_limit"],
        "tail_drawdown_constraint_value": profile["drawdown_limit"],
        "annualized_volatility": profile["annual_volatility_limit"],
        "risky_weight": config["max_equity_fraction"],
        "largest_weight": config["max_name_fraction"],
    }
    if independent:
        thresholds["var_upper_95"] = profile["annual_loss_limit"]
    tolerance = 1e-8
    require(all(
        values[key] <= bound + tolerance
        for state, values in metrics.items() if state != "no_fills"
        for key, bound in thresholds.items()
    ), "ограничения М05")


def risk(frozen, hashes, decision, book, p37):
    from threadpoolctl import threadpool_limits

    image = read_json(frozen / "result.json")
    attempt = read_json(frozen / "attempt.json")
    source = "p19-mode1-base"
    require(image["status"] == "awaiting_independent_review"
            and image["source"] == attempt["source"] == source
            and attempt["phase"] == "freeze" and attempt["code"]["commit"] == REVISION
            and image["requested_tape"] == image["received_tape"] == [FIRST, LAST],
            "исход и допустимые срезы попытки C3")
    save = read_json(frozen / "second-inputs.json")
    admission = read_json(frozen / "second-admission.json")
    signal = decision["signal"]
    require(image["handoff"]["files_sha256"] == {
        k: hashes[k] for k in ("first-decision.json", "common-book.json", "second-decision.json",
                              "second-admission.json", "second-inputs.json", "second-window.npy")
    } and image["handoff"]["candidate_sha256"] == hashes["candidates.jsonl"]
        and image["handoff"]["attempt_sha256"] == hashes["attempt.json"]
        and image["handoff"]["attempt_id"] == attempt["id"]
        and admission["decision_sha256"] == hashes["second-decision.json"],
        "привязка проверяемых пакетов")
    require(not admission["rejected"] and admission["reference_fallback"] is None,
            "отказ по зафиксированному пакету")
    profile, config = save["profile"], save["config"]
    names = tuple(save["names"])
    require(len(names) == len(set(names)) and save["signal_date"] == signal["day"] == LAST
            and save["design_seed"] == 81180 and save["risk_seed"] == signal["seed"] == 21869
            and config["selection_paths"] == 768 and config["evaluation_paths"] == 4096,
            "окно и зерна М05")
    window = np.load(frozen / "second-window.npy", allow_pickle=False)
    require(window.shape == (253, len(names)) and np.isfinite(window).all()
            and np.all(window > 0), "допустимое окно М05")
    nav, cash, band = (D(signal[key]) for key in ("nav", "cash", "band"))
    point = book["checkpoints"][LAST]
    require((nav, cash) == (D(point["nav_usd"]), D(point["settled_cash_usd"])), "касса на входе М05")
    held = {key: D(value) for key, value in point["positions"].items()}
    require(held == {key: D(value) for key, value in signal["held"].items()}, "позиции на входе М05")
    prices = {key: D(value) for key, value in signal["prices"].items()}
    require(set(prices) == set(names) | held.keys() and all(v > 0 for v in prices.values()),
            "область цен на входе М05")
    require(set(decision["orders"]) == set(decision["order_sha256_by_role"]) == {"J", "M", "S", "F"}
            and set(decision["order_sha256_by_role"].values()) == set(admission["admitted"]),
            "ровно четыре роли и набор уникальных пакетов")
    require(decision["reference"]["orders"] == decision["orders"]["S"], "согласованность S")
    base = order_vector(decision["reference"]["orders"])
    sales = tuple(row for row in base if row[1] < 0)
    model = p37.p19.ANNUAL.year.retry_certified_design
    gate = p37.GATE
    assessor = p37.p19.cash_prefix.DEVELOPMENT.active_independent_assess
    eps = D(save["policy_settings"]["encoding_tolerance"])
    equity_cap = D(save["policy_settings"]["target_equity_cap"])
    output = []
    with threadpool_limits(limits=1):
        context = model((names, window), save["rule"], config, save["design_seed"], [])
        scenario = p37.p19.verify_draws(save["design_seed"], save["risk_seed"], context, config)
        require(context[0] == names and scenario == decision["scenarios"] and scenario["overlap"] == 0,
                "фактические пути М05, хеши и непересечение")
        _, history, law, covariance, _, design, source_hash = context
        for pack_sha, batch in sorted(admission["admitted"].items()):
            roles = sorted(role for role, value in decision["order_sha256_by_role"].items()
                           if value == pack_sha)
            role_label = "/".join(roles)
            orders = order_vector(batch["orders"])
            require(all(order_vector(decision["orders"][role]) == orders for role in roles)
                    and p37.handoff.digest(orders) == pack_sha
                    and tuple(row for row in orders if row[1] < 0) == sales,
                    f"хеш, лоты и неизменные продажи {role_label}")
            audit = batch["audit"]
            require(audit["status"] == p37.PASSED and audit["two_order_generators_match"]
                    and audit["selection_draws_sha256"] == source_hash, f"протокол допуска {role_label}")
            weights = {key: D(w) for key, w in batch["weights"].items()}
            if "S" not in roles:
                positions = dict(held)
                for key, qty, _ in orders:
                    positions[key] = positions.get(key, D(0)) + qty
                own_weights = {key: (qty + eps) * prices[key] / nav
                               for key, qty in positions.items() if qty}
                require(all(qty >= 0 and qty == int(qty) for qty in positions.values())
                        and own_weights == weights and sum(weights.values()) <= equity_cap,
                        f"изолированное кодирование состояния {role_label}")
            reserve = sum((q * limit * (1 + FEE) for _, q, limit in orders if q > 0), D(0))
            require(reserve <= cash and reserve == D(audit["policy_limit_reserve_usd"]),
                    f"денежный резерв {role_label}")
            terms = (weights, prices, held, nav, cash, FEE, band)
            require(tuple(gate.replay.nominal_orders(*terms)) == orders
                    and tuple(gate.replay.independent_orders(*terms)) == orders,
                    f"два генератора {role_label}")
            states = project_states(held, prices, nav, cash, orders)
            design_risk = gate.assess(design, names, covariance, states, profile)
            independent = assessor(names, history, law, covariance, states, profile, config, save["risk_seed"])
            compare_risk_grid(design_risk, audit["submitted_design_states"], f"{role_label} дизайн")
            compare_risk_grid(independent, audit["independent_candidate_before_fallback"],
                              f"{role_label} независимый")
            check_limits(design_risk, profile, config, False)
            check_limits(independent, profile, config, True)
            output.append({
                "roles": roles, "order_sha256": pack_sha, "orders": len(orders),
                "reserve_usd": reserve, "sales": len(sales), "states_compared": len(states),
                "all_fills_independent_annualized_volatility": independent["all_fills"]["annualized_volatility"],
                "all_fills_independent_expected_shortfall": independent["all_fills"]["expected_shortfall"],
                "all_fills_independent_var_upper_95": independent["all_fills"]["var_upper_95"],
                "passed": True,
            })
    return {"draws": scenario, "packages": output, "unique_packages": len(output),
            "all_risks_match": True, "comparison": "exact-float-and-decimal",
            "authorized_keeper_requests": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--a3", type=Path, required=True)
    parser.add_argument("--frozen", type=Path)
    parser.add_argument("--pin", type=Path)
    parser.add_argument("--pin-sha256")
    args = parser.parse_args()
    require(bool(args.frozen) == bool(args.pin) == bool(args.pin_sha256), "полный внешний пин C3")
    code_identity(args.repo)
    verify_files(args.a3, A3)
    target = args.frozen or args.a3
    if args.frozen:
        from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution import run as p37
        require(Path(p37.__file__).resolve() == (args.repo / AREA / "run.py").resolve()
                and Path.cwd().resolve() == args.engine.resolve(), "среда M05")
        p37.check_inputs()
        hashes = frozen_pin(args.frozen, args.pin, args.pin_sha256)
        require(all(hashes[n] == A3[n] for n in ("first-decision.json", "common-book.json")),
                "байты первого поручения и общей книги A3")
    sources = Sources(args.repo, args.engine)
    book = read_json(target / "common-book.json")
    decision = read_json(target / "second-decision.json")
    with localcontext() as cfg:
        cfg.prec = 40
        result = {"ledger": ledger(sources, book, read_json(target / "first-decision.json"), decision)}
        if args.frozen:
            result.update(risk=risk(args.frozen, hashes, decision, book, p37), freeze_pin_sha256=args.pin_sha256)
            verify_files(args.frozen, hashes)
    print(json.dumps(result, default=str, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Discrepancy as exc:
        sys.exit(f"Проверка остановилась: {exc}")
    except Exception as exc:
        sys.exit(f"Проверка остановилась: {type(exc).__name__}")
