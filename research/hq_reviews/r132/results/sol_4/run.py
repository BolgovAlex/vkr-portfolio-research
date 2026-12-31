"""Сетка целых покупок на сохраненных целях и капиталах R131"""

import csv
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[2]))

from r130.results.sol_2.api import prepare_prices
from r131.results.sol_4.api import target_weights
from r132 import feed
from r132.results.sol_4.api import BP, ZERO, ReserveError, first_drop_bp, lot_at, verify_point

NEXT_CLOSE = dict(zip(feed.DAYS, feed.CALENDAR[1:], strict=True))
PRIORS = ("STRICT", "FLAT")
FAMILIES = ("notional", "changed_budget", "zero_budget")


@dataclass
class Study:
    orders: list = field(default_factory=list)
    dates: list = field(default_factory=list)
    stops: list = field(default_factory=list)
    totals: dict = field(default_factory=lambda: defaultdict(Counter))
    transitions: dict = field(default_factory=lambda: defaultdict(set))
    thresholds: Counter = field(default_factory=Counter)


def _one(reader, data, day):
    try:
        blocks = tuple(reader(data, first=day, through=day))
    except KeyError as error:
        if error.args == (day,):
            return None
        raise
    if not blocks:
        return None
    if len(blocks) != 1 or blocks[0]["day"] != day:
        raise ValueError("Нужен один блок на закрепленной дате")
    return blocks[0]


def _base_row(day, book, bp, prior):
    return {"day": day, "book": book, "bp": bp, "prior": prior}


def _stop(study, day, book, bp, prior, reason):
    key = _base_row(day, book, bp, prior)
    study.orders.append({k: key[k] for k in ("day", "book", "bp")} | {"positive": None, "missing": None})
    study.dates.append({
        **key, "status": "STOP", "targets": None, "known_price": None, "zero_known": None,
        "positive": None, "missing": None, "baseline_zero": None, "reduced": None,
        "lost_all": None, "any_purchase": None, "all_targets_buy": None,
        "first_threshold_touch": None, "any_integer_touch": None,
    })
    study.stops.append({**key, "reason": reason})
    study.totals[book, prior, bp].update(attempted=1, stopped=1)


def _threshold_checks(day, book, prior, initial, current, active, hints, bp):
    changed = {key for key in active if current[key] < initial[key]}
    predicted = {key for key, threshold in hints.items() if bp > threshold}
    if changed != predicted:
        raise ValueError(f"{day} {book} {prior}: первый порог расходится с количеством")
    return changed


