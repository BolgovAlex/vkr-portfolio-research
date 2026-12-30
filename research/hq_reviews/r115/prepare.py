"""Подготовить открытые условия без полей частной проекции"""

import csv
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parents[1]
SOURCES = RESEARCH / "data_coverage_1990"
ELECTIONS = RESEARCH / "stages/s02/followup/terminal_terms.csv"
EVENTS = SOURCES / "terminal_gap_events.csv"
CBE = SOURCES / "cbe_fund_marks.csv"


def check(ok):
    if not ok:
        raise ValueError("STOP")


def load(path, *dates):
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream, strict=True))
    for row in rows:
        check(None not in row and None not in row.values())
        for col in dates:
            if row[col]:
                check(1997 <= date.fromisoformat(row[col]).year <= 2021)
    return rows


def event(series, issue, when, kind, branch, line):
    check(when and issue and kind and branch)
    return {
        "event_id": f"{series}|{issue}|{when}|{kind}",
        "series": series,
        "issue": issue,
        "effective": when,
        "kind": kind,
        "branch": branch,
        "source_line": line,
    }


def terms(gaps, choices):
    records = []
    for line, row in enumerate(gaps, 2):
        tag = row["note"].split(".", 1)[0]
        check(
            tag
            in {
                "merger_confirmed",
                "merger_terms_confirmed",
                "cash_merger_confirmed",
                "venue_transition_unresolved",
            }
        )
        issue = row["archive_ticker"]
        kind = "VENUE" if tag == "venue_transition_unresolved" else "CONVERSION"
        cash = row["cash_usd"]
        special = issue == "CMX-200703"
        if special:
            check(
                cash == "7.50"
                and "специальный дивиденд" in row["note"]
                and "21 марта" in row["note"]
            )
        ratio = row["ratio"]
        if tag == "cash_merger_confirmed":
            check(not ratio and not row["successor"] and cash)
            ratio = "0"
        if kind == "VENUE":
            check(not (cash or ratio or row["successor"]))
        records.append(
            dict(
                **event("GAP", issue, row["effective_date"], kind, "ordinary", line),
                signal="",
                gap=row["gap_start"],
                cash="" if special else cash,
                successor=row["successor"],
                ratio=ratio,
                special=cash if special else "",
                record="2007-03-21" if special else "",
                announced_payment="",
                note=row["note"],
            )
        )
    for line, row in enumerate(choices, 2):
        records.append(
            dict(
                **event(
                    "TERMS",
                    row["security_id"],
                    row["effective_date"],
                    "CONVERSION",
                    row["branch"],
                    line,
                ),
                signal=row["signal_date"],
                gap="",
                cash=row["cash_usd_per_old_share"],
                successor=row["successor"],
                ratio=row["successor_shares_per_old_share"],
                special="",
                record="",
                announced_payment=row["announced_payment_date"],
                note=row["note"],
            )
        )
    check(len({(r["event_id"], r["branch"]) for r in records}) == len(records))
    return records


def write(out, name, rows):
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def prepare(out):
    gaps = load(
        EVENTS,
        "gap_start",
        "confirmed_last_trade",
        "effective_date",
        "first_inactive_regular_session",
    )
    choices = load(ELECTIONS, "signal_date", "effective_date", "announced_payment_date")
    rows = terms(gaps, choices)
    by_issue = {r["issue"]: r["event_id"] for r in rows if r["series"] == "GAP"}
    check(len(gaps) == len(by_issue) == 13 and len(choices) == 13)
    out.mkdir(exist_ok=True, parents=True)
    write(out, "terms", rows)
    tables = [
        (
            "dates",
            gaps,
            "gap_start confirmed_last_trade effective_date first_inactive_regular_session",
        ),
        (
            "cutoffs",
            load(
                SOURCES / "early_merger_cutoffs.csv",
                "gap_start",
                "gap_end",
                "merger_effective_date",
                "exchange_suspension_date",
                "first_inactive_regular_session",
                "economic_inactive_from_session",
                "last_positive_prc_date",
            ),
            "gap_start gap_end status merger_effective_date exchange_suspension_date first_inactive_regular_session economic_inactive_from_session last_positive_prc_date note",
        ),
        (
            "otc",
            load(SOURCES / "otc_transition_marks.csv", "date"),
            "date dated_ticker market mark_type limit",
        ),
        (
            "funds",
            load(CBE, "as_of_date", "prior_as_of_date"),
            "fund as_of_date prior_as_of_date currency unit_price prior_unit_price",
        ),
    ]
    for name, data, columns in tables:
        write(
            out,
            name,
            [
                dict(
                    event_id=by_issue[r["archive_ticker"]],
                    source_line=i,
                    **{k: r[k] for k in columns.split()},
                )
                for i, r in enumerate(data, 2)
            ],
        )


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
