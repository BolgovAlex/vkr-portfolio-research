"""Повторить адресную сверку CTA, SEC и NYSE по AES без сети."""

from argparse import ArgumentParser
from collections import Counter
import csv
from decimal import Decimal
import gzip
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
SOURCES = {
    "2026-12-01": ("20261201.csv.gz", "552b7a1b751c4c85ecac4a540356a11c47893ca55da242c9aaa99f490816aef4"),
    "2026-12-02": ("20261202.csv", "7be87b898dff9829b0ded37607fd627f6a96c87d9e4e415938dc5963ac3040a3"),
}
ZIP_SHA = "9719c5a43d45cf743feae9c2d224a6a4dc0f96114dce69a8de4f1a40686e0e07"
SEC_SHA = {
    "sec_20261202_8k.htm": "59620e03f094a3fbb6c5505663a8f879a0f0aa5d61aec3a9713e3b343ab64680",
    "nyse_20261202_25_nse.xml": "2496fb1cd3a6bcee32e8292cac9a1a18270830c8e8f5a89557cc418085ee48dc",
    "submissions.json": "16c1c571910c517a7ce8707b0f4f663fd564d4195d45e47ecaadb9f190c77268",
}
SEC_ACCESSIONS = {"0000876661-26-000979", "0001140361-26-046489"}
CONSOL = "FractionalConsolidatedEODSummary"
PART = "FractionalParticipantEODSummary"
QUOTE_FIELDS = ("prevClosePriceDate", "lastClosePrice", "highPrice", "lowPrice", "openPrice", "totalVolume")


def check_sha(body, expected, name):
    if sha256(body).hexdigest() != expected:
        raise ValueError(f"Изменились байты источника {name}")


def fresh_price(row):
    if row and row["prevClosePriceDate"] == "_" and Decimal(row["lastClosePrice"]) > 0 and Decimal(row["totalVolume"]) > 0:
        return row["lastClosePrice"]
    return None


def extract_cta(archive, suffix, expected_sha):
    name = f"source/CTA.Summary.EODSUM.{suffix}"
    body = archive.read(name)
    if suffix.endswith(".gz"):
        body = gzip.decompress(body)
    check_sha(body, expected_sha, name)
    stream = StringIO(body.decode("ascii"))
    banner = stream.readline().strip()
    reader = csv.DictReader(stream)
    prefix_markets = {}
    counts = Counter()
    revisions = {}
    for number, row in enumerate(reader, 3):
        symbol = row["Symbol"]
        if not symbol or not symbol.startswith("AES"):
            continue
        category = row["Msg Cat/Type"]
        market = row["partiId"]
        if category == CONSOL:
            prefix_markets[symbol] = row["primaryListingMarketPartiId"]
        if symbol != "AES":
            continue
        if row["instrumentType"] != "Equity" or category not in (CONSOL, PART):
            raise ValueError(f"Неожиданный класс сообщения AES в строке {number}")
        kind = f"{category}/{market}"
        counts[kind] += 1
        if category == CONSOL or market in {"NYSE", "ARCA"}:
            fields = {key: row[key] for key in ("TransTime", "SeqNum", *QUOTE_FIELDS)}
            revisions.setdefault(kind, []).append({"line": number, **fields})

    latest = {kind: rows[-1] for kind, rows in revisions.items()}
    primary = prefix_markets["AES"]
    return {
        "source_sha256": expected_sha,
        "source_banner": banner,
        "has_separate_tape_or_suffix_field": any(
            key.lower() in {"network", "tape", "suffix"} for key in reader.fieldnames
        ),
        "prefix_symbols_and_primary_markets": dict(sorted(prefix_markets.items())),
        "exact_symbol": "AES",
        "instrument_type": "Equity",
        "exact_symbol_counts": dict(sorted(counts.items())),
        "reported_revisions": revisions,
        "primary_close_usd": fresh_price(latest.get(f"{PART}/{primary}")),
        "consolidated_close_usd": fresh_price(latest.get(f"{CONSOL}/{primary}")),
    }


def extract_sec():
    sources = {}
    for name, digest in SEC_SHA.items():
        path = HERE / "raw" / name
        sources[name] = path.read_bytes()
        check_sha(sources[name], digest, name)

    recent = json.loads(sources["submissions.json"])["filings"]["recent"]
    fields = ("form", "accessionNumber", "filingDate", "acceptanceDateTime")
    filings = [
        {key: recent[key][i] for key in fields}
        for i, accession in enumerate(recent["accessionNumber"])
        if accession in SEC_ACCESSIONS
    ]
    form = ElementTree.fromstring(sources["nyse_20261202_25_nse.xml"])
    return {
        "sha256": SEC_SHA,
        "filing_acceptance": filings,
        "form_25_exchange": form.findtext("exchange/entityName"),
        "form_25_issuer_cik": form.findtext("issuer/cik"),
        "form_25_security_class": form.findtext("descriptionClassSecurity"),
        "form_25_signed": form.findtext("signatureData/signatureDate"),
    }


def audit(zip_path):
    check_sha(zip_path.read_bytes(), ZIP_SHA, zip_path.name)
    with ZipFile(zip_path) as archive:
        cta = {
            day: extract_cta(archive, suffix, digest)
            for day, (suffix, digest) in SOURCES.items()
        }

    previous_close = Decimal(cta["2026-12-01"]["primary_close_usd"])
    merger = Decimal("15.00")
    stub_dividend = Decimal("0.06369")
    total = merger + stub_dividend
    return {
        "source_zip_sha256": ZIP_SHA,
        "cta": cta,
        "sec": extract_sec(),
        "corporate_action": {
            "analytical_scope": "nominal USD entitlement per eligible share, retrospective",
            "merger_effective_date": "2026-12-02",
            "nyse_trading_suspended_before_open": True,
            "merger_consideration_usd": str(merger),
            "stub_dividend_usd": str(stub_dividend),
            "stub_dividend_record_date": "2026-12-01",
            "stub_dividend_payable_date": "2026-12-07",
            "nominal_usd_if_eligible_for_both": str(total),
            "nominal_change_usd_merger_only_from_2026_12_01_close": str(merger - previous_close),
            "nominal_change_usd_if_eligible_for_both_from_2026_12_01_close": str(total - previous_close),
            "nominal_change_percent_merger_only": f"{100 * (merger - previous_close) / previous_close:.9f}",
            "nominal_change_percent_if_eligible_for_both": f"{100 * (total - previous_close) / previous_close:.9f}",
            "account_position_eligibility_verified": False,
            "account_cash_posting_verified": False,
        },
    }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--sources-zip", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rendered = json.dumps(audit(args.sources_zip), indent=2, ensure_ascii=False) + "\n"
    if args.check and rendered != (HERE / "result.json").read_text(encoding="utf-8"):
        raise SystemExit("Офлайн-повтор расходится с result.json")
    print("Офлайн-повтор совпал" if args.check else rendered, end="\n" if args.check else "")