def _record(study, day, book, prior, bp, nav, w, prices, result, baseline, previous, hints):
    quantities = result["quantities"]
    targets = {key for key, weight in w.items() if weight > 0}
    priced = {key for key in targets if prices[key] is not None}
    positive = {key for key in priced if quantities[key] > 0}
    zero = priced - positive
    missing = targets - priced
    compared = baseline is not None
    changed = _threshold_checks(day, book, prior, baseline, quantities, priced, hints, bp) if compared else set()
    rate = Fraction(bp, BP)
    gross = result["whole"] * nav
    baseline_value = None if not compared else sum((baseline[key] * prices[key] for key in priced), ZERO)
    nominal_at_base = gross / (1 + rate)
    paid_uplift = gross - nominal_at_base
    first_touch = sum(threshold == bp for threshold in hints.values()) if compared else None
    any_touch = sum(w[key] * nav == quantities[key] * prices[key] * (1 + rate) for key in positive)
    full = bool(targets) and positive == targets
    status = (
        "CASH_ONLY" if not targets else "UNKNOWN_NOMINAL" if not priced else "PARTIAL" if missing else "OK"
    )

    key = _base_row(day, book, bp, prior)
    study.orders.append({k: key[k] for k in ("day", "book", "bp")} | {"positive": len(positive), "missing": len(missing)})
    study.dates.append({
        **key, "status": status, "targets": len(targets), "known_price": len(priced),
        "zero_known": len(zero), "positive": len(positive), "missing": len(missing),
        "baseline_zero": sum(baseline[k] == 0 for k in priced) if compared else None,
        "reduced": len(changed) if compared else None,
        "lost_all": len(changed & zero) if compared else None,
        "any_purchase": bool(positive), "all_targets_buy": full,
        "first_threshold_touch": first_touch, "any_integer_touch": any_touch,
    })

    group = study.totals[book, prior, bp]
    assigned = sum((w[k] * nav for k in targets), ZERO)
    known_assigned = sum((w[k] * nav for k in priced), ZERO)
    group.update(
        attempted=1, ok=1, active=int(bool(targets)), all_known=int(bool(targets) and priced == targets),
        any_purchase=int(bool(positive)), all_buy=int(full),
        targets=len(targets), priced=len(priced), missing=len(missing), positive=len(positive), zero=len(zero),
        nav=nav, assigned=assigned, known_assigned=known_assigned,
        zero_budget=sum((w[k] * nav for k in zero), ZERO),
        missing_budget=result["unpriced"] * nav, rounding=result["rounding"] * nav,
        nominal=gross, commission=result["buy_fee"] * nav, cash=result["cash"] * nav,
        reserve=result["reserve"] * nav, uplift=paid_uplift, integer_touches=any_touch,
    )
    if compared:
        group.update(
            compared=1, compared_targets=len(targets), compared_priced=len(priced),
            compared_priced_usd=known_assigned, compared_targets_usd=assigned,
            reduced=len(changed), lost_all=len(changed & zero),
            reduced_budget=sum((w[k] * nav for k in changed), ZERO),
            removed_nominal=baseline_value - nominal_at_base,
            net_nominal_delta=gross - baseline_value, first_touches=first_touch,
        )
    if previous is not None:
        study.transitions[book, prior, bp, "notional"].update(
            (day, k) for k in priced if previous[k] != quantities[k]
        )
        study.transitions[book, prior, bp, "zero_budget"].update(
            (day, k) for k in zero if previous[k] > 0
        )
        study.transitions[book, prior, bp, "changed_budget"].update(
            (day, k) for k in changed if previous[k] == baseline[k]
        )


def _matches_reference(w, quantities, prior, reference):
    positive = sum(q is not None and q > 0 for q in quantities.values())
    missing = sum(q is None for q in quantities.values())
    targets = sum(weight > 0 for weight in w.values())
    zero = targets - positive - missing
    return (
        (positive, missing, targets, zero) == tuple(
            int(reference[key]) for key in ("positive", "missing", "targets", "zero")
        )
        and reference["prior"] == prior
        and reference["calendar_prior"] == prior
        and reference["all_whole"] == str(bool(targets) and targets == positive)
        and reference["priced_all"] == str(bool(targets) and not missing)
    )


def _book(study, job, signal, frame, book, order, w, problem, reference):
    day, prior = job["day"], order["prior"]
    if problem is None:
        try:
            nav = Fraction(str(order["nav"]))
            prepared, entries = prepare_prices(signal, w, frame)
            if prepared != w:
                raise ValueError("Подменилась карта целей")
            prices = {key: row["price"] for key, row in entries.items()}
            hints = {
                k: first_drop_bp(weight * nav, prices[k]) for k, weight in w.items()
                if weight and prices[k] is not None and lot_at(weight * nav, prices[k], 0) > 0
            }
        except (KeyError, ValueError):
            problem = "STOP_PREPARE_PRICE"

    baseline = previous = None
    for bp in feed.BPS:
        if problem:
            _stop(study, day, book, bp, prior, problem)
            continue
        try:
            sized = feed.size_at(job, signal, order["x"], order["nav"], frame, bp)
            verify_point(w, prices, nav, bp, sized)
            q = sized["quantities"]
            if previous is not None and any(q[k] > previous[k] for k in prices if q[k] is not None):
                raise ValueError("Немонотонное количество")
            if bp == 0:
                if reference is not None and not _matches_reference(w, q, prior, reference):
                    problem = "STOP_R131_CONTROL"
                    _stop(study, day, book, bp, prior, problem)
                    continue
                baseline = q
            _record(study, day, book, prior, bp, nav, w, prices, sized, baseline, previous, hints)
        except ReserveError:
            _stop(study, day, book, bp, prior, "STOP_RESERVE")
            continue
        except (KeyError, ValueError):
            _stop(study, day, book, bp, prior, "STOP_QUANTITY_OR_BALANCE")
            continue
        previous = q

    if baseline is not None:
        for threshold in hints.values():
            first = next((bp for bp in feed.BPS if bp > threshold), None)
            label = str(first) if first is not None else "ABOVE_GRID"
            study.thresholds[book, prior, label] += 1


