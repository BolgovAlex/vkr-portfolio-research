"""Входы для исправления конкретных выплат и конверсий, только из открытых проекций"""

import csv
import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HQ.parents[1]
URGENCIES = {"AGC-200108", "HET-200801", "CBE-201211"}


def need(cond, message):
    if not cond:
        raise ValueError(message)


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, strict=True))


def select(row, fields):
    return {s: row[s] for s in fields.split()}


def emit(dest, name, items, n):
    need(len(items) == n, name)
    with (dest / (name + ".csv")).open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=items[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(items)


def unique(items, fields):
    indexed = {}
    for r in items:
        k = tuple(select(r, fields).values())
        need(k not in indexed, "duplicate")
        indexed[k] = r
    return indexed


def claims(dest):
    p = HQ / "r117"
    events = read(p / "shared/r68_dividends.csv")
    accruals = unique(
        read(p / "results/sol_3/output/accruals.csv"), "model issue origin"
    )
    lots = unique(read(p / "shared/r68_lots.csv"), "model issue date")
    saved = unique(read(p / "shared/r68_accounts.csv"), "model date")
    earned = unique([r for r in events if r["kind"] == "earned"], "model issue origin")
    paid = unique([r for r in events if r["kind"] == "paid"], "model issue origin")
    need(
        accruals.keys() == earned.keys()
        and paid.keys() <= earned.keys()
        and len(events) == 799,
        "events",
    )
    rows = []
    for k, item in sorted(earned.items()):
        a = accruals[k]
        amount = item["prior"]
        need(
            item["date"] == item["origin"]
            and a["prior_shares"] == amount
            and (item["model"], item["origin"]) in saved,
            "origin",
        )
        if k in lots:
            need(lots[k]["prior"] == amount, "prior")
        else:
            need(amount == "0", "missing lot")
        rows.append(
            select(item, "model issue origin prior")
            | select(a, "source_rate_usd_per_share source_due")
        )
    emit(dest, "accruals", rows, 420)
    emit(
        dest,
        "settlements",
        [
            select(v, "model issue origin date amount_micro")
            for k, v in sorted(paid.items())
        ],
        379,
    )
    emit(
        dest,
        "reference",
        [
            select(v, "model date rights_micro earned_micro paid_micro")
            for k, v in sorted(saved.items())
        ],
        759,
    )
    fe = [
        select(
            r,
            "model origin symbol quantity_at_origin amount_usd planned_date first_decision_date decision_status",
        )
        for r in read(HQ / "r43/results/sol_3/output/evidence.csv")
        if r["symbol"] == "FE"
    ]
    emit(dest, "strict_fe", fe, 3)
    focus = read(p / "results/sol_3/output/focus_cash.csv")
    terms = [
        select(r, "symbol issue origin source_rate_usd_per_share source_due")
        for r in focus
        if r["symbol"] in {"FE", "T"} and r["model"] == "H"
    ]
    emit(dest, "needs", terms, 2)
    emit(
        dest,
        "candidate",
        [r for r in read(HQ / "r118/shared/terms.csv") if r["symbol"] == "T"],
        1,
    )


def conversions(dest):
    p = HQ / "r115"
    terms = [
        r
        for r in read(p / "shared/terms.csv")
        if r["series"] == "GAP" and r["kind"] == "CONVERSION"
    ]
    group = unique(terms, "event_id")
    emit(
        dest,
        "conversions",
        [
            select(
                r, "event_id issue effective gap cash successor ratio special record"
            )
            for r in terms
        ],
        10,
    )
    dates = unique(read(p / "shared/dates.csv"), "event_id")
    bounds = unique(read(p / "results/sol_4/output/intervals.csv"), "event_id")
    checks = []
    for k, r in group.items():
        d = dates[k]
        b = bounds[k]
        need(
            d["gap_start"] == r["gap"] == b["gap_start"]
            and r["effective"] == b["effective"],
            "dates",
        )
        checks.append(
            select(
                b,
                "event_id issue gap_start effective economic_from inactive_from gap_start_state exchange_suspension_date_in_cutoffs",
            )
            | select(d, "confirmed_last_trade")
        )
    emit(dest, "bounds", checks, 10)
    timelines = read(p / "shared/cutoffs.csv")
    emit(
        dest,
        "cutoffs",
        [r for r in timelines if r["event_id"].split("|")[1] in URGENCIES],
        2,
    )
    emit(dest, "funds", read(p / "shared/funds.csv"), 5)
    sources = set()
    for file in ("terminal_gap_events", "early_merger_cutoffs"):
        for r in read(HQ.parent / "data_coverage_1990" / (file + ".csv")):
            if r["archive_ticker"] in URGENCIES:
                for k, v in r.items():
                    if k.endswith("url") and v:
                        sources.add((r["archive_ticker"], v))
    emit(dest, "links", [{"issue": i, "url": url} for i, url in sorted(sources)], 5)


def run(dest):
    for line in (HERE / "sources.sha256").read_text().splitlines():
        digest, path = line.split("  ", 1)
        need(hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest, "source")
    dest.mkdir(parents=True, exist_ok=False)
    claims(dest)
    conversions(dest)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
