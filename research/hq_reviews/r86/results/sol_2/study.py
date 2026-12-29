"""Сверка разрешенных проекций и расчет R86 без чтения исходных носителей"""

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from layer import KEY, PHASES, YEARS, Refusal, apply_row, need, needs_for_case, number, row_key


SOURCE = "908e0b2ae70ff365adea33568d6360745e4c7537"
HQ = Path("research/hq_reviews")
R82 = HQ / "r82/shared"
R85 = HQ / "r85"
R86 = HQ / "r86"
SETS = ("CUMULATIVE", "ACTIVE", "R85_UPPER")


@dataclass
class Inputs:
    coverage: dict
    originals: dict
    queue: dict
    recoveries: dict
    events: dict
    event_scope: dict
    overlap: dict


def verify_inputs(root):
    hashes = {}
    manifest = root / R86 / "sol_2.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, name = line.split(maxsplit=1)
        file = root / name
        need(file.is_file(), name, "Отсутствует закрепленная проекция", "UNKNOWN")
        need(sha256(file.read_bytes()).hexdigest() == expected, name, "Проекция расходится с SHA-256 описи")
        hashes[name] = expected
    return hashes


def read_rows(root, path):
    with (root / path).open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        rows = list(reader)
        need(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames)
             and all(None not in row and None not in row.values() for row in rows),
             path.as_posix(), "Структура CSV нарушена")
        return rows


def indexed(rows, kind):
    result = {}
    for row in rows:
        key = row_key(row, kind(row) if callable(kind) else kind)
        need(key not in result, "/".join(key), "Дубликат ключа проекции")
        result[key] = row
    return result


def same_keys(left, right, reason):
    differences = left ^ right
    if differences:
        key = min(differences)
        raise Refusal("STOP", "/".join(key), reason)


def verify_grid(root, coverage):
    calendar = read_rows(root, R82 / "calendar.csv")
    schedule = read_rows(root, R82 / "schedule.csv")
    expected = {}
    for year in YEARS:
        trading = [row["date"] for row in calendar if row["year"] == year and row["trading"] == "1"]
        signals = [row["date"] for row in calendar if row["year"] == year and row["signal"] == "1"]
        windows = [row for row in schedule if row["year"] == year]
        need(len(trading) == 253 and trading == sorted(set(trading)) and len(signals) == len(windows) == 12,
             year, "Неполная сетка календаря")
        for window, signal, end in zip(windows, signals, [*signals[1:], trading[-1]], strict=True):
            days = [when for when in trading if signal < when <= end]
            need(days and window["signal"] == signal and window["next_session"] == days[0]
                 and window["end"] == end, f"{year}/{signal}", "Окно расходится с календарем")
            expected[year, signal, signal, "MARK"] = "0"
            expected.update({(year, signal, when, "CLOSE"): str(int(i == 0))
                             for i, when in enumerate(days)})
    actual = {(year, signal, when, phase) for year, signal, when, _, phase in coverage}
    same_keys(expected.keys(), actual, "Фаза R85 расходится с сеткой")
    for key, row in coverage.items():
        year, signal, when, _, phase = key
        need(row["first"] == expected[year, signal, when, phase],
             "/".join(key), "Неверная граница первой сессии")


