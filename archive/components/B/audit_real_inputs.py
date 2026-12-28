"""Read-only audit of the supplied AAPL/PFE excerpt; never reconstruct prices.

The primary-source constants below were checked in the accompanying research
specification on 2026-11-13. This offline program checks the local attachment,
not the current contents of those websites, and never runs a historical ledger.
"""
from __future__ import annotations

import argparse
import csv
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
DEFAULT_ARCHIVE = ROOT / "input_data" / "chat_B_event_inputs.zip"
PRICE_FILE = "prices_AAPL_PFE_2020_cases.csv"
EVENT_FILE = "provider_events_AAPL_PFE_2020.jsonl"

SOURCES = {
    "apple_dividends": "https://investor.apple.com/dividend-history/",
    "apple_legal_split": "https://www.sec.gov/Archives/edgar/data/320193/000119312520213158/d49399d8k.htm",
    "apple_occ_split": "https://infomemo.theocc.com/infomemos?number=47369",
    "aapl_august_ex": "https://www.nasdaq.com/articles/apple-inc.-aapl-ex-dividend-date-scheduled-for-august-07-2020-2020-08-06",
    "aapl_november_ex": "https://www.nasdaq.com/articles/apple-inc.-aapl-ex-dividend-date-scheduled-for-november-06-2020-2020-11-05",
    "pfe_8k": "https://www.sec.gov/Archives/edgar/data/78003/000119312520298356/d72492d8k.htm",
    "pfe_completion_release": "https://www.pfizer.com/news/press-release/press-release-detail/pfizer-completes-transaction-combine-its-upjohn-business",
    "pfe_dividends": "https://investors.pfizer.com/Investors/stock-dividend/dividend-split-history/default.aspx",
    "pfe_trading_rights": "https://www.pfizer.com/news/press-release/press-release-detail/pfizer-announces-details-when-issued-and-ex-distribution",
    "pfe_form_8937": "https://s206.q4cdn.com/795948973/files/doc_downloads/viatris/Distribution-Tax-Basis-Information.pdf",
    "vtrs_trading": "https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2020-208",
    "pfe_final_ratio": "https://infomemo.theocc.com/infomemos?number=47861",
    "option_only_cash_in_lieu": "https://infomemo.theocc.com/infomemos?number=47935",
}


