"""Build the local, development-only iShares USD NAV total-return proxies."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, localcontext
from math import prod
from pathlib import Path

from lxml import etree


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "research/studies/drawdown_control/inputs"
CALENDAR = ROOT / "data/long_history/market/sessions.csv"
ANCHOR = date(2009, 12, 31)
END = date(2021, 12, 31)
INCEPTION = date(2002, 7, 22)
FUNDS = {
    "SHY": ("239452", "ishares-1-3-year-treasury-bond-etf-shy"),
    "IEF": ("239456", "ishares-7-10-year-treasury-bond-etf-ief"),
}
NS = "urn:schemas-microsoft-com:office:spreadsheet"
XML = {"ss": NS}
HISTORY = ("As Of", "NAV per Share", "Ex-Dividends", "Shares Outstanding")
DISTRIBUTIONS = (
    "Record Date", "Ex-Date", "Payable Date", "Total Distribution", "Income",
    "ST Cap Gains", "LT Cap Gains", "Return of Capital",
)
PERFORMANCE = ("Month End Date", "Monthly Total (NAV) Return")
FIELDS = ("date", "ticker", "daily_total_return", "nav_total_return_index", "source_row_sha256")
MONTH_TOLERANCE_PP = Decimal("0.02")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def row_values(row: etree._Element, width: int) -> tuple[str, ...]:
    cells = row.findall("ss:Cell", XML)
    if len(cells) != width or any(cell.get(f"{{{NS}}}Index") for cell in cells):
        raise ValueError("Unexpected SpreadsheetML cell layout")
    values = tuple(cell.findtext("ss:Data", namespaces=XML) for cell in cells)
    if any(value is None for value in values):
        raise ValueError("Missing SpreadsheetML cell value")
    return values


def dated_rows(workbook: etree._Element, name: str, header: tuple[str, ...], date_col: int,
               metadata_rows: int = 0) -> dict[date, tuple[str, ...]]:
    sheets = workbook.findall(f"ss:Worksheet[@ss:Name='{name}']", XML)
    if len(sheets) != 1:
        raise ValueError(f"Expected exactly one {name} worksheet")
    rows = (row for row in sheets[0].findall("ss:Table/ss:Row", XML)
            if row.find("ss:Cell/ss:Data", XML) is not None)
    for _ in range(metadata_rows):
        next(rows)
    if row_values(next(rows), len(header)) != header:
        raise ValueError(f"Unexpected {name} worksheet header")

    values = {}
    for row in rows:
        date_cell = row.findall("ss:Cell", XML)[date_col]
        day = datetime.strptime(date_cell.findtext("ss:Data", namespaces=XML), "%b %d, %Y").date()
        if day > END:
            continue
        if day in values:
            raise ValueError(f"{name}: duplicate date {day}")
        values[day] = row_values(row, len(header))
    return values


def session_dates() -> list[date]:
    with CALENDAR.open(newline="", encoding="utf-8") as source:
        sessions = [date.fromisoformat(row["date"]) for row in csv.DictReader(source)
                    if ANCHOR.isoformat() <= row["date"] <= END.isoformat()]
    if not sessions or sessions[0] != ANCHOR or sessions[-1] != END or sessions != sorted(set(sessions)):
        raise ValueError("Expected one chronological session list from the anchor to the cutoff")
    return sessions


def build_fund(ticker: str, workbook_bytes: bytes, sessions: list[date]) -> tuple[list[dict], dict]:
    parser = etree.XMLParser(recover=True, no_network=True, resolve_entities=False)
    workbook = etree.fromstring(workbook_bytes, parser)
    allowed_xml_errors = {"EntityRef: expecting ';'", "xmlParseEntityRef: no name"}
    errors = [entry.message for entry in parser.error_log]
    if set(errors) - allowed_xml_errors:
        raise ValueError(f"{ticker}: unexpected source XML errors: {errors}")

    history = dated_rows(workbook, "Historical", HISTORY, 0)
    payouts = dated_rows(workbook, "Distributions", DISTRIBUTIONS, 1)
    performance = dated_rows(workbook, "Performance", PERFORMANCE, 0, metadata_rows=2)
    if min(history) != INCEPTION:
        raise ValueError(f"{ticker}: issuer history does not begin at fund inception")
    relevant_history = {day for day in history if day >= ANCHOR}
    if relevant_history != set(sessions):
        raise ValueError(f"{ticker}: fund date mismatch with the project session calendar")
    if {day for day in payouts if day >= ANCHOR} - relevant_history:
        raise ValueError(f"{ticker}: distribution date without an NAV session")

    level = Decimal(100)
    previous_nav = previous_shares = None
    rows = []
    monthly_steps = defaultdict(list)
    gross_daily_returns = []
    distribution_days = 0
    largest_nav_move = Decimal(0)
    for day in sessions:
        history_values = history[day]
        _, nav_text, amount_text, shares_text = history_values
        nav = Decimal(nav_text)
        shares = Decimal(shares_text)
        amount = Decimal(0) if amount_text == "--" else Decimal(amount_text)
        distribution_values = payouts.get(day)
        distribution_total = Decimal(0)
        if distribution_values is not None:
            distribution_total = Decimal(distribution_values[3])
            distribution_days += 1
        if amount < 0 or amount != distribution_total or nav <= 0 or shares <= 0:
            raise ValueError(f"{ticker}: invalid NAV, shares or distribution on {day}")

        daily_return = ""
        if previous_nav is not None:
            nav_ratio = nav / previous_nav
            shares_ratio = shares / previous_shares
            largest_nav_move = max(largest_nav_move, abs(nav_ratio - 1))
            split_factors = (Decimal(2), Decimal(3), Decimal(4), Decimal(5), Decimal(10))
            for factor in (*split_factors, *(1 / factor for factor in split_factors)):
                if abs(nav_ratio * factor - 1) <= Decimal("0.05") and abs(shares_ratio / factor - 1) <= Decimal("0.15"):
                    raise ValueError(f"{ticker}: suspected split on {day}")
            if abs(nav_ratio - 1) > Decimal("0.10"):
                raise ValueError(f"{ticker}: unexplained 10%+ one-day NAV move on {day}")
            step = (nav + amount) / previous_nav
            level *= step
            daily_return = format(step - 1, ".18f")
            monthly_steps[day.strftime("%Y-%m")].append(step)
            gross_daily_returns.append(abs(step - 1))
        previous_nav = nav
        previous_shares = shares

        evidence = [ticker, day.isoformat(), history_values, distribution_values]
        evidence_bytes = json.dumps(evidence, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        rows.append(dict(zip(FIELDS, (day.isoformat(), ticker, daily_return, format(level, ".15f"),
                                      sha256(evidence_bytes)))))

    published = {day.strftime("%Y-%m"): Decimal(values[1])
                 for day, values in performance.items() if day > ANCHOR}
    if monthly_steps.keys() != published.keys() or len(published) != 144:
        raise ValueError(f"{ticker}: incomplete monthly total-return validation")
    monthly_errors = {month: abs((prod(steps) - 1) * 100 - published[month])
                      for month, steps in monthly_steps.items()}
    max_error_month = max(monthly_errors, key=monthly_errors.get)
    if monthly_errors[max_error_month] > MONTH_TOLERANCE_PP:
        raise ValueError(f"{ticker}: reconstructed NAV returns diverge from Performance in {max_error_month}")

    portfolio_id, product_slug = FUNDS[ticker]
    receipt = {
        "product_url": f"https://www.ishares.com/us/products/{portfolio_id}/{product_slug}",
        "download_url": "https://www.blackrock.com/varnish-api/blk-one01-product-data/product-data/api/v1/"
                        "get-fund-document?appSubType=ISHARES&appType=PRODUCT_PAGE&component=fundDownload"
                        f"&locale=en_US&portfolioId={portfolio_id}&targetSite=us-ishares&userType=individual",
        "workbook_sha256": sha256(workbook_bytes),
        "workbook_xml_recoverable_entity_errors": len(errors),
        "first_published_nav": min(history).isoformat(),
        "first_published_ex_date": min(payouts).isoformat(),
        "released_rows": len(rows),
        "released_distribution_days_exactly_matched": distribution_days,
        "largest_absolute_daily_nav_move": float(largest_nav_move),
        "largest_absolute_daily_total_return": float(max(gross_daily_returns)),
        "published_months_compared": len(published),
        "largest_monthly_difference_percentage_points": float(monthly_errors[max_error_month]),
        "largest_monthly_difference_month": max_error_month,
        "suspected_splits_on_released_dates": 0,
        "terminal_index": rows[-1]["nav_total_return_index"],
    }
    return rows, receipt


def main() -> None:
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("--shy", type=Path, required=True, help="Official SHY Excel XML workbook")
    arg_parser.add_argument("--ief", type=Path, required=True, help="Official IEF Excel XML workbook")
    arg_parser.add_argument("--output", type=Path, default=OUTPUT)
    args = arg_parser.parse_args()
    sessions = session_dates()
    funds = {}
    rows = []
    with localcontext() as decimal_context:
        decimal_context.prec = 40
        for ticker in FUNDS:
            workbook = getattr(args, ticker.lower()).read_bytes()
            fund_rows, funds[ticker] = build_fund(ticker, workbook, sessions)
            rows.extend(fund_rows)

    output_buffer = io.StringIO(newline="")
    writer = csv.DictWriter(output_buffer, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(sorted(rows, key=lambda row: (row["date"], row["ticker"])))
    output_csv = output_buffer.getvalue().encode("utf-8")
    manifest = {
        "kind": "development USD fund NAV total return proxy, distributions gross of investor taxes",
        "anchor": ANCHOR.isoformat(),
        "end": END.isoformat(),
        "calendar": CALENDAR.relative_to(ROOT).as_posix(),
        "retained_session_date_sha256": sha256("\n".join(day.isoformat() for day in sessions).encode("utf-8")),
        "row_receipt": "SHA-256 of compact UTF-8 JSON [ticker, date, Historical row, Distributions row or null]",
        "monthly_tolerance_percentage_points": float(MONTH_TOLERANCE_PP),
        "output_sha256": sha256(output_csv),
        "script_sha256": sha256(Path(__file__).read_bytes()),
        "funds": funds,
    }
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "defensive_funds.csv").write_bytes(output_csv)
    (args.output / "defensive_funds_manifest.json").write_bytes((json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    print(f"Wrote {len(rows)} fund-date observations through {END}")


if __name__ == "__main__":
    main()
