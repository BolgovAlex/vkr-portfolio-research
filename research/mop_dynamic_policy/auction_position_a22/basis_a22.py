"""Датированная основа количества и два исходных свидетеля."""
from collections import defaultdict
from datetime import datetime
from fractions import Fraction

import pyarrow as pa
import pyarrow.parquet as pq

from inputs_a22 import CASES, as_json, csv_rows, need, unique


PATH_COLUMNS = ("signal_date", "date", "security_id", "share_factor_from_anchor", "basis_failure")
EVENT_COLUMNS = ("signal_date", "date", "security_id", "event_type", "split_ratio", "basis_failure")


def arrow_rows(raw, issues, columns):
    filters = [
        ("security_id", "in", sorted(issues)),
        ("date", ">=", datetime(2019, 1, 1)),
        ("date", "<=", datetime(2020, 12, 31)),
        ("signal_date", "<", datetime(2020, 12, 31)),
    ]
    table = pq.read_table(pa.BufferReader(pa.py_buffer(raw)), columns=list(columns), filters=filters,
                          use_threads=False)
    return table.to_pylist()


def day(value):
    return value.date().isoformat()


def dated_sources(raw, orders):
    ids = {x["security_id"] for x in orders}
    path = unique(arrow_rows(raw["path"], ids, PATH_COLUMNS),
                  lambda r: (day(r["signal_date"]), day(r["date"]), r["security_id"]), "Датированный путь")
    event = unique(arrow_rows(raw["events"], ids, EVENT_COLUMNS),
                   lambda r: (day(r["signal_date"]), day(r["date"]), r["security_id"]), "Датированные события")
    latest = {}
    for (signal, date, sid), row in sorted(path.items()):
        need(signal < date and date <= "2020-12-31", "Только прошлый якорь на сессии 2019–2020")
        latest[date, sid] = (signal, row)
    return path, event, latest