def audit_archive(path: Path) -> dict:
    """Return observations and bounded conclusions without changing any input."""
    path = Path(path)
    archive_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        checks = {}
        for entry in manifest["files"]:
            data = archive.read(entry["file"])
            checks[entry["file"]] = {
                "sha256_matches": hashlib.sha256(data).hexdigest() == entry["sha256"],
                "size_matches": len(data) == entry["bytes"],
            }
        if not all(c["sha256_matches"] and c["size_matches"] for c in checks.values()):
            raise ValueError("Attachment file differs from its manifest; semantic audit stopped")
        reader = csv.DictReader(io.StringIO(archive.read(PRICE_FILE).decode("utf-8-sig")))
        columns = list(reader.fieldnames or [])
        required = {"date", "ticker", "open", "high", "low", "close", "volume", "adjclose"}
        if not required.issubset(columns):
            raise ValueError(f"Missing CSV fields: {sorted(required - set(columns))}")
        rows = list(reader)
        events = [json.loads(line) for line in archive.read(EVENT_FILE).decode("utf-8-sig").splitlines() if line.strip()]
    keyed = {}
    for row in rows:
        key = row["ticker"], row["date"]
        if key in keyed:
            raise ValueError(f"Duplicate source price row: {key}")
        keyed[key] = row

    def scalar_check(symbol: str, day: str, nominal: str, factor: str, source: str, kind: str) -> dict:
        row = keyed.get((symbol, day))
        if row is None:
            return {"ticker": symbol, "date": day, "status": "missing_source_row"}
        observed = Decimal(row["close"])
        candidate = observed * Decimal(factor)
        anchor = Decimal(nominal)
        return {
            "ticker": symbol, "date": day, "provider_close": str(observed),
            "independent_anchor": str(anchor), "anchor_kind": kind,
            "comparison_factor_only": factor, "candidate_at_this_point": str(candidate),
            "absolute_difference": str(abs(candidate - anchor)),
            "matches_within_0_00001": abs(candidate - anchor) <= Decimal("0.00001"),
            "status": "pointwise_numerical_consistency_only",
            "source_url": SOURCES[source], "authorizes_global_reconstruction": False,
        }

    known_cash_events = [
        {"ticker": "AAPL", "ex_date": "2020-08-07", "record_date": "2020-08-10", "issuer_payable_date": "2020-08-13", "nominal_gross_amount": "0.82", "basis": "one_pre_split_nominal_share", "sources": ["apple_dividends", "aapl_august_ex"]},
        {"ticker": "AAPL", "ex_date": "2020-11-06", "record_date": "2020-11-09", "issuer_payable_date": "2020-11-12", "nominal_gross_amount": "0.205", "basis": "one_post_split_nominal_share", "sources": ["apple_dividends", "aapl_november_ex"]},
        {"ticker": "PFE", "ex_date": "2020-07-30", "record_date": "2020-07-31", "issuer_payable_date": "2020-09-01", "nominal_gross_amount": "0.38", "basis": "one_nominal_PFE_share", "sources": ["pfe_dividends"]},
        {"ticker": "PFE", "ex_date": "2020-11-05", "record_date": "2020-11-06", "issuer_payable_date": "2020-12-01", "nominal_gross_amount": "0.38", "basis": "one_nominal_PFE_share", "sources": ["pfe_dividends"]},
    ]
    for fact in known_cash_events:
        matches = [e for e in events if e["ticker"] == fact["ticker"] and e["event_type"] == "dividends" and e["date"] == fact["ex_date"]]
        fact["provider_amount"] = str(matches[0]["provider_fields"]["amount"]) if len(matches) == 1 else None
        fact["broker_cash_received_at"] = None
        fact["source_urls"] = [SOURCES[k] for k in fact.pop("sources")]

    return {
        "scope": "Only the attached AAPL/PFE 2020 excerpt; no full-pilot admission and no historical portfolio run",
        "audit_kind": "offline_read_only_attachment_audit",
        "primary_sources_last_checked": "2026-11-13 (independent source audit; not fetched by this offline script)",
        "archive_sha256": archive_hash,
        "manifest_checks": checks,
        "full_original_prices_hash_verifiable": False,
        "full_original_prices_hash_reason": "The full parent price file named by source_prices_sha256 is not in this attachment",
        "observed": {
            "columns": columns, "price_rows": len(rows), "event_rows": len(events),
            "symbols": sorted({r["ticker"] for r in rows}),
            "rows_per_symbol": {s: sum(r["ticker"] == s for r in rows) for s in sorted({r["ticker"] for r in rows})},
            "date_min": min(r["date"] for r in rows), "date_max": max(r["date"] for r in rows),
            "zero_volume_rows": sum(Decimal(r["volume"]) == 0 for r in rows),
            "provider_events_unchanged": events,
        },
        "pointwise_price_checks": [
            scalar_check("AAPL", "2020-08-05", "440.25", "4", "aapl_august_ex", "previous_trading_day_last_sale"),
            scalar_check("AAPL", "2020-11-04", "114.95", "1", "aapl_november_ex", "previous_trading_day_last_sale"),
            scalar_check("PFE", "2020-11-16", "37.33", "1.054", "pfe_form_8937", "issuer_document_unadjusted_close"),
        ],
        "cash_events_with_verified_nominal_amounts": known_cash_events,
        "aapl_split": {
            "event_type": "real_stock_split", "ratio": "4",
            "record_date": "2020-08-24", "legal_effective_at": "2020-08-28T17:00:00-07:00",
            "issuer_split_payable_date": "2020-08-28",
            "new_unit_trading_date": "2020-08-31", "source_urls": [SOURCES["apple_dividends"], SOURCES["apple_legal_split"], SOURCES["apple_occ_split"]],
        },
        "pfe_distribution": {
            "event_type": "distribution_of_external_security",
            "parent_nominal_quantity_multiplier": "1", "child_ticker": "VTRS",
            "approximate_ratio_from_sec": "0.124079", "final_ratio_from_occ": "0.1240788849",
            "sec_document_date": "2020-11-19",
            "approximate_ratio_earlier_release_date": "2020-11-16",
            "approximate_ratio_earlier_source": SOURCES["pfe_completion_release"],
            "approximate_ratio_cannot_be_treated_as_exact": True,
            "final_ratio_document_date": "2020-11-19", "first_public_availability_of_final_ratio": None,
            "record_date": "2020-11-13", "legal_distribution_at": "2020-11-16T00:01:00-05:00",
            "ex_separation_date": "2020-11-17", "regular_way_child_trading_date": "2020-11-17",
            "cum_right_until": "2020-11-16 close for regular-way PFE",
            "cash_in_lieu_amount_for_model_account": None,
            "cash_in_lieu_received_at": None, "child_received_at": None, "child_available_to_sell_at": None,
            "source_urls": [SOURCES[k] for k in ("pfe_8k", "pfe_completion_release", "pfe_trading_rights", "pfe_form_8937", "pfe_final_ratio", "vtrs_trading")],
            "provider_1054_1000_is_ordinary_parent_split": False,
            "option_cash_in_lieu_not_imported": {"option_contract_cash": "6.47", "source_url": SOURCES["option_only_cash_in_lieu"], "common_share_account_cash_assigned": False},
        },
        "blocked_operations": [
            {"operation": "reconstruct_all_nominal_OHLC", "missing": "field-by-field price basis, complete adjustment chain and query/version provenance or independent nominal prices"},
            {"operation": "value_or_sell_received_VTRS_from_attachment", "missing": "VTRS/VTRSV quotations and an explicit delivery/sale-availability policy"},
            {"operation": "settle_fractional_cash_for_common_share_account", "missing": "applicable net proceeds, aggregation/rounding rules and receipt date"},
            {"operation": "use_price_volume_to_calibrate_execution", "missing": "nominal price and volume unit definitions"},
            {"operation": "exact_point_in_time_distribution_on_2020_11_17", "missing": "proof that the exact ratio was available by the processing time; 16 November release gives only an approximation"},
        ],
        "real_quantity_pilot_admission": "BLOCKED",
        "reconstructed_nominal_ohlc": None,
        "historical_ledger_executed": False,
        "full_pilot_ready_for_backtest": False,
        "source_urls": SOURCES,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = audit_archive(args.archive)
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        print(f"Wrote {args.output}")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
