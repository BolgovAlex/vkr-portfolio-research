"""Сводка условных покупок и переноса лотов на 137 закрытиях США"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r129.results.sol_3.api import SessionCalendar
from r131.results.sol_3.api import claims
from r133 import feed
from r133.results.sol_4.api import purchase
from r133.results.sol_4.report import section

BASE = "74fb54e6d988e543b390e061de7fc48b30609eb8"
METHOD = "29bd320246bfedceae323c72fe1066a876d3f8d4"
R132_ACCEPTED = "591b5ee07cdf38541e6d7013c1f225281926d2a1"
POSITIONS = ("day", "book", "positive", "missing")
COUNTS = ("targets", "positive", "missing", "zero", "transferred", "censored", "transfer_unknown")
RULES = ("any_purchase", "priced_all", "all_whole", "transfer_all", "price_and_transfer", "all_three")
DATES = ("day", "book", "end", "prior", "entry_session", "common_session", "status") + COUNTS + RULES
CASE_RIGHTS = ("elapsed", "pending", "unknown", "shared", "unresolved")
CASE_FIELDS = DATES + CASE_RIGHTS + ("entry_price_reasons", "rights_status", "execution")
STOPS = ("day", "book", "scope", "status", "reason")
CASES = (("2010-07-30", "H"), ("2012-12-31", "H"), ("2017-08-31", "M"))
BUCKETS = (
    "missing_price", "below_one_share", "positive_rounding", "nominal_transferred", "nominal_unverified",
)
MIN_MONEY_DATES = 5
DAYS = feed.DAYS[feed.DAYS.index(feed.LATE):]
CLOSES = dict(zip(feed.DAYS, feed.CALENDAR[1:], strict=True))


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def purchase_rules(counts):
    targets, positive = counts["targets"], counts["positive"]
    priced = targets > 0 and counts["missing"] == 0
    whole = targets > 0 and positive == targets
    transfer = positive > 0 and counts["transferred"] == positive
    values = positive > 0, priced, whole, transfer, priced and transfer, whole and transfer
    return dict(zip(RULES, values, strict=True))


def money_buckets(private):
    money = {key: Fraction(value) for key, value in private["money_usd"].items()}
    buckets = dict.fromkeys(BUCKETS, Fraction(0))
    assigned = Fraction(0)
    for row in private["positions"].values():
        budget = Fraction(row["budget_usd"])
        assigned += budget
        quantity = row["quantity"]
        if quantity is None:
            buckets["missing_price"] += budget
        elif quantity == 0:
            buckets["below_one_share"] += budget
        else:
            nominal = Fraction(row["nominal_usd"])
            buckets["positive_rounding"] += budget - nominal
            verified = row["transfer"]["status"] in ("UNCHANGED", "ADJUSTED")
            buckets["nominal_transferred" if verified else "nominal_unverified"] += nominal
    parts = (
        buckets["missing_price"] == money["unpriced"],
        buckets["below_one_share"] + buckets["positive_rounding"] == money["rounding"],
        buckets["nominal_transferred"] + buckets["nominal_unverified"] == money["whole"],
        sum(buckets.values()) == assigned,
        money["whole"] + money["unpriced"] + money["buy_fee"] + money["reserve"] == Fraction(private["nav_usd"]),
    )
    if not all(parts):
        raise ValueError("MONEY_PARTITION")
    return buckets, assigned, money


def public_money(totals, support, assigned, sums, n):
    if n < MIN_MONEY_DATES or assigned <= 0:
        return None

    def scale(amount):
        return round(float(100 * amount / assigned), 6)

    rare = [key for key, amount in totals.items() if amount and support[key] < MIN_MONEY_DATES]
    pct = {key: scale(value) for key, value in totals.items() if key not in rare}
    if rare:
        # Используем одну широкую статью вместе с малыми, чтобы их сумма не раскрывалась разностью
        broad = [key for key in pct if totals[key] > 0]
        if not broad:
            return None
        anchor = max(broad, key=support.get)
        pct.pop(anchor)
        rare.append(anchor)
        pct["merged"] = scale(sum(totals[key] for key in rare))
    return {
        "target_budget_pct": pct,
        "merged_categories": rare,
        "mean_assigned_usd": round(float(assigned / n), 2),
        "mean_buy_fee_usd": round(float(sums["buy_fee"] / n), 2),
        "mean_cash_reserve_usd": round(float(sums["reserve"] / n), 2),
        "buy_fee_pct_of_assigned": scale(sums["buy_fee"]),
        "reserve_pct_of_nav": round(float(100 * sums["reserve"] / sums["nav"]), 6),
    }


class BookTotals:
    def __init__(self):
        self.counts = Counter(dict.fromkeys((*COUNTS, *RULES, "accepted", "strict", "flat"), 0))
        self.money = Counter(dict.fromkeys(BUCKETS, Fraction(0)))
        self.money_dates = Counter()
        self.sums = Counter()
        self.reasons = Counter()
        self.assigned = Fraction(0)

    def add(self, answer, facts):
        private = answer["private"]
        buckets, assigned, money = money_buckets(private)
        self.counts.update(answer["public"])
        self.counts.update({key: int(facts[key]) for key in RULES})
        self.counts.update(("accepted", facts["prior"].lower()))
        self.money.update(buckets)
        self.money_dates.update(key for key, amount in buckets.items() if amount > 0)
        self.sums.update({"buy_fee": money["buy_fee"], "reserve": money["reserve"], "nav": Fraction(private["nav_usd"])})
        self.assigned += assigned
        for position in private["positions"].values():
            transfer = position["transfer"]
            if position["quantity"] is None:
                self.reasons["quantity", position["quantity_reason"]] += 1
            if transfer["status"] in ("UNKNOWN", "CENSORED"):
                self.reasons["transfer", transfer["first_reason"]] += 1

    def summary(self):
        return {
            "counts": dict(self.counts),
            "money": public_money(self.money, self.money_dates, self.assigned, self.sums, self.counts["accepted"]),
            "first_reasons": [
                {"stage": stage, "reason": reason, "positions": count}
                for (stage, reason), count in sorted(self.reasons.items())
            ],
        }


def index_rows(rows, fields):
    indexed = {tuple(row[key] for key in fields): row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError("DUPLICATE_PUBLIC_CONTROL")
    return indexed


def matches(facts, control):
    return (
        control is not None
        and (facts["end"], facts["prior"]) == (control["end"], control["prior"])
        and all(facts[key] == int(control[key]) for key in COUNTS)
        and all(facts[key] == (control[key] == "True") for key in ("priced_all", "all_whole"))
    )


def publish_facts(day, book, prior, answer, sessions, index):
    end = CLOSES[day]
    entry = sessions[index[day] + 1]
    common = sessions[index[end] + 1] if end != feed.END else None
    facts = dict(day=day, book=book, end=end, prior=prior, entry_session=entry, common_session=common)
    if answer is None:
        return facts | dict.fromkeys(COUNTS + RULES, "UNKNOWN") | {"status": "STOP"}
    private = answer["private"]
    if (private["entry_session"], private["common_session"]) != (entry, common):
        raise ValueError("PURCHASE_SESSION_MISMATCH")
    counts = answer["public"]
    if (counts["targets"] != counts["positive"] + counts["missing"] + counts["zero"]
            or counts["positive"] != counts["transferred"] + counts["censored"] + counts["transfer_unknown"]):
        raise ValueError("PURCHASE_COUNT_PARTITION")
    status = "UNKNOWN" if any(counts[key] for key in ("missing", "censored", "transfer_unknown")) else "OK"
    return facts | counts | purchase_rules(counts) | {"status": status}


def example(facts, answer, job, signal, size, frame, following, cal, control):
    observed = claims(job, signal, size["quantities"], frame, following, cal)
    keys = ("positive", "missing") + CASE_RIGHTS
    if not all(observed[key] == int(control[key]) for key in keys):
        raise ValueError("R131_EXAMPLE_CONTROL")
    reasons = Counter(
        row["quantity_reason"] for row in answer["private"]["positions"].values() if row["quantity"] is None
    )
    facts = facts | {key: observed[key] for key in CASE_RIGHTS}
    facts["entry_price_reasons"] = " ".join(f"{key}={value}" for key, value in sorted(reasons.items()))
    facts["rights_status"] = (
        "UNKNOWN" if observed["unknown"] or observed["unresolved"]
        else "PENDING" if observed["pending"] else "NO_PENDING_OBSERVED"
    )
    facts["execution"] = "UNKNOWN"
    return facts


def first_barrier(calendar, sessions, index):
    first = feed.FIRST
    ready = [book for book in feed.BOOKS if calendar[first, book]["ready"] == "True"]
    return {
        "first_signal": first,
        "first_session": sessions[index[first] + 1],
        "ready_books": ready,
        "first_nominal_signal": feed.LATE,
        "signals_before_nominal_coverage": feed.DAYS.index(feed.LATE),
        "reason": "NOMINAL_ENTRY_COVERAGE_STARTS_LATER",
        "continuous_stock_account": "STOP",
        "continuous_market_years_demonstrated": 0,
        "reference_years": 25,
        "execution": "UNKNOWN",
        "cash_receipt": "UNKNOWN",
    }


def accepted_slippage(rows):
    table = index_rows([row for row in rows if row["prior"] == "ALL"], ("book", "bp"))
    return {
        book: {
            str(bp): {
                "rate_bp": bp,
                "price_shift_pct": float(table[book, str(bp)]["price_shift_pct"]),
                "reduced": int(table[book, str(bp)]["reduced"]),
                "no_longer_positive": int(table[book, str(bp)]["lost_all"]),
                "pct_of_assigned_budget_affected": float(table[book, str(bp)]["pct_changed_of_all_target_budget"]),
            }
            for bp in (1, 100)
        }
        for book in feed.BOOKS
    }


def stop(day, book, scope, reason):
    return dict(day=day, book=book, scope=scope, status="STOP", reason=reason)


def analyze(data, controls, calendar, old_slippage):
    sessions = feed.sessions(feed.END)
    index = {day: i for i, day in enumerate(sessions)}
    cal = SessionCalendar(sessions)
    earliest = first_barrier(calendar, sessions, index)
    stops = [stop(earliest["first_signal"], "ALL", "CONTINUOUS_STOCK_ACCOUNT", earliest["reason"])]
    totals = {book: BookTotals() for book in feed.BOOKS}
    dates, cases = [], {}
    checked = checked_cases = 0

    stream = iter(feed.cuts(data, first=feed.LATE, through=feed.LAST))
    stream_failed = False
    for day in DAYS:
        try:
            cut = None if stream_failed else next(stream)
        except (OSError, EOFError, StopIteration, ValueError):
            stream_failed = True
            cut = None
        if cut is not None and (cut[0]["day"], cut[0]["end"]) != (day, CLOSES[day]):
            stream_failed = True
            cut = None
        for book in feed.BOOKS:
            control = controls.get((day, book))
            prior = "UNKNOWN"
            answer = None
            reason = None
            if cut is None:
                reason = "MISSING_OR_INVALID_CUT"
            else:
                job, orders, signal, frame, following, sizes = cut
                order = orders[book]
                prior = order["prior"]
                try:
                    answer = purchase(job, order, signal, sizes[book], frame, following)
                    json.dumps(answer, allow_nan=False)
                    facts = publish_facts(day, book, prior, answer, sessions, index)
                    if answer["private"]["reserve_status"] == "STOP":
                        reason = "PURCHASE_RESERVE_SHORTAGE"
                    elif not matches(facts, control):
                        reason = "R131_POSITIONS_CONTROL"
                    else:
                        totals[book].add(answer, facts)
                        checked += 1
                except ValueError:
                    reason = "INVALID_PURCHASE_EVIDENCE"
            if reason is not None:
                answer = None
                stops.append(stop(day, book, "NOMINAL_CUT", reason))
                facts = publish_facts(day, book, prior, None, sessions, index)
            dates.append(facts)
            if (day, book) in CASES:
                cases[day, book] = facts | dict.fromkeys(CASE_RIGHTS, "UNKNOWN") | {
                    "rights_status": "UNKNOWN", "execution": "UNKNOWN",
                }
                if answer is not None:
                    try:
                        cases[day, book] = example(
                            facts, answer, job, signal, sizes[book], frame, following, cal, control,
                        )
                        checked_cases += 1
                    except ValueError:
                        stops.append(stop(day, book, "RIGHTS_EXAMPLE", "R131_EXAMPLE_CONTROL"))

    stream_bad_end = False
    if not stream_failed:
        try:
            stream_bad_end = next(stream, None) is not None
        except (OSError, EOFError, ValueError):
            stream_bad_end = True
    if stream_bad_end:
        stops.append(stop(feed.LAST, "ALL", "NOMINAL_CUT_STREAM", "INVALID_STREAM_END"))

    books = {book: totals[book].summary() for book in feed.BOOKS}
    summary = {
        "base_sha": BASE, "pre_result_method_sha": METHOD, "r132_accepted_sha": R132_ACCEPTED,
        "scope": {"first": feed.LATE, "last": feed.LAST, "end": feed.END, "dates": len(DAYS), "books": list(feed.BOOKS)},
        "checks": {
            "status": "OK" if len(stops) == 1 else "STOP",
            "expected_cuts": len(DAYS) * len(feed.BOOKS),
            "r131_exact_cuts": checked, "r131_example_rights": checked_cases,
            "cut_stops": sum(row["scope"] == "NOMINAL_CUT" for row in stops),
        },
        "totals": {key: sum(book["counts"][key] for book in books.values()) for key in (*COUNTS, *RULES)},
        "by_book": books,
        "examples": [cases[key] for key in CASES],
        "slippage_r132": old_slippage,
        "first_barrier": earliest,
        "restrictions": {
            "trading": "STOP", "execution": "UNKNOWN", "actual_cash_receipt": "UNKNOWN",
            "current_input": "FROZEN_PREVIOUS_TARGETS", "independent_market_test": "UNKNOWN",
        },
    }
    return summary, dates, stops


def main(repo, output, data):
    reviews = repo / "research/hq_reviews"
    ref = reviews / "r131/acceptance/output"
    controls = index_rows(read_csv(ref / "positions.csv"), ("day", "book"))
    calendar = index_rows(read_csv(ref / "calendar.csv"), ("day", "book"))
    slip = accepted_slippage(read_csv(reviews / "r132/results/sol_4/output/metrics.csv"))
    output.mkdir(parents=True, exist_ok=False)
    summary, dates, stops = analyze(data, controls, calendar, slip)
    write_csv(output / "positions.csv", POSITIONS, dates)
    write_csv(output / "dates.csv", DATES, dates)
    write_csv(output / "examples.csv", CASE_FIELDS, summary["examples"])
    write_csv(output / "stops.csv", STOPS, stops)
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")
    print(json.dumps(summary["checks"], allow_nan=False))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py REPO NEW_OUTPUT R133_DATA")
    main(*(Path(value) for value in sys.argv[1:]))
