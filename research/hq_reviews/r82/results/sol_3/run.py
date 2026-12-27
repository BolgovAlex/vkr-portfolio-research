"""Дневные условия прав и изолированные искусственные проверки R82."""

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import importlib.util
import io
import json
from pathlib import Path


BASE_SHA = "5f48def0e203157db950e670252e2c42d7cca26e"
R82 = Path("research/hq_reviews/r82")
SHARED = R82 / "shared"
PANEL = Path("research/hq_reviews/r80/panel")
CALENDAR = SHARED / "calendar.csv"
SCHEDULE = SHARED / "schedule.csv"
EVENTS = SHARED / "events.csv"
LEGACY = Path("research/hq_reviews/r81/results/sol_3/adapter.py")
NO_DECISION = "NO_DECISION"
ACCESS = (NO_DECISION, "UNKNOWN", "OUTSIDE", "YES", "NO")


def load_adapter(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


adapter = load_adapter(Path(__file__).with_name("adapter.py"), "r82_sol3_adapter")
YEARS = tuple(adapter.END)
MICRO = adapter.MICRO
UNKNOWN = adapter.UNKNOWN
OUTSIDE = adapter.OUTSIDE


class Inputs:
    def __init__(self, root):
        path = R82 / "sol_3.sha256"
        raw = (root / path).read_bytes()
        self.root = root
        self.pinned = {name: digest for digest, name in (line.split(maxsplit=1) for line in raw.decode().splitlines())}
        self.hashes = {path.as_posix(): sha256(raw).hexdigest()}

    def raw(self, path):
        name = path.as_posix()
        try:
            raw = (self.root / path).read_bytes()
        except FileNotFoundError:
            raise adapter.ContractError("STOP", name, "MISSING_PINNED_FILE") from None
        digest = sha256(raw).hexdigest()
        adapter.require(digest == self.pinned.get(name), name, "INPUT_HASH_MISMATCH")
        self.hashes[name] = digest
        return raw

    def rows(self, path):
        return list(csv.DictReader(io.StringIO(self.raw(path).decode("utf-8"), newline="")))


@dataclass(frozen=True)
class Calendar:
    year: str
    rows: tuple
    trading: tuple
    signals: tuple
    windows: dict


def indexed(records, fields, source):
    result = {}
    for row in records:
        key = tuple(row[name] for name in fields)
        adapter.require(key not in result, f"{source}/{'/'.join(key)}", "DUPLICATE_KEY")
        result[key] = row
    return result


def build_calendars(source):
    raw = source.rows(CALENDAR)
    indexed(raw, ("year", "date"), "calendar")
    schedule = indexed(source.rows(SCHEDULE), ("year", "signal"), "schedule")
    result, known_schedules = {}, set()
    for year in YEARS:
        rows = [row for row in raw if row["year"] == year]
        signals = tuple(row["date"] for row in rows if row["signal"] == "1")
        trading = tuple(row["date"] for row in rows if row["trading"] == "1")
        end = adapter.END[year]
        adapter.require(len(signals) == 12 and len(trading) == 253 and trading[-1] == end, year, "INCOMPLETE_TRADING_CALENDAR")
        checked, _, _ = adapter.read_calendar(rows, year, signals[-1], end)
        adapter.require(tuple(checked) == trading, year, "CALENDAR_TRADING_MISMATCH")
        windows = {}
        for i, signal in enumerate(signals):
            following = signals[i + 1] if i + 1 < len(signals) else end
            days = [day for day in trading if signal < day <= following]
            key = year, signal
            row = schedule.get(key)
            adapter.require(
                bool(days) and row is not None and row["slot"] == str(i + 1)
                and row["next_session"] == days[0] and row["end"] == days[-1],
                f"{year}/{signal}", "SCHEDULE_MISMATCH",
            )
            known_schedules.add(key)
            for day in days:
                windows[day] = signal
        result[year] = Calendar(year, tuple(rows), trading, signals, windows)
    adapter.require(len(raw) == sum(len(c.rows) for c in result.values()), "calendar", "UNKNOWN_START")
    adapter.require(schedule.keys() == known_schedules, "schedule", "SCHEDULE_KEYS_MISMATCH")
    return result


def positive_count(value, key):
    adapter.require(isinstance(value, str) and value.isascii() and value.isdigit(), key, "INVALID_EVENT_COUNT")
    try:
        return int(value)
    except ValueError:
        raise adapter.ContractError("STOP", key, "INVALID_EVENT_COUNT") from None


def day_index(rows, calendars, source):
    by_day = defaultdict(list)
    for row in rows:
        day_key = row["year"], row["date"]
        cal = calendars.get(row["year"])
        adapter.require(cal is not None and cal.windows.get(row["date"]) == row["signal"],
                        f"{'/'.join(day_key)}/{row['security_id']}", f"INVALID_{source}_WINDOW")
        by_day[day_key].append(row)
    return by_day


def rights_slice(calendar, day, day_rows, event_rows):
    """Формирует только условия прав на запрошенную дату, без состояния и цен."""
    year = calendar.year
    signal = calendar.windows.get(day)
    key = f"{year}/{day}"
    adapter.require(signal is not None, key, "DATE_OUTSIDE_TRADE_CALENDAR", UNKNOWN)
    adapter.require(bool(day_rows), key, "MISSING_DAILY_COVERAGE", UNKNOWN)
    quoted = indexed(day_rows, ("year", "date", "security_id"), "daily_rights")
    members, coverage = [], {}
    for (row_year, row_day, sid), row in quoted.items():
        adapter.require((row_year, row_day, row["signal"]) == (year, day, signal)
                        and bool(sid), key, "WRONG_DAILY_RIGHTS_KEY")
        coverage[sid] = positive_count(row["event_rows"], f"{key}/{sid}")
        if row["ordinal"]:
            members.append((positive_count(row["ordinal"], f"{key}/{sid}"), sid))
    members.sort()
    adapter.require([ordinal for ordinal, _ in members] == list(range(1, 17)), key, "ACTIVE_ORDINAL_MISMATCH")

    events = indexed(event_rows, ("year", "date", "security_id", "kind"), "rights_events")
    actual_counts = Counter()
    for (row_year, row_day, sid, kind), row in events.items():
        event_key = f"{key}/{sid}"
        adapter.require((row_year, row_day, row["signal"], row["trading"]) == (year, day, signal, "1")
                        and sid in coverage and bool(kind), event_key, "EVENT_OUTSIDE_DATED_SLICE")
        n = positive_count(row["rows"], event_key)
        adapter.require(n > 0, event_key, "INVALID_EVENT_COUNT")
        actual_counts[sid] += n
    for sid, n in coverage.items():
        adapter.require(n == actual_counts[sid], f"{key}/{sid}", "COVERAGE_EVENT_MISMATCH")
    active = [sid for _, sid in members]
    return {
        "year": year, "signal": signal, "date": day, "active": active,
        "ids": [*active, *sorted(coverage.keys() - set(active))],
        "coverage": dict(sorted(coverage.items())), "events": [events[key] for key in sorted(events)],
    }


def dated_rights(calendar, day, daily, events):
    key = calendar.year, day
    return rights_slice(calendar, day, daily.get(key, ()), events.get(key, ()))


def compare_access(next_signal, available):
    if next_signal == NO_DECISION:
        return NO_DECISION
    if available == UNKNOWN:
        return UNKNOWN
    if available == OUTSIDE:
        return OUTSIDE
    return "YES" if available <= next_signal else "NO"


def classify_conditions(event, calendar):
    year, day, sid = (event[name] for name in ("year", "date", "security_id"))
    key = f"{year}/{day}/{sid}"
    pos = bisect_left(calendar.signals, day)
    next_signal = calendar.signals[pos] if pos < len(calendar.signals) else NO_DECISION
    try:
        planned, rate = adapter.event_terms(event, year, key)
    except adapter.ContractError as error:
        planned, rate = UNKNOWN, None
        payment = available = UNKNOWN
        held_status, reason = "STOP", error.issue["reason"]
    else:
        payment = adapter.plan_close(calendar.trading, planned) or OUTSIDE
        if payment == OUTSIDE:
            available = OUTSIDE
        else:
            i = bisect_left(calendar.trading, payment) + 1
            available = calendar.trading[i] if i < len(calendar.trading) else OUTSIDE
        held_status, reason = "OK", "SUPPORTED_DIVIDEND"
    access = compare_access(next_signal, available)
    return {
        "year": year, "signal": event["signal"], "date": day, "security_id": sid, "kind": event["kind"],
        "source_status": event["status"], "when_incoming_zero": "DIAGNOSTIC_ONLY",
        "when_incoming_positive": held_status, "condition_reason": reason,
        "rate_present_in_source": bool(event["cash_usd"]), "planned_present_in_source": bool(event["scheduled"]),
        "rate_micro_per_share": rate, "source_scheduled": event["scheduled"],
        "next_signal": next_signal, "payment": payment, "available": available, "access": access,
        "access_if_planned_were_available": compare_access(next_signal, planned),
        "access_if_payment_close_were_available": compare_access(next_signal, payment),
    }


def static_study(source, calendars):
    daily_rows = [row for year in YEARS for row in source.rows(PANEL / f"closes_{year}.csv")]
    daily = day_index(daily_rows, calendars, "COVERAGE")
    events = day_index(source.rows(EVENTS), calendars, "EVENT")
    conditions, sessions = [], []
    expected = {(year, day) for year, calendar in calendars.items() for day in calendar.windows}
    adapter.require(daily.keys() == expected, "daily", "INCOMPLETE_DAILY_GRID", UNKNOWN)
    for year, calendar in calendars.items():
        universe, known_active = set(), {}
        for day in calendar.windows:
            tape = dated_rights(calendar, day, daily, events)
            signal = tape["signal"]
            active = tape["active"]
            if signal not in known_active:
                known_active[signal] = active
                universe.update(active)
            adapter.require(active == known_active[signal] and universe == set(tape["ids"]),
                            f"{year}/{day}", "ACTIVE_OR_CUMULATIVE_SET_MISMATCH")
            sessions.append({
                "year": year, "signal": signal, "date": day, "active": len(active),
                "cumulative": len(tape["ids"]), "covered_event_rows": sum(tape["coverage"].values()),
            })
            for event in tape["events"]:
                row = classify_conditions(event, calendar)
                conditions.append({**row, "active": event["security_id"] in active})
    return daily, events, sessions, conditions


def split_source_demo(calendars, daily, events):
    year, day = "2019", "2019-03-04"
    calendar = calendars[year]
    prefix_daily = {key: value for key, value in daily.items() if key[0] == year and key[1] <= day}
    prefix_events = {key: value for key, value in events.items() if key[0] == year and key[1] <= day}
    before = dated_rights(calendar, day, daily, events)
    after = dated_rights(calendar, day, prefix_daily, prefix_events)
    adapter.require(before == after, f"{year}/{day}", "DAILY_SLICE_CHANGED_AFTER_FUTURE_REMOVAL")
    return after


def synthetic_account(model, prior, positions, rights):
    # Это входящий баланс для проверки прав. Касса и выручка других операций не моделируются.
    cash = 100_000 * MICRO
    marks = dict.fromkeys(positions, 1000)
    nav = cash + sum(positions.values()) * 10 * MICRO + sum(row["amount_micro"] for row in rights)
    return {
        "model": model, "date": prior, "stock": positions, "marks_cents": marks,
        "cash_micro": cash, "unsettled": [], "rights": rights, "nav_micro": nav,
    }


def synthetic_request(fixture, calendar, day, account):
    adapter.require(fixture["label"] == "SYNTHETIC" and fixture["year"] == calendar.year,
                    calendar.year, "SYNTHETIC_FIXTURE_REQUIRED")
    row = fixture["sessions"][day]
    coverage = dict.fromkeys(row["ids"], 0)
    for event in row["events"]:
        adapter.require(event["security_id"] in coverage, f"{calendar.year}/{day}", "SYNTHETIC_EVENT_OUTSIDE_IDS")
        coverage[event["security_id"]] += int(event["rows"])
    return {
        "op": "rights", "model": account["model"], "year": calendar.year, "signal": row["signal"],
        "date": day, "synthetic": True, "calendar": list(calendar.rows), "account": account,
        "ids": row["ids"], "coverage": coverage, "events": row["events"],
    }


def simulate_rights_only(fixture, calendar, previous_version):
    year = calendar.year
    daily = fixture["sessions"]
    signals = fixture["signals"]
    adapter.require(daily.keys() == calendar.windows.keys() and set(signals) == set(calendar.signals),
                    year, "SYNTHETIC_CALENDAR_MISMATCH")
    rows, regression, representative = [], [], {}
    for model in adapter.MODELS:
        stock, remaining = {}, []
        prior = calendar.trading[0]
        for day in calendar.trading[1:]:
            account = synthetic_account(model, prior, stock, remaining)
            request = synthetic_request(fixture, calendar, day, account)
            signal = request["signal"]
            adapter.require(signal == calendar.windows[day], f"{year}/{day}", "SYNTHETIC_SIGNAL_MISMATCH")
            response = adapter.process(request)
            adapter.require(response["status"] == "OK", f"{year}/{day}/{model}", "SYNTHETIC_RIGHTS_BASE_FAILED")
            adapter.require(
                sum(row["amount_micro"] for row in remaining) + response["earned_micro"] - response["paid_micro"]
                == sum(row["amount_micro"] for row in response["rights"]),
                f"{year}/{day}/{model}", "RIGHTS_AMOUNT_IDENTITY_MISMATCH",
            )
            if day == calendar.trading[1]:
                old = previous_version.process(request)
                regression.append({
                    "year": year, "model": model, "date": day, "stock_before": stock,
                    "event": request["events"][0], "r81": old, "r82": response,
                })
                adapter.require(old["status"] == "OK" and len(old["earned"]) == len(old["paid"]) == 1
                                and old["earned"][0]["amount_micro"] == 0,
                                f"{year}/{day}/{model}", "R81_FIRST_SESSION_BUG_NOT_REPRODUCED")
                adapter.require(
                    not (response["earned"] or response["paid"] or response["rights"])
                    and [item["reason"] for item in response["diagnostics"]] == ["NO_INCOMING_POSITION"],
                    f"{year}/{day}/{model}", "R82_FIRST_SESSION_CREATED_RIGHT",
                )
                if model == "H":
                    representative["first"] = request

            paid_after_exit = [right for right in response["paid"] if stock.get(right["security_id"], 0) == 0]
            is_first_close = day == signals[signal]["next_session"]
            if is_first_close and signal == calendar.signals[1] and model == "H":
                representative["second"] = request
            if paid_after_exit and model == "H" and "departed_payment" not in representative:
                representative["departed_payment"] = {"day": day, "paid": paid_after_exit, "stock_before": stock}
                representative["departed_payment_request"] = request
            close_stock = (
                {sid: value["shares"] for sid, value in signals[signal]["targets"].items() if value["shares"] > 0}
                if is_first_close else stock
            )
            rows.append({
                "year": year, "model": model, "signal": signal, "date": day, "status": response["status"],
                "incoming_names": len(stock), "outgoing_names": len(close_stock),
                "earned_keys": len(response["earned"]), "paid_keys": len(response["paid"]),
                "open_keys": len(response["rights"]), "earned_micro": response["earned_micro"],
                "paid_micro": response["paid_micro"], "remaining_micro": sum(row["amount_micro"] for row in response["rights"]),
                "held_zero_rate_keys": sum(row["amount_micro"] == 0 for row in response["earned"]),
                "diagnostic_keys": len(response["diagnostics"]),
                "paid_without_incoming_stock_micro": sum(row["amount_micro"] for row in paid_after_exit),
            })
            stock, prior, remaining = close_stock, day, response["rights"]
        if model == "H":
            representative["terminal_rights"] = remaining
    return rows, regression, representative


def check_probe(name, request, status):
    response = adapter.process(request)
    adapter.require(response["status"] == status, name, "UNEXPECTED_PROBE_STATUS")
    day = request["date"]
    return {
        "name": name, "phase": "rights", "year": request["year"], "date": day, "book": request["model"],
        "scope": f"SYNTHETIC_RIGHTS/{request['year']}/{day}",
        "last_verified_close": request["account"]["date"], "account_before": request["account"],
        "response": response,
    }


def probes_for(fixture, calendar, representative):
    year = calendar.year
    base = representative["second"]
    first = representative["first"]
    event, *others = base["events"]
    sid = event["security_id"]
    result = [
        check_probe("duplicate", {
            **base, "events": [event, event, *others], "coverage": {**base["coverage"], sid: 2},
        }, "STOP"),
        check_probe("split_held", {
            **base, "events": [{**event, "kind": "splits", "status": "STOP", "ratio": "2/1"}, *others],
        }, "STOP"),
        check_probe("missing_coverage", {
            **base, "coverage": {s: n for s, n in base["coverage"].items() if s != sid},
        }, UNKNOWN),
        check_probe("missing_reported_event", {**base, "events": others}, "STOP"),
        check_probe("unknown_term_held", {**base, "events": [{**event, "scheduled": ""}, *others]}, "STOP"),
        check_probe("unknown_rate_held", {
            **base, "events": [{**event, "status": UNKNOWN, "cash_usd": "", "scheduled": ""}, *others],
        }, "STOP"),
        check_probe("future_event", {
            **base, "events": [{**event, "date": calendar.trading[calendar.trading.index(base["date"]) + 1]}, *others],
        }, "STOP"),
        check_probe("real_mode_refused", {**first, "synthetic": False}, "STOP"),
        check_probe("unknown_no_incoming_position", {
            **first, "events": [{**first["events"][0], "status": UNKNOWN, "cash_usd": "", "scheduled": ""}],
        }, "OK"),
        check_probe("positive_rate_no_incoming_position", {
            **first, "events": [{**first["events"][0], "cash_usd": "0.125"}],
        }, "OK"),
    ]
    thin = {
        **fixture,
        "signals": {signal: row for signal, row in fixture["signals"].items() if signal <= base["date"]},
        "sessions": {day: row for day, row in fixture["sessions"].items() if day <= base["date"]},
    }
    # Календарь известен заранее, события и будущий состав исключены из повторного запроса.
    earlier = synthetic_request(thin, calendar, base["date"], base["account"])
    adapter.require(earlier == base and adapter.process(earlier) == adapter.process(base),
                    f"{year}/{base['date']}", "SYNTHETIC_DEPENDS_ON_FUTURE_OBSERVATIONS")
    return result, earlier == base


def summarize_access(access):
    totals = Counter(row["access"] for row in access)
    by_date = defaultdict(set)
    for row in access:
        by_date[row["year"], row["date"]].add(row["access"])
    return {
        "active_dividend_keys": len(access), "distinct_right_dates": len(by_date),
        "keys_by_access": {status: totals[status] for status in ACCESS},
        "right_dates_with_each_access": {status: sum(status in values for values in by_date.values()) for status in ACCESS},
        "false_yes_from_scheduled": sum(row["access_if_planned_were_available"] == "YES" and row["access"] != "YES" for row in access),
        "false_yes_from_payment_close": sum(row["access_if_payment_close_were_available"] == "YES" and row["access"] != "YES" for row in access),
        "payment_outside": sum(row["payment"] == OUTSIDE for row in access),
        "available_outside": sum(row["available"] == OUTSIDE for row in access),
    }


def synthetic_summary(rows, representatives):
    books = {}
    for year in YEARS:
        books[year] = {}
        for model in adapter.MODELS:
            history = [row for row in rows if row["year"] == year and row["model"] == model]
            books[year][model] = {
                "days": len(history), "earned_micro": sum(row["earned_micro"] for row in history),
                "paid_micro": sum(row["paid_micro"] for row in history),
                "remaining_micro": history[-1]["remaining_micro"],
                "paid_without_incoming_stock_micro": sum(row["paid_without_incoming_stock_micro"] for row in history),
                "positive_holding_zero_rate_rows": sum(row["held_zero_rate_keys"] for row in history),
            }
        books[year]["sample_paid_after_exit"] = representatives[year]["departed_payment"]
        books[year]["terminal_rights"] = representatives[year]["terminal_rights"]
    return books


def summarize_static(sessions, conditions):
    div = [row for row in conditions if row["active"] and row["kind"] == "dividends"]
    return {
        "base_commit": BASE_SHA, "status": "OK", "scope": "US_DEVELOPMENT_CALENDAR_AND_EVENTS_ONLY",
        "sessions_checked": len(sessions),
        "event_keys": len(conditions),
        "incoming_positive_stops": dict(sorted(Counter(
            row["condition_reason"] for row in conditions if row["when_incoming_positive"] == "STOP"
        ).items())),
        "access_by_year": {year: summarize_access([row for row in div if row["year"] == year]) for year in YEARS},
        "access_total": summarize_access(div),
        "witness_planned_false_yes": next(
            row for row in div if row["access_if_planned_were_available"] == "YES" and row["access"] != "YES"
        ),
        "actual_payment_date": UNKNOWN, "actual_spendability": UNKNOWN,
    }


def md_row(fields):
    return "| " + " | ".join(map(str, fields)) + " |"


def usd(micro, digits=3):
    return format(Fraction(micro, MICRO), f".{digits}f").replace(".", ",")


def synthetic_text(books):
    if not books:
        return ["Вымышленный переход не подтвержден, см. отдельный отчет", ""]
    book = books["2021"]["H"]
    sample = books["2021"]["sample_paid_after_exit"]
    paid = sample["paid"][0]
    return [
        "На первых вымышленных закрытиях 02.01.2019 и 04.01.2021 у CUSIP.ZZ0000002 нет входящих акций. "
        "В R81 нулевая запись попадает и в начисление, и в погашение. В R82 остается только диагностика. "
        "На последующей сессии поддержанное событие с нулевой ставкой при положительной позиции "
        "сохраняет ключ права и может погаситься в тот же день",
        "",
        "На каждом вымышленном календаре проверены 252 дня для H, B и M. "
        f"На одну книгу пришлось {usd(book['earned_micro'])} USD начислений, "
        f"{usd(book['paid_micro'])} USD условных погашений и {usd(book['remaining_micro'], 0)} USD за горизонтом. "
        "Позиции для вызовов заданы ручными вымышленными целями, переносится только очередь прав",
        "",
        f"Право на {usd(paid['amount_micro'])} USD по {paid['security_id']} от {paid['origin']} сохраняется после полной продажи. "
        f"Плановый срок {paid['planned']} приходится на выходной, погашение происходит на закрытии {sample['day']} "
        "уже при нулевом остатке",
        "",
    ]


def section(result, synthetic):
    if result["status"] != "OK":
        issue = result["issues"][0]
        return (
            "## Права и доступность к следующему решению\n\n"
            f"Проверка остановлена на {issue['key']}. Код {issue['reason']}, зависимый результат UNKNOWN\n"
        )
    groups = [*result["access_by_year"].items(), ("Всего", result["access_total"])]
    access_rows = [
        md_row([
            label, row["active_dividend_keys"], *(row["keys_by_access"][status] for status in ("YES", "NO", "UNKNOWN", "OUTSIDE", NO_DECISION)),
            row["false_yes_from_scheduled"],
        ])
        for label, row in groups
    ]
    dates = [
        md_row([
            label, row["distinct_right_dates"],
            *(row["right_dates_with_each_access"][status] for status in ("YES", "NO", "UNKNOWN", "OUTSIDE", NO_DECISION)),
        ])
        for label, row in groups
    ]
    witness = result["witness_planned_false_yes"]
    stop = result["incoming_positive_stops"]
    return "\n".join([
        "## Когда право превращается в ресурс следующего решения",
        "",
        f"В двух отдельных стартах США 2019 и 2021 годов проверены {result['sessions_checked']} торговые сессии "
        f"и {result['event_keys']} записей событий. Дневные условия относятся к составу последнего сигнала "
        "строго до данной даты, включая покрытие ранее активных выпусков. Статическая выдача не содержит счета и цен",
        "",
        "На вымышленном счете начисление определяется по входящему количеству $q$ и известной ставке $a$ в USD на акцию. "
        "Если $q>0$ и условия допустимы, сумма права равна $qa$, включая нулевую ставку. "
        "Если $q=0$, запись события сохраняется в диагностике. Нового права и его погашения на этой записи нет. "
        "Прежнее право погашается по своему сроку независимо от текущего остатка",
        "",
        f"На положительном входящем остатке зависимая операция остановилась бы по "
        f"{stop.get('UNSUPPORTED_EVENT_TERMS', 0)} записям дивидендов без поддержанных условий и "
        f"{stop.get('UNRESOLVED_BASIS', 0)} сплитам. Неполная ставка или неизвестный срок "
        "не создают права. Неторговый известный срок дает другую ситуацию: PLAN_CLOSE переносит "
        "погашение на закрытие первой торговой сессии не ранее срока",
        "",
        "Пусть $d$ - дата права, $t$ - плановый срок, $p$ - допустимая сессия погашения, "
        "$u$ - первое торговое открытие строго позже $p$, а $s^*$ - ближайший сигнал не раньше $d$ того же старта. "
        "К решению деньги доступны по условной модели тогда, когда $u\\le s^*$. "
        "Если в день решения погашение происходит на закрытии, условие использования к этому решению не выполнено",
        "",
        "Знаменатель в первой таблице - число записей dividends по активным выпускам. "
        "При отсутствии сигнала сохраняются сами сроки и статус NO_DECISION",
        "",
        "| Старт | Ключей | YES | NO | UNKNOWN | OUTSIDE | NO_DECISION | Ложных YES по плановому сроку |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
        *access_rows,
        "",
        "Одна дата права может включать несколько выпусков с разными статусами. "
        "Во второй таблице такая дата считается в каждом соответствующем столбце",
        "",
        "| Старт | Разных дат права | Дат с YES | Дат с NO | Дат с UNKNOWN | Дат с OUTSIDE | Дат с NO_DECISION |",
        "|---|---:|---:|---:|---:|---:|---:|",
        *dates,
        "",
        f"Например, право {witness['security_id']} от {witness['date']} имеет плановый срок "
        f"{witness['source_scheduled']}, совпадающий с датой следующего сигнала. "
        f"Погашение приходится на закрытие {witness['payment']}, условная доступность на открытие "
        f"{witness['available']}. Это NO к решению {witness['next_signal']}, "
        "хотя сравнение только по плановой дате или по дате погашения дало бы YES",
        "",
        *synthetic_text(synthetic),
        "Фактическое зачисление, доступность денег по счету и итог рыночного расчета UNKNOWN",
        "",
    ])


SESSION_FIELDS = ("year", "signal", "date", "active", "cumulative", "covered_event_rows")
ACCESS_FIELDS = ("year", "signal", "date", "security_id", "next_signal", "payment", "available", "access")
CONDITION_FIELDS = ACCESS_FIELDS + (
    "kind", "active", "source_status", "when_incoming_zero", "when_incoming_positive",
    "condition_reason", "rate_present_in_source", "planned_present_in_source", "rate_micro_per_share",
    "source_scheduled", "access_if_planned_were_available", "access_if_payment_close_were_available",
)
SYNTHETIC_FIELDS = (
    "year", "model", "signal", "date", "status", "incoming_names", "outgoing_names",
    "earned_keys", "paid_keys", "open_keys", "earned_micro", "paid_micro", "remaining_micro",
    "held_zero_rate_keys", "diagnostic_keys", "paid_without_incoming_stock_micro",
)


def write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows({field: row[field] for field in fields} for row in rows)


def write_json(path, value):
    body = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    path.write_text(body + "\n", encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source = Inputs(args.root)
    calendars, sessions, conditions, snapshot = {}, [], [], None
    try:
        calendars = build_calendars(source)
        daily, events, sessions, conditions = static_study(source, calendars)
        snapshot = split_source_demo(calendars, daily, events)
        result = summarize_static(sessions, conditions)
    except adapter.ContractError as exc:
        result = {
            "base_commit": BASE_SHA, "status": "STOP", "phase": "STATIC_RIGHTS",
            "dependent_scope": "R82_SOL_3_STATIC", "dependent_status": UNKNOWN, "issues": [exc.issue],
        }

    rows, regressions, representatives, probes = [], [], {}, []
    causal, synthetic = {}, {}
    synthetic_result = {"scope": "SYNTHETIC_RIGHTS_ONLY", "status": UNKNOWN}
    if calendars:
        try:
            source.raw(LEGACY)
            old = load_adapter(args.root / LEGACY, "r82_r81_sol3_regression")
            for year, calendar in calendars.items():
                fixture = json.loads(source.raw(SHARED / f"synthetic_{year}.json"))
                local, reg, demo = simulate_rights_only(fixture, calendar, old)
                cases, unchanged = probes_for(fixture, calendar, demo)
                rows.extend(local)
                regressions.extend(reg)
                representatives[year] = demo
                probes.extend(cases)
                causal[year] = unchanged
            synthetic = synthetic_summary(rows, representatives)
            synthetic_result = {
                "scope": "SYNTHETIC_RIGHTS_ONLY", "status": "OK", "right_calls": len(rows),
                "books": synthetic, "future_removal_unchanged": causal, "negative_and_boundary_probes": probes,
            }
        except adapter.ContractError as exc:
            synthetic_result = {
                "scope": "SYNTHETIC_RIGHTS_ONLY", "status": "STOP", "phase": "SYNTHETIC_RIGHTS",
                "dependent_status": UNKNOWN, "issues": [exc.issue],
                "completed_right_calls": len(rows), "completed_years": list(representatives),
            }

    args.output.mkdir(parents=True, exist_ok=False)
    write_json(args.output / "input_versions.json", {"base_commit": BASE_SHA, "sha256": source.hashes})
    write_json(args.output / "summary.json", result)
    write_json(args.output / "static_snapshot.json", snapshot)
    write_json(args.output / "synthetic_summary.json", synthetic_result)
    write_json(args.output / "synthetic_first_sessions.json", regressions)
    write_csv(args.output / "sessions.csv", sessions, SESSION_FIELDS)
    write_csv(args.output / "conditions.csv", conditions, CONDITION_FIELDS)
    write_csv(args.output / "access.csv", (row for row in conditions if row["active"] and row["kind"] == "dividends"), ACCESS_FIELDS)
    write_csv(args.output / "synthetic_days.csv", rows, SYNTHETIC_FIELDS)
    (args.output / "section.md").write_text(section(result, synthetic), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