def _ordered_records(data, days):
    """После локального отказа снова запросить следующий независимый сигнал"""
    stream = None
    blocked = False
    last = days[-1]
    for day in days:
        if blocked:
            yield day, None
            continue
        try:
            if stream is None:
                stream = iter(feed.records(data, first=day, through=last))
            job, orders, _nodes = next(stream)
        except OSError:
            blocked = True
            yield day, None
            continue
        except (KeyError, StopIteration, ValueError):
            stream = None
            yield day, None
            continue
        if (job.get("day"), job.get("end")) != (day, NEXT_CLOSE[day]) or set(orders) != set(feed.BOOKS):
            stream = None
            yield day, None
            continue
        yield day, (job, orders)


def analyze(data, first=feed.LATE, through=feed.LAST, *, references=None):
    study = Study()
    days = feed.DAYS[feed.DAYS.index(first):feed.DAYS.index(through) + 1]
    if not days:
        raise ValueError("Нужен непустой календарь сигналов")
    for day, record in _ordered_records(data, days):
        if record is None:
            for book in feed.BOOKS:
                for bp in feed.BPS:
                    _stop(study, day, book, bp, "UNKNOWN", "STOP_RECORDS")
            continue
        job, orders = record
        try:
            signal = _one(feed.signals, data, day)
            signal_problem = "MISSING_SIGNAL" if signal is None else None
        except (KeyError, OSError, ValueError):
            signal, signal_problem = None, "STOP_SIGNAL"
        weights, problems = {}, {}
        for book in feed.BOOKS:
            if signal_problem:
                problems[book] = signal_problem
                continue
            try:
                weights[book] = target_weights(job, signal, orders[book]["x"])
            except ValueError:
                problems[book] = "STOP_TARGET"
        frame = None
        if weights:
            try:
                frame = _one(feed.accounts, data, job["end"])
                if frame is None:
                    problem = "MISSING_FRAME"
                elif frame.get("start") != day:
                    problem = "STOP_FRAME_DATES"
                else:
                    problem = None
            except (KeyError, OSError, ValueError):
                problem = "STOP_FRAME"
            if problem is not None:
                for book in weights:
                    problems[book] = problem
        for book in feed.BOOKS:
            reference = None if references is None else references.get((day, book))
            problem = problems.get(book)
            if references is not None and reference is None:
                problem = problem or "STOP_MISSING_R131_CONTROL"
            _book(study, job, signal, frame, book, orders[book], weights.get(book), problem, reference)
    return study


def _read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def r131_references(root):
    base = root / "research/hq_reviews/r131/acceptance/output"
    positions = _read_csv(base / "positions.csv")
    calendar = {(row["day"], row["book"]): row["prior"] for row in _read_csv(base / "calendar.csv")}
    indexed = {
        (row["day"], row["book"]): row | {"calendar_prior": calendar.get((row["day"], row["book"]))}
        for row in positions
    }
    if len(indexed) != len(positions):
        raise ValueError("Повтор опубликованного контроля R131")
    return indexed


def main(root, output, data):
    from r132.results.sol_4.report import publish

    references = r131_references(root)
    study = analyze(data, references=references)
    if len(study.orders) != 3836:
        raise ValueError("Нужны все 3 836 ключей календаря, четырех политик и семи ставок")
    baseline = [row for row in study.dates if row["bp"] == 0]
    checks = {"matched": sum(row["status"] != "STOP" for row in baseline), "expected": len(baseline)}
    prefix = analyze(data, first=feed.LATE, through=feed.LATE, references=references)
    n = len(feed.BOOKS) * len(feed.BPS)
    if prefix.orders != study.orders[:n] or prefix.dates != study.dates[:n]:
        raise ValueError("Первые назначения изменились при ограничении данных одним сигналом")
    output.mkdir(parents=True, exist_ok=True)
    publish(output, study, checks)


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    main(root, output, data)