def load_inputs(root):
    coverage = indexed(read_rows(root, R85 / "results/sol_2/output/coverage.csv"), lambda r: r["phase"])
    verify_grid(root, coverage)
    originals = indexed(read_rows(root, R82 / "marks.csv"), "MARK")
    for year in YEARS:
        rows = read_rows(root, HQ / f"r80/panel/closes_{year}.csv")
        need(all(row["year"] == year for row in rows), year, "Закрытие чужого старта")
        originals.update(indexed(rows, "CLOSE"))
    same_keys(coverage.keys(), originals.keys(), "Исходная цена и покрытие R85 расходятся")
    for key, row in originals.items():
        is_active = coverage[key]["group"] in ("NEW", "KEEP")
        need(bool(row["ordinal"]) == is_active, "/".join(key), "Ранг расходится с составом R85")

    queue = indexed(read_rows(root, R86 / "queue.csv"), lambda row: row["kind"])
    recoveries = indexed(read_rows(root, R86 / "shared/recovery.csv"), lambda row: row["kind"])
    same_keys(queue.keys(), recoveries.keys(), "Очередь расходится с опубликованной проекцией")
    for key, entry in queue.items():
        need(all(recoveries[key][field] == value for field, value in entry.items()),
             "/".join(key), "Изменилась причина или приоритет очереди")

    events = indexed(read_rows(root, R82 / "events.csv"), lambda row: row["kind"])
    event_scope = indexed(read_rows(root, R85 / "results/sol_3/output/events.csv"), lambda row: row["kind"])
    same_keys(events.keys(), event_scope.keys(), "События R82 и R85 расходятся")
    event_counts = Counter()
    for key, row in events.items():
        scope = event_scope[key]
        closing_key = (*key[:4], "CLOSE")
        need(closing_key in coverage and scope["phase"] == "CLOSE" and scope["status"] == row["status"]
             and scope["scheduled"] == (row["scheduled"] or "UNKNOWN")
             and scope["source_rows"] == row["rows"]
             and scope["unsupported"] == str(int(row["kind"] != "dividends" or row["status"] != "CONDITIONAL"))
             and all(scope[field] == coverage[closing_key][field]
                     for field in ("group", "first", "incoming_possible")),
             "/".join(key), "Событие, статус или условие остатка расходятся с R85")
        event_counts[closing_key] += number(row["rows"], "/".join(key))
    for key, row in originals.items():
        if key[-1] == "CLOSE":
            expected = number(row["event_rows"], "/".join(key), zero=True)
            need(event_counts[key] == expected, "/".join(key), "Число событий расходится с исходным закрытием")

    missing = {key for key, row in originals.items() if row["status"] == "UNKNOWN"}
    price_queue = {key for key in queue if key[-1] in PHASES}
    event_queue = {key for key, row in event_scope.items() if row["unsupported"] == "1"}
    same_keys(queue.keys(), missing | event_queue, "Очередь неполна относительно исходных пропусков")
    need(len(price_queue) == 424 and len(event_queue) == 40, "queue", "Изменился размер очереди")
    overlap = indexed(read_rows(root, R85 / "acceptance/output/overlap.csv"), "CLOSE")
    focus_prices = {key for key in price_queue if queue[key]["focus"] == "1"}
    focus_events = {(*key[:4], "CLOSE") for key in event_queue if queue[key]["focus"] == "1"}
    same_keys(focus_prices, focus_events, "Приоритеты очереди цены и события различаются")
    same_keys(focus_prices, overlap.keys(), "Приоритеты расходятся с принятыми совпадениями")
    same_keys(focus_prices, {key for key in missing if coverage[key]["price_possible"] == "1"},
              "Приоритеты расходятся с верхним набором R85")
    same_keys(focus_events, {(*key[:4], "CLOSE") for key in event_queue
                            if event_scope[key]["incoming_possible"] == "1"},
              "Приоритеты расходятся с возможным входящим остатком")
    need(len(overlap) == 20, "overlap", "Изменился знаменатель приоритетов")
    return Inputs(coverage, originals, queue, recoveries, events, event_scope, overlap)


def apply_prefix(keys, inputs, through=None):
    """Читать только строки ключей до включительной границы"""
    cursor = None
    for key in keys:
        if through is not None and key > through:
            break
        phase = key[-1]
        close_events = ()
        proof = None
        if phase == "CLOSE":
            event_keys = [(*key[:4], kind) for kind in ("dividends", "splits")]
            close_events = [inputs.events[k] for k in event_keys if k in inputs.events]
            proof = inputs.recoveries.get(event_keys[0])
        result = apply_row(cursor, phase, inputs.originals[key], inputs.recoveries.get(key), close_events, proof)
        if result["status"] != "OK":
            issue = result["issues"][0]
            raise Refusal(result["status"], issue["key"], issue["reason"])
        cursor = result["cursor"]
        need(tuple(cursor) == key, "/".join(key), "Примененная строка расходится с запрошенным ключом")
        yield key, result["row"]


def price_gaps(inputs, prices):
    for key, entry in sorted(inputs.queue.items()):
        if key[-1] not in PHASES:
            continue
        scope = inputs.coverage[key]
        saved = inputs.recoveries[key]
        price = prices[key]
        yield dict(zip(KEY, key[:4], strict=True)) | dict(
            phase=key[-1], reason=entry["reason"], focus=entry["focus"],
            group=scope["group"], first=scope["first"], price_possible=scope["price_possible"],
            candidate_cents=saved["candidate_cents"], valuation_cents=price["valuation_cents"],
            recovery=price["recovery"], signal_available=price["signal_available"],
            execution_available=price["execution_available"],
        )


def focus_and_cases(inputs, prices):
    focus, cases = [], []
    for key, overlap in sorted(inputs.overlap.items()):
        price, scope = prices[key], inputs.coverage[key]
        event_key = (*key[:4], overlap["event"])
        source, proof = inputs.events[event_key], inputs.recoveries[event_key]
        need(overlap["group"] == scope["group"] and overlap["reason"] == price["original_reason"],
             "/".join(key), "Приоритет расходится с фазой или составом")
        cash_only = price["recovery"] == "CASH_ONLY"
        common = dict(zip(KEY, key[:4], strict=True)) | dict(phase="CLOSE", group=scope["group"], first=scope["first"])
        line = dict(common, recovery=price["recovery"], valuation_cents=price["valuation_cents"],
                    first_close=overlap["first_close"], kind=overlap["event"],
                    source_event_status=source["status"], event_basis=proof["source_status"],
                    conditional_rate_usd=proof["rate_usd"] if cash_only else "",
                    payment_date=proof["scheduled"], payment_model="OUTSIDE_DEVELOPMENT" if cash_only else "UNKNOWN")
        focus.append(line)
        for before, after in ((False, False), (False, True), (True, False), (True, True)):
            needs, condition = needs_for_case(scope, before, after)
            row = dict(common, before_positive=int(before), after_positive=int(after),
                       admissible=int(needs is not None), condition=condition)
            if needs is None:
                cases.append(dict(row, valuation_needed=None, new_accrual_needed=None, execution_need=None,
                                  valuation_gap=None, accrual_rate_gap=None, new_accrual_gap=None, both_gap=None))
                continue
            valuation_gap = int(needs["valuation_needed"] and not price["valuation_available"])
            accrual_gap = int(needs["new_accrual_needed"] and source["status"] != "CONDITIONAL")
            cases.append(dict(row, valuation_needed=needs["valuation_needed"],
                              new_accrual_needed=needs["new_accrual_needed"], execution_need=needs["execution_need"],
                              valuation_gap=valuation_gap, accrual_rate_gap=int(accrual_gap and not line["conditional_rate_usd"]),
                              new_accrual_gap=accrual_gap, both_gap=int(valuation_gap and accrual_gap)))
    return focus, cases


