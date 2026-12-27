"""Датированные срезы прав и вымышленные условия локальной остановки R83."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
from fractions import Fraction
from hashlib import sha256
import importlib.util
import io
import json
from pathlib import Path


BASE_SHA = "3ef03c929f25bba6b6d9b71f33d5ae7b8db5fbd5"
R83 = Path("research/hq_reviews/r83")
R82 = Path("research/hq_reviews/r82")
CALENDAR = R82 / "shared/calendar.csv"
SCHEDULE = R82 / "shared/schedule.csv"
EVENTS = R82 / "shared/events.csv"
PRIOR = R82 / "results/sol_3/adapter.py"
YEARS = ("2019", "2021")
A = "CUSIP.ZZ0000001"
B = "CUSIP.ZZ0000002"
CAPITAL = 100_000_000_000
MICRO = 1_000_000
RATE = 400_000


def load_module(name):
    path = Path(__file__).with_name(f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"r83_sol3_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


feed, adapter = load_module("feed"), load_module("adapter")


class InputStop(ValueError):
    def __init__(self, key, reason):
        super().__init__(f"{key} {reason}")
        self.issue = {"key": key, "reason": reason}


def require(ok, key, reason):
    if not ok:
        raise InputStop(key, reason)


class Inputs:
    def __init__(self, root):
        self.root = root
        path = R83 / "sol_3.sha256"
        raw = (root / path).read_bytes()
        self.pinned = {name: digest for digest, name in (line.split(maxsplit=1) for line in raw.decode().splitlines())}
        self.hashes = {path.as_posix(): sha256(raw).hexdigest()}

    def raw(self, path):
        name = path.as_posix()
        try:
            raw = (self.root / path).read_bytes()
        except FileNotFoundError:
            raise InputStop(name, "MISSING_PINNED_FILE") from None
        digest = sha256(raw).hexdigest()
        require(digest == self.pinned.get(name), name, "INPUT_HASH_MISMATCH")
        self.hashes[name] = digest
        return raw

    def rows(self, path):
        return list(csv.DictReader(io.StringIO(self.raw(path).decode("utf-8"), newline="")))


def indexed(records, names, source):
    by_key = {}
    for row in records:
        key = tuple(row[name] for name in names)
        require(key not in by_key, f"{source}/{'/'.join(key)}", "DUPLICATE_KEY")
        by_key[key] = row
    return by_key


def build_calendar(source):
    raw = source.rows(CALENDAR)
    indexed(raw, ("year", "date"), "calendar")
    schedules = indexed(source.rows(SCHEDULE), ("year", "signal"), "schedule")
    by_year = {year: [row for row in raw if row["year"] == year] for year in YEARS}
    require(sum(map(len, by_year.values())) == len(raw), "calendar", "UNKNOWN_YEAR")
    trading, windows, signals_by_year = {}, {}, {}
    used = set()
    for year, rows in by_year.items():
        dates = [row["date"] for row in rows]
        first, end = f"{int(year)-1}-12-31", f"{year}-12-31"
        require(bool(dates) and dates[0] == first and dates[-1] == end and all(
            (date.fromisoformat(b) - date.fromisoformat(a)).days == 1 for a, b in zip(dates, dates[1:])
        ), year, "INCOMPLETE_CALENDAR")
        market = [row["date"] for row in rows if row["trading"] == "1"]
        signals = [row["date"] for row in rows if row["signal"] == "1"]
        require(
            len(market) == 253 and market[0] == first and market[-1] == end
            and len(signals) == 12 and signals[0] == first and set(signals) <= set(market),
            year, "WRONG_TRADING_OR_SIGNAL_HORIZON",
        )
        for i, signal in enumerate(signals):
            key = year, signal
            following = signals[i + 1] if i + 1 < len(signals) else end
            sessions = [day for day in market if signal < day <= following]
            row = schedules.get(key)
            require(
                bool(sessions) and row is not None and row["slot"] == str(i + 1)
                and row["next_session"] == sessions[0] and row["end"] == sessions[-1],
                f"{year}/{signal}", "SCHEDULE_MISMATCH",
            )
            for day in sessions:
                windows[year, day] = row
            used.add(key)
        trading[year], signals_by_year[year] = market, signals
    require(used == schedules.keys(), "schedule", "SCHEDULE_KEYS_MISMATCH")
    return by_year, trading, windows, signals_by_year


def grouped(rows):
    by_day = defaultdict(list)
    for row in rows:
        by_day[row["year"], row["date"]].append(row)
    return by_day


def current_active(rows):
    return [row["security_id"] for row in sorted(
        (row for row in rows if row["ordinal"]), key=lambda item: int(item["ordinal"]),
    )]


def make_query(key, windows, daily, events):
    row = windows[key]
    today = daily.get(key, [])
    return {
        "year": key[0], "signal": row["signal"], "date": key[1],
        "active": current_active(today), "schedule": row, "rows": today, "events": events.get(key, []),
    }


def digest(value):
    canonical = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return sha256(canonical.encode("utf-8")).hexdigest()


def truncated_rows(rows, fields, year, cutoff):
    # Создаем новый CSV без поздних строк, затем читаем его отдельным парсером.
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(row for row in rows if row["year"] == year and row["date"] <= cutoff)
    stream.seek(0)
    return list(csv.DictReader(stream))


def inspect_feed(source, windows):
    raw_by_year = {year: source.rows(R83 / f"shared/keys_{year}.csv") for year in YEARS}
    raw_events = source.rows(EVENTS)
    daily, events = grouped(row for rows in raw_by_year.values() for row in rows), grouped(raw_events)
    require(daily.keys() == windows.keys(), "keys", "INCOMPLETE_DAILY_GRID")
    require(events.keys() <= windows.keys(), "events", "EVENT_DATES_OUTSIDE_GRID")

    queries = {key: make_query(key, windows, daily, events) for key in sorted(windows)}
    validated, slices, unsupported = {}, [], []
    expected_active, cumulative = {}, defaultdict(set)
    for key, query in queries.items():
        output = feed.select(query)
        require(output["status"] == "OK", f"{key[0]}/{key[1]}", str(output.get("issues", [])))
        window = (key[0], query["signal"])
        active = output["active"]
        if window not in expected_active:
            expected_active[window] = active
            cumulative[key[0]].update(active)
        payload = output["payload"]
        require(expected_active[window] == active and cumulative[key[0]] == set(payload["ids"]),
                f"{key[0]}/{key[1]}", "ACTIVE_OR_CUMULATIVE_SET_MISMATCH")
        validated[key] = output
        slices.append({
            "year": key[0], "signal": query["signal"], "date": key[1], "stream": "events",
            "active_sha256": digest(active), "payload_sha256": digest(payload),
        })
        for row in payload["events"]:
            if row["kind"] != "dividends" or row["status"] != "CONDITIONAL":
                unsupported.append({
                    **{name: row[name] for name in ("year", "signal", "date", "security_id", "kind", "status")},
                    "active": row["security_id"] in active, "phase": "ACCRUAL_BEFORE_TRADE",
                    "stop_if": "INCOMING_QUANTITY_POSITIVE",
                    "current_position": "UNKNOWN", "old_rights_calendar": "INDEPENDENT_OF_CURRENT_POSITION",
                })

    reverse = 0
    for key in reversed(queries):
        require(feed.select(queries[key]) == validated[key], f"{key[0]}/{key[1]}", "CALL_ORDER_CHANGED_SLICE")
        reverse += 1
    cuts = []
    for key, row in sorted(windows.items()):
        if key[1] not in (row["next_session"], row["end"]):
            continue
        year, day = key
        raw_keys = raw_by_year[year]
        cut_daily = grouped(truncated_rows(raw_keys, feed.KEY_FIELDS, year, day))
        cut_events = grouped(truncated_rows(raw_events, feed.EVENT_FIELDS, year, day))
        limited = make_query(key, windows, cut_daily, cut_events)
        require(feed.select(limited) == validated[key], f"{year}/{day}", "FUTURE_TRUNCATION_CHANGED_SLICE")
        cuts.append({
            "year": year, "signal": row["signal"], "date": day,
            "edge": "FIRST" if day == row["next_session"] else "LAST",
            "discarded_daily_rows": len(raw_keys) - sum(map(len, cut_daily.values())),
            "discarded_other_or_future_event_rows": len(raw_events) - sum(map(len, cut_events.values())),
            "status": "OK",
        })
    return queries, validated, slices, unsupported, cuts, reverse


def feed_probes(queries, validated):
    key = "2021", "2021-08-31"
    sample = queries[key]
    future = queries["2021", "2021-09-01"]
    require(sample["active"] != future["active"], key[1], "AUGUST_ACTIVE_WITNESS_MISSING")
    with_wrong_key = [{**sample["rows"][0], "year": "2019"}, *sample["rows"][1:]]
    checks = [
        ("window_august", "OLD_WINDOW_CLOSE", sample, "OK"),
        ("window_august", "NEXT_ACTIVE_SUBSTITUTED", {**sample, "active": future["active"]}, "STOP"),
        ("wrong_daily_key", "DATED_ROW", sample, "OK"),
        ("wrong_daily_key", "OTHER_START_ROW", {**sample, "rows": with_wrong_key}, "STOP"),
        ("future_daily_row", "ONE_DAY_ONLY", sample, "OK"),
        ("future_daily_row", "LATER_ROW_INSERTED", {**sample, "rows": [*sample["rows"], future["rows"][0]]}, "STOP"),
    ]
    boundaries = []
    for case, condition, query, expected in checks:
        response = feed.select(query)
        require(response["status"] == expected, f"{case}/{condition}", "FEED_PROBE_STATUS_MISMATCH")
        if expected == "OK":
            require(response == validated[key], case, "FEED_REPEATED_RESULT_CHANGED")
        issue = response.get("issues", [{}])[0]
        boundaries.append({
            "case": case, "year": query["year"], "model": "", "signal": query["signal"],
            "date": query["date"], "op": "select", "key": issue.get("key", "/".join(key)), "condition": condition,
            "status": response["status"], "reason": issue.get("reason", ""), "last_confirmed": "",
        })
    return boundaries, {
        "date": key[1], "current_signal": sample["signal"], "next_window_signal": future["signal"],
        "leaving_active": sorted(set(sample["active"]) - set(future["active"])),
        "entering_active": sorted(set(future["active"]) - set(sample["active"])),
    }


def account(model, prior, positions, rights=()):
    marks = dict.fromkeys(positions, 1000)
    cash = CAPITAL - sum(q * 10 * MICRO for q in positions.values())
    return {
        "model": model, "date": prior, "stock": positions, "marks_cents": marks,
        "cash_micro": cash, "unsettled": [], "rights": list(rights),
        "nav_micro": CAPITAL + sum(row["amount_micro"] for row in rights),
    }


def event(year, signal, day, sid, scheduled, status="CONDITIONAL", rate="0.4"):
    return {
        "year": year, "signal": signal, "date": day, "security_id": sid, "trading": "1",
        "kind": "dividends", "rows": "1", "status": status, "cash_usd": rate, "ratio": "", "scheduled": scheduled,
    }


def request(year, day, positions, rights, events, by_year, trading, windows, ids=None):
    signal = windows[year, day]["signal"]
    prior = trading[year][trading[year].index(day) - 1]
    ids = list(ids) if ids is not None else sorted({*positions, *(row["security_id"] for row in events), B})
    coverage = dict.fromkeys(ids, 0)
    for row in events:
        coverage[row["security_id"]] += int(row["rows"])
    return {
        "op": "rights", "model": "H", "year": year, "signal": signal, "date": day,
        "synthetic": True, "calendar": by_year[year], "account": account("H", prior, positions, rights),
        "ids": ids, "coverage": coverage, "events": events,
    }


class Experiment:
    def __init__(self):
        self.boundaries = []
        self.evidence = []

    def step(self, case, condition, query, expected, sid=A):
        response = adapter.process(query)
        require(response["status"] == expected, f"{case}/{condition}", "RIGHTS_PROBE_STATUS_MISMATCH")
        issue = response.get("issues", [{}])[0]
        record = {
            "case": case, "year": query["year"], "model": query["model"], "signal": query["signal"],
            "date": query["date"], "op": query["op"], "key": issue.get("key", f"{query['year']}/{query['date']}/{sid}"),
            "condition": condition, "status": expected, "reason": issue.get("reason", ""),
            "last_confirmed": query["account"]["date"],
        }
        self.boundaries.append(record)
        self.evidence.append({
            **record, "account_before": query["account"], "coverage": query["coverage"],
            "events": query["events"], "response": response,
        })
        return response


def verify_fixture_ids(source):
    actual = set()
    for year in YEARS:
        document = json.loads(source.raw(R82 / f"shared/synthetic_{year}.json"))
        require(document["label"] == "SYNTHETIC" and document["year"] == year, year, "SYNTHETIC_FIXTURE_REQUIRED")
        for session in document["sessions"].values():
            actual.update(session["ids"])
        if year == "2021":
            signals = document["signals"]
            require(A in signals["2020-12-31"]["active"] and A not in signals["2021-01-29"]["active"]
                    and signals["2021-01-29"]["next_session"] == "2021-02-01",
                    year, "SYNTHETIC_EXIT_NOT_IN_FIXTURE")
    require(actual == adapter.SYNTHETIC_IDS, "adapter/ids", "SYNTHETIC_ID_LIST_MISMATCH")


def exit_history(experiment, by_year, trading, windows):
    year, earn_day, sell_day, pay_day = "2021", "2021-01-29", "2021-02-01", "2021-02-08"
    granted = event(year, windows[year, earn_day]["signal"], earn_day, A, "2021-02-06")
    accrued = experiment.step("exit_history", "PRE_EXIT_ACCRUAL", request(
        year, earn_day, {A: 10}, [], [granted], by_year, trading, windows,
    ), "OK")
    rights = accrued["rights"]
    require(accrued["earned_micro"] == 10 * RATE and len(rights) == 1, earn_day, "ACCRUAL_NOT_RETAINED")
    for day in trading[year]:
        if sell_day <= day < pay_day:
            stock = {A: 10} if day == sell_day else {}
            response = experiment.step("exit_history", "SALE_DAY" if day == sell_day else "CARRY_AFTER_SALE", request(
                year, day, stock, rights, [], by_year, trading, windows,
            ), "OK")
            require(response["rights"] == rights and response["paid"] == [], day, "RIGHT_CHANGED_DURING_EXIT")
            rights = response["rights"]

    clean = request(year, pay_day, {}, rights, [], by_year, trading, windows, ids=[B])
    paid = experiment.step("past_right", "SOLD_AND_NOT_IN_IDS", clean, "OK")
    held = request(year, pay_day, {A: 10}, rights, [], by_year, trading, windows)
    paid_if_held = experiment.step("past_right", "STILL_HELD", held, "OK")
    require(paid["paid"] == paid_if_held["paid"] == rights and not paid["rights"], pay_day, "PAYOUT_DEPENDS_ON_CURRENT_STOCK")

    unknown = event(year, windows[year, pay_day]["signal"], pay_day, A, "", "UNKNOWN", "")
    without_stock = request(year, pay_day, {}, rights, [unknown], by_year, trading, windows)
    positive_stock = request(year, pay_day, {A: 10}, rights, [unknown], by_year, trading, windows)
    independent = experiment.step("unsupported_event", "ZERO_INCOMING_QUANTITY", without_stock, "OK")
    stopped = experiment.step("unsupported_event", "POSITIVE_INCOMING_QUANTITY", positive_stock, "STOP")
    require(
        independent["paid"] == rights and not independent["earned"] and len(independent["diagnostics"]) == 1
        and stopped["issues"][0]["reason"] == "UNSUPPORTED_EVENT_TERMS" and "paid" not in stopped,
        pay_day, "UNSUPPORTED_EVENT_SCOPE_MISMATCH",
    )
    verified_no_event = {**without_stock, "events": [], "coverage": dict.fromkeys(without_stock["ids"], 0)}
    experiment.step("event_coverage", "ZERO_COUNT_NO_EVENT", verified_no_event, "OK")
    missing = experiment.step("event_coverage", "POSITIVE_COUNT_NO_RECORD", {**without_stock, "events": []}, "STOP")
    require(missing["issues"][0]["reason"] == "COVERAGE_EVENT_MISMATCH", pay_day, "EXPECTED_COVERAGE_STOP")
    return {
        "year": year, "right": rights[0], "sale_date": sell_day, "pay_close": pay_day,
        "available_open": trading[year][trading[year].index(pay_day) + 1],
        "last_confirmed_if_held": positive_stock["account"]["date"], "paid_after_exit_micro": paid["paid_micro"],
    }


def endpoint_example(experiment, by_year, trading, windows):
    year, day, origin = "2019", "2019-12-31", "2019-12-30"
    claim = {"security_id": A, "origin": origin, "planned": day, "amount_micro": 10 * RATE}
    inside = experiment.step("year_boundary", "PAY_ON_LAST_CLOSE", request(
        year, day, {}, [claim], [], by_year, trading, windows,
    ), "OK")
    outside = experiment.step("year_boundary", "PLANNED_OUTSIDE", request(
        year, day, {}, [{**claim, "planned": "OUTSIDE"}], [], by_year, trading, windows,
    ), "OK")
    require(inside["paid"] == [claim] and not inside["rights"], day, "LAST_CLOSE_NOT_PAID")
    require(not outside["paid"] and outside["rights"] == [{**claim, "planned": "OUTSIDE"}], day, "OUTSIDE_NOT_RETAINED")
    return {
        "year": year, "date": day, "paid_micro": inside["paid_micro"], "available_open": "OUTSIDE",
        "outstanding_if_planned_outside_micro": outside["rights"][0]["amount_micro"],
    }


def cash_timing(rights, trading, checkpoints):
    dated = []
    for row in rights:
        paid = adapter.plan_close(trading, row["planned"])
        i = trading.index(paid) + 1 if paid is not None else len(trading)
        available = trading[i] if i < len(trading) else None
        dated.append((row["amount_micro"], paid, available))
    earned = sum(amount for amount, _, _ in dated)
    return {
        "earned_micro": earned,
        "schedule": [{
            "amount_micro": amount, "payment_close": paid, "available_open": available,
        } for amount, paid, available in dated],
        "checkpoints": {
            day: {
                "nav_addition_micro": earned,
                "open_rights_after_close_micro": sum(n for n, p, _ in dated if p is None or day < p),
                "paid_by_close_micro": sum(n for n, p, _ in dated if p is not None and p <= day),
                "paid_at_close_micro": sum(n for n, p, _ in dated if p == day),
                "available_at_open_micro": sum(n for n, _, a in dated if a is not None and a <= day),
            }
            for day in checkpoints
        },
    }


def basis_experiment(experiment, by_year, trading, windows):
    year, day, close_signal = "2021", "2021-02-01", "2021-02-26"
    signal = windows[year, day]["signal"]
    before, after = {A: 10}, {B: 10}
    a = event(year, signal, day, A, close_signal)
    b = event(year, signal, day, B, day)
    cases = (
        ("one_dividend", "BEFORE_TRADE", before, [a]),
        ("one_dividend", "WRONG_AFTER_TRADE", after, [a]),
        ("two_dividends", "BEFORE_TRADE", before, [a, b]),
        ("two_dividends", "WRONG_AFTER_TRADE", after, [a, b]),
        ("one_date_shift", "ORIGINAL_PLAN", before, [a]),
        ("one_date_shift", "EARLIER_PLAN", before, [{**a, "scheduled": day}]),
    )
    checkpoints = (day, "2021-02-02", close_signal, "2021-03-01")
    timings, rows = {}, []
    for case, condition, stock, events in cases:
        query = request(year, day, stock, [], events, by_year, trading, windows)
        response = experiment.step(case, condition, query, "OK")
        result = cash_timing(response["earned"], trading[year], checkpoints)
        require(result["earned_micro"] == response["earned_micro"], case, "ENTITLEMENT_SUM_MISMATCH")
        require(result["checkpoints"][day]["paid_at_close_micro"] == response["paid_micro"], case, "SAME_DAY_PAYMENT_MISMATCH")
        timings[case, condition] = result
        rows.extend({"case": case, "condition": condition, "date": current, **stats}
                    for current, stats in result["checkpoints"].items())

    one_pre, one_post = (timings["one_dividend", variant] for variant in ("BEFORE_TRADE", "WRONG_AFTER_TRADE"))
    two_pre, two_post = (timings["two_dividends", variant] for variant in ("BEFORE_TRADE", "WRONG_AFTER_TRADE"))
    diff_amount = one_post["earned_micro"] - one_pre["earned_micro"]
    diff_at_signal = two_post["checkpoints"][close_signal]["available_at_open_micro"] - two_pre["checkpoints"][close_signal]["available_at_open_micro"]
    require(diff_amount == -10 * RATE, day, "AMOUNT_EFFECT_MISMATCH")
    require(two_pre["earned_micro"] == two_post["earned_micro"] and diff_at_signal == 10 * RATE,
            close_signal, "TIMING_ONLY_EFFECT_MISMATCH")
    return rows, {
        "year": year, "accrual_date": day, "decision_date": close_signal, "starting_reference_micro": CAPITAL,
        "qty_before": before, "qty_after": after, "rate_micro_per_share": RATE,
        "one_dividend_wrong_minus_correct_earned_micro": diff_amount,
        "one_dividend_nav_diff_bp_of_start": str(Fraction(diff_amount * 10_000, CAPITAL)),
        "two_dividends_total_earned_each_micro": two_pre["earned_micro"],
        "two_dividends_wrong_minus_correct_available_at_decision_micro": diff_at_signal,
        "correct_available_open": two_pre["schedule"][0]["available_open"],
        "wrong_available_open": two_post["schedule"][0]["available_open"],
        "correct_paid_at_decision_close_micro": two_pre["checkpoints"][close_signal]["paid_at_close_micro"],
        "decision_cash_diff_bp_of_start": str(Fraction(diff_at_signal * 10_000, CAPITAL)),
    }


def static_summary(slices, unsupported, cuts, reverse, august):
    counts = {}
    for year in YEARS:
        rows = [item for item in unsupported if item["year"] == year]
        counts[year] = {
            "slices": sum(row["year"] == year for row in slices), "unsupported_events": len(rows),
            "unsupported_dates": len({row["date"] for row in rows}),
            "unsupported_securities": len({row["security_id"] for row in rows}),
            "unsupported_active": sum(row["active"] for row in rows),
            "unsupported_previously_active": sum(not row["active"] for row in rows),
            "by_kind": dict(sorted(Counter(row["kind"] for row in rows).items())),
        }
    return {
        "status": "OK", "scope": "DATED_EVENT_CONDITIONS_WITHOUT_PRICES_OR_ACCOUNTS", "slices": len(slices),
        "repeat_in_reverse": reverse, "physical_cutoff_checks": len(cuts), "by_year": counts,
        "august_window": august, "unsupported_events": len(unsupported),
        "unsupported_dates": len({(row["year"], row["date"]) for row in unsupported}),
        "first_unsupported": unsupported[0], "actual_book_stop_date": "UNKNOWN",
    }


def usd(micro, digits=2):
    return format(Fraction(micro, MICRO), f".{digits}f").replace(".", ",")


def md_row(fields):
    return "| " + " | ".join(map(str, fields)) + " |"


def section(static, synthetic, differences):
    if static["status"] != "OK" or synthetic["status"] != "OK":
        issue = (static if static["status"] != "OK" else synthetic)["issue"]
        return (
            "## Условия прав и остановка отдельной книги\n\n"
            f"Зависимая проверка остановлена на {issue['key']}. Код {issue['reason']}\n"
        )
    stat_rows = [
        md_row([year, row["slices"], row["unsupported_events"], row["unsupported_dates"],
                row["unsupported_active"], row["unsupported_previously_active"]])
        for year, row in static["by_year"].items()
    ]
    first = static["first_unsupported"]
    aug = static["august_window"]
    history = synthetic["exit_history"]
    end = synthetic["year_endpoint"]
    basis = synthetic["basis"]
    sample_day = basis["decision_date"]
    table = []
    for row in differences:
        if row["date"] == sample_day:
            label = {
                "one_dividend": "Одно право",
                "two_dividends": "Два возможных права",
                "one_date_shift": "Одно право со сдвигом срока",
            }[row["case"]]
            rule = {
                "BEFORE_TRADE": "До сделки", "WRONG_AFTER_TRADE": "Подстановка остатка после сделки",
                "ORIGINAL_PLAN": "Исходный срок", "EARLIER_PLAN": "Ранний срок",
            }[row["condition"]]
            table.append(md_row([
                label, rule, usd(row["nav_addition_micro"]), usd(row["paid_at_close_micro"]),
                usd(row["available_at_open_micro"]),
            ]))
    return "\n".join([
        "## Права при выходе и причина остановки книги",
        "",
        f"На стартах США 2019 и 2021 годов проверены {static['slices']} дневных среза условий прав. "
        f"Порядок {static['repeat_in_reverse']} вызовов развернут, на {static['physical_cutoff_checks']} границах "
        "окон физически удалены строки будущих дат и другого старта. Ключи и хеши выдачи совпали",
        "",
        "| Старт | Дневных срезов | Неподдержанных событий | Дат с такими событиями | По активным | По ранее активным |",
        "|---|---:|---:|---:|---:|---:|",
        *stat_rows,
        "",
        f"Закрытие {aug['date']} использует состав сигнала {aug['current_signal']}. "
        f"Перечень сигнала {aug['next_window_signal']} применяется после этого закрытия. "
        f"Подстановка нового перечня заменила бы {len(aug['leaving_active'])} активных кодов и получает STOP",
        "",
        f"Первый неподдержанный дивиденд относится к {first['security_id']} на {first['date']}. "
        "В статике известны дата и выпуск, а входящий остаток UNKNOWN. При положительном входящем остатке "
        "неизвестны условия нового права и останавливается зависимая операция. При нулевом остатке запись "
        "попадает в диагностику и не создает требования. Положительный счетчик при пропавшей записи стопорит "
        "проверку целостности среза независимо от количества",
        "",
        f"В вымышленном счете право на {usd(history['paid_after_exit_micro'])} USD возникло "
        f"{history['right']['origin']}, выпуск полностью продан {history['sale_date']}. "
        f"Право сохранилось и погасилось на закрытии {history['pay_close']} при нулевом остатке акций. "
        f"Условная доступность наступила на открытии {history['available_open']}. "
        f"На той же сессии новое неподдержанное событие при нулевом остатке оставляет прежнее погашение. "
        f"При положительном остатке операция получает STOP, последняя подтвержденная дата входа {history['last_confirmed_if_held']}. "
        f"В другом искусственном примере {end['date']} погашается {usd(end['paid_micro'])} USD, "
        "а открытие доступности за краем этого старта имеет статус OUTSIDE",
        "",
        "Если ставка одного права равна $a$, подстановка остатка после сделки вместо входящего меняет "
        "начисления на $a(q_{\\mathrm{post}}-q_{\\mathrm{pre}})$. При фиксированном сроке и неизменной сумме "
        "единственного права эта подстановка не меняет ни дату погашения, ни дату доступности. "
        "Если событий несколько, одинаковая сумма начислений может распределиться по разным срокам",
        "",
        f"В учебной замене {basis['accrual_date']} продаются 10 акций одного выпуска и покупаются 10 другого. "
        f"При единственном дивиденде проданного выпуска по {usd(basis['rate_micro_per_share'])} USD на акцию "
        f"ошибка уменьшает начисления и прибавку к NAV на {usd(-basis['one_dividend_wrong_minus_correct_earned_micro'])} USD, "
        "или 0,4 б.п. от стартовых 100 000 USD. При одинаковой ставке обоих выпусков обе оценки признают по 4 USD",
        "",
        f"Разложение на дату решения {sample_day}, USD. Изменение NAV показано только по правам "
        "при неизменных остальных составляющих и без расходования поступлений",
        "",
        "| Условие | База | Вклад в NAV | Погашено на закрытии даты решения | Доступно на открытии даты решения |",
        "|---|---|---:|---:|---:|",
        *table,
        "",
        f"В примере двух событий по правильному праву деньги доступны с {basis['correct_available_open']}. "
        f"Подстановка остатка после сделки связывает ту же сумму с другой выплатой и открытием {basis['wrong_available_open']}. "
        "К дате решения получается лишняя условная доступность 4 USD при той же добавке к NAV. "
        "Отдельный сдвиг срока одного права показывает тот же эффект без изменения количества",
        "",
        "Фактические зачисления и расходуемость остаются UNKNOWN. Входы разработки характеризуют условия и даты, "
        "а наступление остановки конкретного счета и доходность требуют отдельной подтвержденной траектории",
        "",
    ])


SLICE_FIELDS = ("year", "signal", "date", "stream", "active_sha256", "payload_sha256")
BOUNDARY_FIELDS = ("case", "year", "model", "signal", "date", "op", "key", "condition", "status", "reason", "last_confirmed")
CUT_FIELDS = ("year", "signal", "date", "edge", "discarded_daily_rows", "discarded_other_or_future_event_rows", "status")
UNSUPPORTED_FIELDS = (
    "year", "signal", "date", "security_id", "kind", "status", "active", "phase", "stop_if", "current_position", "old_rights_calendar",
)
DIFF_FIELDS = (
    "case", "condition", "date", "nav_addition_micro", "open_rights_after_close_micro", "paid_by_close_micro",
    "paid_at_close_micro", "available_at_open_micro",
)


def write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    body = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
    path.write_text(body + "\n", encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source = Inputs(args.root)
    slices, unsupported, cuts, feed_rows, diffs = [], [], [], [], []
    experiment = Experiment()
    phase = "STATIC_FEED"
    static = synthetic = {"status": "UNKNOWN"}
    try:
        by_year, trading, windows, _ = build_calendar(source)
        queries, validated, slices, unsupported, cuts, reverse = inspect_feed(source, windows)
        feed_rows, august = feed_probes(queries, validated)
        static = static_summary(slices, unsupported, cuts, reverse, august)
        phase = "SYNTHETIC_RIGHTS"
        source.raw(PRIOR)
        verify_fixture_ids(source)
        history = exit_history(experiment, by_year, trading, windows)
        endpoint = endpoint_example(experiment, by_year, trading, windows)
        diffs, basis = basis_experiment(experiment, by_year, trading, windows)
        synthetic = {
            "status": "OK", "scope": "SYNTHETIC_RIGHTS_ONLY", "exit_history": history,
            "year_endpoint": endpoint, "basis": basis, "actual_spendability": "UNKNOWN",
        }
    except InputStop as exc:
        failed = {"status": "STOP", "scope": phase, "issue": exc.issue}
        if phase == "STATIC_FEED":
            static = failed
        else:
            synthetic = failed
    args.output.mkdir(parents=True, exist_ok=False)
    write_json(args.output / "input_versions.json", {"base_commit": BASE_SHA, "sha256": source.hashes})
    write_json(args.output / "summary.json", {"static": static, "synthetic": synthetic})
    write_json(args.output / "synthetic_evidence.json", experiment.evidence)
    write_csv(args.output / "slices.csv", slices, SLICE_FIELDS)
    write_csv(args.output / "boundaries.csv", [*feed_rows, *experiment.boundaries], BOUNDARY_FIELDS)
    write_csv(args.output / "future_cutoffs.csv", cuts, CUT_FIELDS)
    write_csv(args.output / "unsupported.csv", unsupported, UNSUPPORTED_FIELDS)
    write_csv(args.output / "synthetic_differences.csv", diffs, DIFF_FIELDS)
    (args.output / "section.md").write_text(section(static, synthetic, diffs), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
