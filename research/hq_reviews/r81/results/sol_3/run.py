"""Статическая длительность прав и вымышленные проверки модуля R81."""

import argparse
from bisect import bisect_left
from collections import Counter
import csv
from datetime import date
from fractions import Fraction
from hashlib import sha256
import importlib.util
import io
import json
from pathlib import Path
from statistics import median


def load_adapter():
    spec = importlib.util.spec_from_file_location("r81_sol3_adapter", Path(__file__).with_name("adapter.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


adapter = load_adapter()
BASE_SHA = "d887d4f0f6c96e9dda334298c8bf450bb206435c"
R81 = Path("research/hq_reviews/r81")
PANEL = Path("research/hq_reviews/r80/panel")
CALENDAR = PANEL / "calendar.csv"
EVENTS = PANEL / "events.csv"
SCHEDULE = R81 / "shared/schedule.csv"
ARTIFICIAL = R81 / "shared/artificial.json"
LEGACY = Path("research/hq_reviews/r58/results/sol_3/adapter.py")
YEARS = tuple(adapter.END)
MICRO = adapter.MICRO
UNKNOWN = adapter.UNKNOWN
OUTSIDE = adapter.OUTSIDE


class Inputs:
    def __init__(self, root):
        self.root = root
        path = R81 / "sol_3.sha256"
        raw = (root / path).read_bytes()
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


def indexed(records, fields, source):
    result = {}
    for row in records:
        key = tuple(row[name] for name in fields)
        adapter.require(key not in result, f"{source}/{'/'.join(key)}", "DUPLICATE_KEY")
        result[key] = row
    return result


def calendar_and_windows(source):
    calendar = source.rows(CALENDAR)
    indexed(calendar, ("year", "date"), "calendar")
    schedules = indexed(source.rows(SCHEDULE), ("year", "signal"), "schedule")
    by_year = {year: [row for row in calendar if row["year"] == year] for year in YEARS}
    adapter.require(sum(map(len, by_year.values())) == len(calendar), "calendar", "UNKNOWN_START")
    windows, trades, dates_by_year = {}, {}, {}
    signals_seen = set()
    for year, rows in by_year.items():
        tail = adapter.END[year]
        signals = [row["date"] for row in rows if row["signal"] == "1"]
        trading = [row["date"] for row in rows if row["trading"] == "1"]
        adapter.require(len(signals) == 12 and len(trading) == 253 and trading[-1] == tail, year, "INCOMPLETE_STATIC_CALENDAR")
        checked, _, _ = adapter.read_calendar(rows, year, signals[-1], tail)
        adapter.require(checked == trading, year, "STATIC_TRADING_MISMATCH")
        trades[year] = trading
        dates_by_year[year] = {row["date"]: row for row in rows}
        for slot, signal in enumerate(signals, start=1):
            next_signal = signals[slot] if slot < len(signals) else tail
            days = [day for day in trading if signal < day <= next_signal]
            row = schedules.get((year, signal))
            adapter.require(
                bool(days) and row is not None and row["slot"] == str(slot)
                and row["next_session"] == days[0] and row["end"] == days[-1],
                f"{year}/{signal}", "SCHEDULE_MISMATCH",
            )
            signals_seen.add((year, signal))
            for day in days:
                windows[year, day] = signal
    adapter.require(signals_seen == schedules.keys(), "schedule", "SCHEDULE_KEYS_MISMATCH")
    return by_year, dates_by_year, trades, windows


def read_event_tape(source, windows):
    daily = {}
    for year in YEARS:
        path = PANEL / f"closes_{year}.csv"
        for key, row in indexed(source.rows(path), ("year", "date", "security_id"), path.as_posix()).items():
            adapter.require(key[0] == year and windows.get(key[:2]) == row["signal"],
                            "/".join(key), "PRICE_OUTSIDE_TRADING_WINDOW")
            daily[key] = int(row["event_rows"])
    adapter.require({key[:2] for key in daily} == windows.keys(), "closes", "MISSING_DAILY_COVERAGE", UNKNOWN)
    events = indexed(source.rows(EVENTS), ("year", "date", "security_id"), EVENTS.as_posix())
    for key, row in events.items():
        adapter.require(key in daily and row["trading"] == "1" and row["signal"] == windows[key[:2]],
                        "/".join(key), "EVENT_OUTSIDE_DATED_COVERAGE")
    for key, expected in daily.items():
        actual = int(events[key]["rows"]) if key in events else 0
        adapter.require(actual == expected, "/".join(key), "COVERAGE_EVENT_MISMATCH")
    return daily, list(events.values())


def elapsed(origin, target):
    return (date.fromisoformat(target) - date.fromisoformat(origin)).days


def wait_measure(rate, trading, start_i, index, stage_age, stage_status):
    if index is None:
        close = None
        lag_sessions = len(trading) - 1 - start_i + stage_age
        lag_days = elapsed(trading[start_i], trading[-1]) + stage_age
        bound = "LOWER_BOUND"
    else:
        close = trading[index]
        lag_sessions = index - start_i
        lag_days = elapsed(trading[start_i], close)
        bound = "EXACT"
    return {
        "status": stage_status, "date": close, "bound": bound, "sessions": lag_sessions, "calendar_days": lag_days,
        "usd_sessions_per_share": rate * lag_sessions, "usd_calendar_days_per_share": rate * lag_days,
    }


def event_wait(event, trading, days):
    year, origin, security = (event[name] for name in ("year", "date", "security_id"))
    key = f"{year}/{origin}/{security}"
    metadata = {name: event[name] for name in ("year", "signal", "date", "security_id", "kind", "status")}
    metadata["source_status"] = metadata.pop("status")
    try:
        planned, per_share = adapter.event_terms(event, year, key)
    except adapter.ContractError as exc:
        return {
            **metadata, "status": exc.status, "reason": exc.issue["reason"], "planned": None, "usd_per_share": None,
            "scheduled_nontrading": None, "pay": None, "open": None,
        }
    rate = Fraction(per_share, MICRO)
    origin_i = bisect_left(trading, origin)
    adapter.require(origin_i < len(trading) and trading[origin_i] == origin, key, "RIGHT_ORIGIN_NOT_TRADING")
    pay = adapter.plan_close(trading, planned)
    if pay is None:
        adapter.require(planned == OUTSIDE, key, "MISSING_PLAN_CLOSE_IN_START", UNKNOWN)
        p_index = a_index = None
    else:
        p_index = bisect_left(trading, pay)
        a_index = p_index + 1 if p_index + 1 < len(trading) else None
    return {
        **metadata, "status": "OK", "reason": None, "planned": planned, "usd_per_share": rate,
        "scheduled_nontrading": days[planned]["trading"] == "0" if planned != OUTSIDE else None,
        "pay": wait_measure(rate, trading, origin_i, p_index, 1, "CONDITIONAL" if pay is not None else OUTSIDE),
        "open": wait_measure(rate, trading, origin_i, a_index, 2 if pay is None else 1, "CONDITIONAL" if a_index is not None else OUTSIDE),
    }


def static_study(source):
    calendar, days, trades, windows = calendar_and_windows(source)
    coverage, events = read_event_tape(source, windows)
    waits = [event_wait(event, trades[event["year"]], days[event["year"]]) for event in events]
    return calendar, coverage, waits


def make_request(case, model, calendar, full_calendar=False):
    adapter.require(case["label"] == "SYNTHETIC", "artificial", "SYNTHETIC_REQUIRED")
    coverage = dict.fromkeys(case["ids"], 0)
    for event in case["events"]:
        coverage[event["security_id"]] += int(event["rows"])
    rows = calendar[case["year"]]
    return {
        "op": "rights", "model": model, "year": case["year"], "signal": case["signal"], "date": case["date"],
        "synthetic": True, "account": {**case["account"], "model": model}, "ids": case["ids"],
        "calendar": rows if full_calendar else [row for row in rows if row["date"] <= case["date"]],
        "coverage": coverage, "events": case["events"],
    }


def approved_examples(cases, calendar):
    result = []
    for i, case in enumerate(cases, start=1):
        for model in adapter.MODELS:
            request = make_request(case, model, calendar)
            response = adapter.process(request)
            adapter.require(response["status"] == "OK", f"artificial/{i}/{model}", "SHARED_EXAMPLE_FAILED")
            result.append({"case": i, "model": model, "op": "rights", "request": request, "response": response})
    return result


def probe(name, request, status):
    response = adapter.process(request)
    adapter.require(response["status"] == status, name, "PROBE_STATUS_MISMATCH")
    return {"name": name, "request": request, "response": response}


def post_exit_examples(base, calendar):
    events = [{**event, "scheduled": "2019-02-02"} if event["cash_usd"] != "0" else event for event in base["events"]]
    friday = probe("weekend_plan", {**base, "events": events}, "OK")
    carry = friday["response"]["rights"]
    former = next(event["security_id"] for event in events if event["cash_usd"] != "0")
    comparisons = []
    for sale in (False, True):
        stock = {sid: q for sid, q in base["account"]["stock"].items() if not (sale and sid == former)}
        marks = {sid: base["account"]["marks_cents"][sid] for sid in stock}
        sales = [{"security_id": former, "origin": "2019-02-01", "release": "2019-02-06", "amount_micro": 90_000_000}] if sale else []
        cash = base["account"]["cash_micro"] + friday["response"]["paid_micro"]
        nav = cash + sum(row["amount_micro"] for row in [*carry, *sales]) + sum(q * marks[sid] * 10_000 for sid, q in stock.items())
        account = {
            "model": base["model"], "date": "2019-02-01", "stock": stock, "marks_cents": marks,
            "cash_micro": cash, "nav_micro": nav, "rights": carry, "unsettled": sales,
        }
        request = {
            **base, "date": "2019-02-04", "account": account, "events": [], "coverage": dict.fromkeys(base["ids"], 0),
            "calendar": [row for row in calendar["2019"] if row["date"] <= "2019-02-04"],
        }
        comparisons.append(probe("fully_sold_before_payment" if sale else "held_on_payment", request, "OK"))
    return friday, *comparisons


def boundary_example(year, calendar):
    days = calendar[year]
    trading = [row["date"] for row in days if row["trading"] == "1"]
    day, prior = trading[-1], trading[-2]
    signal = [row["date"] for row in days if row["signal"] == "1" and row["date"] < day][-1]
    sid = "CUSIP.ZZ0000081"
    cash = 100_000_000
    account = {
        "model": "H", "date": prior, "stock": {sid: 1}, "marks_cents": {sid: 1000},
        "cash_micro": cash, "nav_micro": cash + 10_000_000, "rights": [], "unsettled": [],
    }
    event = {
        "year": year, "date": day, "signal": signal, "security_id": sid, "trading": "1", "kind": "dividends",
        "status": "CONDITIONAL", "cash_usd": "0.5", "ratio": "", "scheduled": OUTSIDE, "rows": "1",
    }
    return probe(f"last_session_{year}", {
        "op": "rights", "model": "H", "year": year, "date": day, "signal": signal,
        "synthetic": True, "account": account, "calendar": days, "ids": [sid], "coverage": {sid: 1}, "events": [event],
    }, "OK")


def first_session_example(year, calendar):
    days = calendar[year]
    trading = (row["date"] for row in days if row["trading"] == "1")
    signal, day = next(trading), next(trading)
    sid = "CUSIP.ZZ0000081"
    return probe(f"first_session_{year}", {
        "op": "rights", "model": "H", "year": year, "date": day, "signal": signal,
        "synthetic": True, "calendar": [row for row in days if row["date"] <= day],
        "ids": [sid], "coverage": {sid: 0}, "events": [],
        "account": {"model": "H", "date": signal, "stock": {}, "marks_cents": {},
                    "cash_micro": 100_000 * MICRO, "nav_micro": 100_000 * MICRO, "rights": [], "unsettled": []},
    }, "OK")


def artificial_probes(cases, calendar):
    base = make_request(cases[1], "H", calendar)
    blank = make_request(cases[0], "H", calendar)
    first, second = base["events"]
    sid = first["security_id"]
    weekend, retained, sold = post_exit_examples(base, calendar)
    unheld = {
        **first, "security_id": blank["ids"][0], "date": blank["date"], "signal": blank["signal"],
        "status": "UNKNOWN", "cash_usd": "", "scheduled": "",
    }
    declared = {**blank["coverage"], unheld["security_id"]: 1}
    full = make_request(cases[1], "H", calendar, full_calendar=True)
    adapter.require(adapter.process(base) == adapter.process(full), "synthetic/calendar_prefix", "FUTURE_CALENDAR_CHANGED_RESPONSE")
    return [
        weekend, retained, sold,
        *(first_session_example(year, calendar) for year in ("2020", "2021")),
        *(boundary_example(year, calendar) for year in ("2020", "2021")),
        probe("unheld_unknown_event", {**blank, "events": [unheld], "coverage": declared}, "OK"),
        probe("missing_coverage", {**base, "coverage": {k: v for k, v in base["coverage"].items() if k != sid}}, UNKNOWN),
        probe("missing_reported_event", {**base, "events": [second]}, "STOP"),
        probe("duplicate_event", {**base, "events": [first, first, second], "coverage": {**base["coverage"], sid: 2}}, "STOP"),
        probe("held_split", {**base, "events": [{**first, "kind": "splits", "status": "CONDITIONAL"}, second]}, "STOP"),
        probe("held_unknown", {**base, "events": [{**first, "status": "UNKNOWN", "cash_usd": "", "scheduled": ""}, second]}, "STOP"),
        probe("held_unscheduled", {**base, "events": [{**first, "scheduled": ""}, second]}, "STOP"),
        probe("future_event", {**base, "events": [{**first, "date": "2019-02-04"}, second]}, "STOP"),
        probe("wrong_signal_window", {**base, "signal": "2018-12-31"}, "STOP"),
        probe("wrong_nav", {**base, "account": {**base["account"], "nav_micro": base["account"]["nav_micro"] + 1}}, "STOP"),
        probe("not_synthetic", {**base, "synthetic": False}, "STOP"),
    ]


def stage_statistics(known, stage):
    exact = [row[stage] for row in known if row[stage]["bound"] == "EXACT"]
    lower = [row[stage] for row in known if row[stage]["bound"] == "LOWER_BOUND"]
    stats = {"exact": len(exact), "lower_bound": len(lower)}
    for unit in ("sessions", "calendar_days"):
        values = [item[unit] for item in exact]
        stats[f"min_exact_{unit}"] = min(values, default=None)
        stats[f"max_exact_{unit}"] = max(values, default=None)
        stats[f"median_exact_{unit}"] = median(values) if values else None
    return stats


def statistics(waits):
    known = [row for row in waits if row["status"] == "OK"]
    blocked = Counter(row["reason"] for row in waits if row["status"] != "OK")
    return {
        "registered_events": len(waits), "known_dividends": len(known), "other_or_unknown_events": len(waits) - len(known),
        "zero_rate_dividends": sum(row["usd_per_share"] == 0 for row in known),
        "scheduled_nontrading": sum(row["scheduled_nontrading"] is True for row in known),
        "blocked_reasons": dict(sorted(blocked.items())),
        "pay": stage_statistics(known, "pay"), "open": stage_statistics(known, "open"),
    }


def summarize(coverage, waits, examples, probes):
    known = [row for row in waits if row["status"] == "OK"]
    return {
        "base_commit": BASE_SHA, "scope": "US_DEVELOPMENT_ONE_SHARE_STATIC_AND_SYNTHETIC_ACCOUNTS",
        "status": "OK", "daily_keys_checked": len(coverage),
        "by_year": {year: statistics([row for row in waits if row["year"] == year]) for year in YEARS},
        "total": statistics(waits),
        "first_nontrading_plan": next((row for row in known if row["scheduled_nontrading"]), None),
        "first_pay_outside": next((row for row in known if row["pay"]["status"] == OUTSIDE), None),
        "first_pay_inside_open_outside": next(
            (row for row in known if row["pay"]["status"] == "CONDITIONAL" and row["open"]["status"] == OUTSIDE), None,
        ),
        "shared_examples": len(examples),
        "synthetic_probe_statuses": {probe["name"]: probe["response"]["status"] for probe in probes},
        "actual_payment_date": UNKNOWN, "actual_payment_amount_micro": UNKNOWN, "actual_spendability": UNKNOWN,
    }


def number(value, digits=4):
    return "UNKNOWN" if value is None else format(Fraction(value), f".{digits}f").replace(".", ",")


def md_row(fields):
    return "| " + " | ".join(map(str, fields)) + " |"


def section(result, examples, probes):
    if result["status"] != "OK":
        issue = result["issues"][0]
        return (
            "## Перенос учета прав и выплат\n\n"
            f"Проверка остановлена на {issue['key']}. Код {issue['reason']}, зависимый результат UNKNOWN\n"
        )
    groups = [*result["by_year"].items(), ("Всего", result["total"])]
    report = [
        md_row([
            label, row["registered_events"], row["known_dividends"], row["scheduled_nontrading"],
            row["pay"]["exact"], row["pay"]["lower_bound"], row["open"]["exact"], row["open"]["lower_bound"],
        ])
        for label, row in groups
    ]
    weekend = result["first_nontrading_plan"]
    outside = result["first_pay_outside"]
    last = result["first_pay_inside_open_outside"]
    witness = [
        md_row([
            item["security_id"], item["date"], item["planned"], item[stage]["date"] or OUTSIDE, label,
            ("≥ " if item[stage]["bound"] == "LOWER_BOUND" else "") + str(item[stage]["sessions"]),
            ("≥ " if item[stage]["bound"] == "LOWER_BOUND" else "") + str(item[stage]["calendar_days"]),
            ("≥ " if item[stage]["bound"] == "LOWER_BOUND" else "") + number(item[stage]["usd_calendar_days_per_share"]),
        ])
        for item in (weekend, outside, last) for stage, label in (("pay", "Погашение"), ("open", "Открытие"))
    ]
    case = next(row["response"] for row in examples if row["case"] == 2 and row["model"] == "H")
    demo = {row["name"]: row["response"] for row in probes}
    return "\n".join([
        "## Сколько времени право остается недоступным для новой покупки",
        "",
        "На трех календарных стартах США 2019-2021 сверены торговые даты, окна сигналов и покрытие зарегистрированных "
        "событий на дневных ключах. Все суммы этого расчета относятся к одной условной акции, без портфельного счета",
        "",
        "Модуль начисляет право до сделок дня по количеству во входящем состоянии. "
        "Поддержанный дивиденд со ставкой $a$ дает сумму $q a$ в USD на $q$ акций. "
        "Условное погашение PLAN_CLOSE проводится после торгов первой сессии не ранее планового срока. "
        "Использование денег в модели начинается на первом торговом открытии строго позже погашения",
        "",
        "Если $d$ - дата права, а $t$ - закрытие погашения или открытие доступности, "
        "то считаются разность номеров торговых сессий и разность календарных дат $t-d$. "
        "Произведение ставки на длительность ожидания в USD-днях на акцию равно $a(t-d)$. "
        "При закрытии в день начисления календарное ожидание до погашения равно нулю, "
        "а до доступности остается как минимум одна сессия",
        "",
        "| Старт | Записей событий | Дивиденды с условиями | Неторговый срок | Погашение внутри | Погашение OUTSIDE | Открытие внутри | Открытие OUTSIDE |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
        *report,
        "",
        f"Из {result['daily_keys_checked']} сверенных дневных ключей в расчет длительности вошли "
        f"{result['total']['known_dividends']} зарегистрированных дивидендов. "
        f"Еще {result['total']['other_or_unknown_events']} событий не дают пригодного набора суммы и срока. "
        "Маркер OUTSIDE сохраняет открытое право, неявный или пустой срок его не заменяет",
        "",
        "За краем старта даты не восстанавливаются. Для неизвестного за горизонтом погашения нижняя граница "
        "равна времени от права до последнего закрытия плюс один шаг. Для доступности в том же случае добавляются "
        "два шага, поскольку следующее открытие строго позже закрытия погашения. "
        "Если последнее закрытие само погашает право, до открытия остается как минимум один шаг. "
        "Это нижние границы отдельно в торговых сессиях и календарных днях, без предположений о праздниках за отсечкой",
        "",
        "| Выпуск | Дата права | Плановый срок | Дата стадии | Стадия | Сессии | Календарные дни | USD-дни на акцию |",
        "|---|---|---|---|---|---:|---:|---:|",
        *witness,
        "",
        f"Например, {weekend['security_id']} с правом {weekend['date']} на "
        f"{number(weekend['usd_per_share'], 2)} USD имеет неторговый срок {weekend['planned']}. "
        f"Условное закрытие {weekend['pay']['date']} дает {weekend['pay']['calendar_days']} календарных дней ожидания, "
        f"то есть {number(weekend['pay']['usd_calendar_days_per_share'], 2)} USD-дня на акцию. "
        f"До следующего открытия {weekend['open']['date']} показатель равен "
        f"{number(weekend['open']['usd_calendar_days_per_share'], 2)} USD-дня на акцию",
        "",
        "В вымышленном счете на 01.02.2019 старая позиция из 10 акций имеет ставку 0,125 USD. "
        f"Начислено {number(Fraction(case['earned_micro'], MICRO), 2)} USD, включая сохраненный ключ нулевой ставки. "
        f"Погашено {number(Fraction(case['paid_micro'], MICRO), 2)} USD, включая старое право на 2,00 USD. "
        "Если новый срок поставить на субботу 02.02, новое право переходит к закрытию понедельника 04.02. "
        f"После вымышленной продажи всей позиции погашается та же сумма "
        f"{number(Fraction(demo['fully_sold_before_payment']['paid_micro'], MICRO), 2)} USD, "
        "поскольку основание возникло до продажи. Эти деньги не финансируют покупки дня погашения",
        "",
        "Операция принимает события только на переданную дату. Пропущенное покрытие, повтор события, "
        "неизвестное условие или сплит при положительном остатке блокируют зависимый расчет. "
        "При отсутствии позиции неподдержанная строка остается в диагностике. Фактическое зачисление и расходуемость UNKNOWN",
        "",
    ])


WAIT_PREFIX = ("year", "signal", "date", "security_id", "kind", "source_status", "status", "reason", "planned", "usd_per_share", "scheduled_nontrading")
MEASURE_FIELDS = ("status", "date", "bound", "sessions", "calendar_days", "usd_sessions_per_share", "usd_calendar_days_per_share")
WAIT_FIELDS = WAIT_PREFIX + tuple(f"{stage}_{field}" for stage in ("pay", "open") for field in MEASURE_FIELDS)


def waits_csv(path, waits):
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=WAIT_FIELDS, lineterminator="\n")
        writer.writeheader()
        for row in waits:
            data = {field: row[field] for field in WAIT_PREFIX}
            for stage in ("pay", "open"):
                measure = row[stage] or {}
                data.update({f"{stage}_{field}": measure.get(field) for field in MEASURE_FIELDS})
            writer.writerow(data)


def encode_fraction(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def write_json(path, value):
    body = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=encode_fraction)
    path.write_text(body + "\n", encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source = Inputs(args.root)
    try:
        source.raw(LEGACY)
        calendar, coverage, waits = static_study(source)
        cases = json.loads(source.raw(ARTIFICIAL))
        examples = approved_examples(cases, calendar)
        probes = artificial_probes(cases, calendar)
        result = summarize(coverage, waits, examples, probes)
    except adapter.ContractError as exc:
        waits, examples, probes = [], [], []
        result = {
            "status": "STOP", "dependent_status": UNKNOWN, "issues": [exc.issue],
            "actual_spendability": UNKNOWN,
        }
    args.output.mkdir(parents=True, exist_ok=False)
    write_json(args.output / "input_versions.json", {"base_commit": BASE_SHA, "sha256": source.hashes})
    write_json(args.output / "summary.json", result)
    write_json(args.output / "examples.json", examples)
    write_json(args.output / "supplemental.json", [row for row in probes if row["response"]["status"] == "OK"])
    write_json(args.output / "negative.json", [row for row in probes if row["response"]["status"] != "OK"])
    for year in YEARS:
        waits_csv(args.output / f"waits_{year}.csv", [row for row in waits if row["year"] == year])
    (args.output / "section.md").write_text(section(result, examples, probes), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