def in_set(scope, set_name):
    if set_name == "CUMULATIVE":
        return True
    if set_name == "ACTIVE":
        return scope["group"] in ("NEW", "KEEP")
    return scope["price_possible"] == "1"


def coverage_stats(inputs, prices):
    result = []
    for year in YEARS:
        for phase in PHASES:
            for set_name in SETS:
                keys = [key for key, scope in inputs.coverage.items()
                        if key[0] == year and key[-1] == phase and in_set(scope, set_name)]
                observed = sum(prices[key]["original_cents"] is not None for key in keys)
                avail = "valuation_available" if phase == "CLOSE" else "signal_available"
                usable = sum(prices[key][avail] for key in keys)
                result.append(dict(
                    year=year, phase=phase, set=set_name, rows=len(keys),
                    original_available=observed, old_gaps=len(keys) - observed, phase_available=usable,
                    new_gaps=len(keys) - usable, cash_only=usable - observed,
                    signal_available=sum(prices[key]["signal_available"] for key in keys),
                    execution_available=sum(prices[key]["execution_available"] for key in keys),
                    old_gap_dates=len({key[2] for key in keys if prices[key]["original_cents"] is None}),
                    new_gap_dates=len({key[2] for key in keys if not prices[key][avail]}),
                ))
    return result


def earliest(inputs, prices, cases):
    selected = defaultdict(set)
    upper = inputs.coverage
    for key, row in prices.items():
        scope = upper[key]
        if key[-1] == "CLOSE":
            if scope["price_possible"] == "1" and not row["valuation_available"]:
                selected["VALUATION"].add(key)
            if scope["order_possible"] == "1" and not row["execution_available"]:
                selected["EXECUTION"].add(key)
        elif scope["price_possible"] == "1" and not row["signal_available"]:
            selected["SIGNAL"].add(key)

    for key, row in inputs.event_scope.items():
        if row["unsupported"] == "1" and row["incoming_possible"] == "1":
            selected["NEW_ACCRUAL"].add((*key[:4], "CLOSE"))
    for row in cases:
        if row["both_gap"] == 1:
            selected["BOTH"].add(tuple(row[name] for name in (*KEY, "phase")))

    result = []
    for year in YEARS:
        for name in ("VALUATION", "NEW_ACCRUAL", "BOTH", "SIGNAL", "EXECUTION"):
            found = sorted(key for key in selected[name] if key[0] == year)
            days = sorted({key[2] for key in found})
            first_keys = [key for key in found if key[2] == days[0]] if days else []
            if not first_keys:
                first_keys = [(year, "", "", "", "MARK" if name == "SIGNAL" else "CLOSE")]
            for key in first_keys:
                result.append(dict(zip(KEY, key[:4], strict=True)) | dict(
                    phase=key[-1], dependence=name, status="POSSIBLE" if days else "NONE_IN_PROJECTION",
                    keys=len(found), dates=len(days),
                ))
    return sorted(result, key=lambda row: tuple(row[name] for name in (*KEY, "phase", "dependence")))


def run_study(inputs):
    prices = dict(apply_prefix(sorted(inputs.coverage), inputs))
    focus, cases = focus_and_cases(inputs, prices)
    by_year = {year: dict(
        focus=sum(row["year"] == year for row in focus),
        restored_focus=sum(row["year"] == year and row["recovery"] == "CASH_ONLY" for row in focus),
        possible_case_rows=sum(row["year"] == year and row["admissible"] for row in cases),
        both_gaps=sum(row["year"] == year and row["both_gap"] == 1 for row in cases),
        valuation_gaps=sum(row["year"] == year and row["valuation_gap"] == 1 for row in cases),
        new_accrual_gaps=sum(row["year"] == year and row["new_accrual_gap"] == 1 for row in cases),
    ) for year in YEARS}
    return dict(prices=list(prices.values()), gaps=list(price_gaps(inputs, prices)),
                focus=focus, cases=cases, coverage=coverage_stats(inputs, prices),
                first_gaps=earliest(inputs, prices, cases), year_summary=by_year,
                outcomes=dict(sorted(Counter(row["recovery"] for row in prices.values()).items())))