def witness(raw, orders, sessions, path, events):
    checks = []
    for year, ticker, sid, expected_days in CASES:
        rows = [r for r in orders if (r["year"], r["book"], r["security_id"])
                == (year, "boosted_standard", sid)]
        buy, sale = rows[:2]
        need(buy["archive_units_at_signal"] == 0
             and buy["archived_fill"] == buy["signed_order"] == -sale["signed_order"] == -sale["archived_fill"] > 0
             and sale["archive_units_at_signal"] == buy["archived_fill"], f"{ticker}: исходные количества")
        bought, sold = buy["execution"], sale["execution"]
        covered = {d for d in sessions if bought <= d <= sold}
        rows = {date: row for (signal, date, key), row in path.items()
                if signal == buy["signal"] and key == sid and bought <= date <= sold}
        need(rows.keys() == covered and len(rows) == expected_days
             and all(not row["basis_failure"] and row["share_factor_from_anchor"] == 1 for row in rows.values())
             and not any(key == sid and bought <= date <= sold for _, date, key in events),
             f"{ticker}: основа количества и отсутствие события")
        need(bought < buy["settlement"] < buy["delivery"] < sold, f"{ticker}: доступность покупки")
        for timing in ("lag", "execution"):
            before = min(buy["archived_fill"], buy[f"{timing}_volume"] // 1000)
            after = min(-sale["archived_fill"], sale[f"{timing}_volume"] // 1000)
            checks.append({
                "year": year, "ticker": ticker, "timing": timing, "buy_date": bought,
                "sale_date": sold, "buy": before, "sale": after, "deficit": max(0, after - before),
                "security_id": sid, "archive_buy": buy["archived_fill"], "archive_sale": sale["archived_fill"],
                "buy_report_volume": buy[f"{timing}_volume"], "sale_report_volume": sale[f"{timing}_volume"],
                "basis_sessions": expected_days, "quantity_events": 0, "settlement": buy["settlement"],
                "first_model_delivery_open": buy["delivery"], "actual_delivery": "UNKNOWN",
            })
    expected = csv_rows(raw["two_sales"])
    need(len(expected) == len(checks)
         and all(all(str(observed[k]) == v for k, v in reference.items())
                 for observed, reference in zip(checks, expected)), "Свидетели двух продаж штаба")
    return checks


def corporate_references(raw, groups):
    splits = {
        (x["event_date"], x["source_symbol"]): Fraction(x["amount_or_ratio"])
        for x in csv_rows(raw["split_terms"]) if "2019-01-01" <= x["event_date"] <= "2020-12-31"
    }
    ids19 = {sid for year, _, sid in groups if year == 2019}
    for terms in as_json(raw["rights2019"])["events"]:
        child = "CUSIP." + terms["child_isin"][2:-1]
        need(child not in ids19, f"{child}: требуется отдельно подтвердить входящую поставку выделения")
    transitions = {}
    for event in as_json(raw["identity2019"]).values():
        date = event["first_new_close"]
        if "2019-01-01" <= date <= "2020-12-31":
            for sid in (event["old"], event["current"]):
                transitions[date, sid] = "unknown_transfer_between_issues"
    return splits, transitions


def basis_transition(point, event, prior, reference_split, reference_transfer):
    if reference_transfer:
        return None, reference_transfer
    signal, row = point
    if row["basis_failure"] or (event is not None and event["basis_failure"]):
        return None, "unconfirmed_quantity_basis"
    factor = row["share_factor_from_anchor"]
    if factor is None or factor <= 0:
        return None, "missing_share_factor"
    factor = Fraction(str(factor))
    prior_factor = None
    if prior and prior[0] == signal and prior[1]["share_factor_from_anchor"]:
        prior_factor = Fraction(str(prior[1]["share_factor_from_anchor"]))
    recorded = event["split_ratio"] if event is not None else 1
    if recorded is None or recorded <= 0:
        return None, "unknown_event_ratio"
    ratio = Fraction(str(recorded))
    if event is not None and (event["event_type"], ratio == 1) not in (
        ("dividends", True), ("splits", False),
    ):
        return None, "unsupported_quantity_event"
    if reference_split is not None and reference_split != ratio:
        return None, "unmatched_documented_split"
    if prior_factor is not None:
        if factor != prior_factor * ratio:
            return None, "unexplained_share_factor"
    elif factor not in (Fraction(1), ratio):
        return None, "unconfirmed_factor_at_anchor"
    return ratio, "recorded_split" if ratio != 1 else "constant_quantity_basis"


def book_basis(raw, groups, sessions, events, latest):
    splits, transfers = corporate_references(raw, groups)
    mapping, receipt = {}, []
    for (year, book, sid), rows in groups.items():
        first, last = rows[0]["execution"], rows[-1]["execution"]
        dates = [d for d in sessions if first <= d <= last]
        prior, by_day = None, {}
        symbols = {row["symbol"] for row in rows if row["symbol"]}
        for date in dates:
            point = latest.get((date, sid))
            if point is None:
                by_day[date] = (None, "no_dated_quantity_basis")
            else:
                anchor, _ = point
                ratios = {splits[date, symbol] for symbol in symbols if (date, symbol) in splits}
                if len(ratios) > 1:
                    by_day[date] = (None, "ambiguous_documented_split")
                else:
                    by_day[date] = basis_transition(point, events.get((anchor, date, sid)), prior,
                                                    next(iter(ratios), None), transfers.get((date, sid)))
            prior = point
        mapping[year, book, sid] = by_day
        receipt.append({
            "year": year, "book": book, "security_id": sid, "first_execution": first, "last_execution": last,
            "sessions": len(dates), "unconfirmed_basis_sessions": sum(r is None for r, _ in by_day.values()),
            "quantity_change_sessions": sum(r is not None and r != 1 for r, _ in by_day.values()),
        })
    return mapping, receipt


def issue_books(orders):
    result = defaultdict(list)
    for row in orders:
        result[row["year"], row["book"], row["security_id"]].append(row)
    for rows in result.values():
        rows.sort(key=lambda r: (r["execution"], r["row_in_batch"]))
    return result
