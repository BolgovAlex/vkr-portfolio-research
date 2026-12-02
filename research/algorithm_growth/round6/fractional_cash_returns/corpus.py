"""Find explicit cash-in-lieu entries in the IRS 2021 Form 990-PF archive."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date
from fractions import Fraction
from hashlib import file_digest, sha256
import json
from pathlib import Path, PurePosixPath
import re
from xml.etree import ElementTree
from zipfile import ZipFile

from .audit import HERE, IRS_NAMESPACE, REPO, TRANSACTION, checked_bytes, interval


EVENTS = {
    'VNT': (date(2020, 10, 9), ('VONTIER', 'VNT')),
    'VTRS': (date(2020, 11, 16), ('VIATRIS', 'VTRS')),
    'ROL': (date(2020, 12, 10), ('ROLLINS', 'ROL')),
    'OGN': (date(2021, 6, 2), ('ORGANON', 'OGN')),
    'DTM': (date(2021, 7, 1), ('DT MIDSTREAM', 'DTM')),
    'RJF': (date(2021, 9, 21), ('RAYMOND JAMES', 'RJF')),
    'SLVM': (date(2021, 10, 1), ('SYLVAMO', 'SLVM')),
    'KD': (date(2021, 11, 3), ('KYNDRYL',)),
    'ONL': (date(2021, 11, 12), ('ORION OFFICE',)),
}
CASH_LABEL = r"(?:CASH(?:[ -]+IN)?[ -]+(?:LIE[UY]|LEIU)|C[ ./-]*I[ ./-]*L)"
CASH_IN_LIEU = re.compile(rf"\b{CASH_LABEL}\b")
ROW_MARKER = re.compile(rf"\b(?:{CASH_LABEL}|FRACTIONAL[ -]+SHARES?)\b")
MATCH = {
    symbol: re.compile(r'\b(?:' + '|'.join(re.escape(alias) for alias in aliases) + r')\b')
    for symbol, (_, aliases) in EVENTS.items()
}
ARCHIVE_SHA256 = "58b8a701ff7dedb1bff96c6010d388990fd908c34396583a7ddedfe8ff7e6bb5"
INDEX_SHA256 = "c810e27f276da4985c4ad90b28082f336b7709069aab5d4c8c2bad9c718dbec9"
RESULT = Path(__file__).with_name("corpus_result.json")


def selected_rows(data, object_id):
    root = ElementTree.fromstring(data)
    for row in root.findall(TRANSACTION, IRS_NAMESPACE):
        def read(name):
            return row.findtext(f'irs:{name}', namespaces=IRS_NAMESPACE)

        description = read('PropertyDesc')
        if not description or not ROW_MARKER.search(description.upper()):
            continue
        sold = read('SoldDt')
        for symbol, regex in MATCH.items():
            if not regex.search(description.upper()):
                continue
            anchor, _ = EVENTS[symbol]
            yield {
                'object_id': object_id,
                'symbol': symbol,
                'description': description,
                'date_acquired': read('AcquiredDt'),
                'date_sold': sold,
                'gross_sales_price_usd': read('GrossSalesPriceAmt'),
                'basis_usd': read('CostOrOtherBasisAmt'),
                'days_after_distribution_to_reported_sale': (
                    (date.fromisoformat(sold) - anchor).days if sold else None
                ),
            }


def bounded_rate_set(amounts, fractions, half_cent):
    rate_set = None
    half_dollar = Fraction(1, 2)
    for amount in amounts:
        report_bounds = (amount - half_dollar - half_cent, amount + half_dollar - half_cent)
        possible = [(report_bounds[0] / q, report_bounds[1] / q) for q in fractions]
        if rate_set is None:
            rate_set = sorted(possible)
            continue
        overlap = {
            (max(lower, first), min(upper, last))
            for lower, upper in rate_set for first, last in possible
            if max(lower, first) < min(upper, last)
        }
        rate_set = sorted(overlap)
    return rate_set


def compare_vontier(near, by_id):
    rows = [row for row in near if row["symbol"] == "VNT" and row["date_sold"] == "2020-10-16"]
    amounts = [Fraction(row["gross_sales_price_usd"]) for row in rows]
    if len(amounts) != 5 or len({by_id[row["object_id"]] for row in rows}) != 5:
        raise ValueError("Unexpected Vontier cohort")
    farmers_source = json.loads((HERE / "sources.json").read_bytes())["farmers_audit"]
    farmers = json.loads(checked_bytes(REPO / farmers_source["path"], farmers_source["sha256"]))
    farmers_vnt, = (row for row in farmers["rows"] if row["symbol"] == "VNT")
    farmers_quantity = Fraction(farmers_vnt["quantity_shares"])
    farmers_reported = Fraction(farmers_vnt["consideration_usd_whole_dollars"])
    farmers_amount_bounds = {
        "nearest_dollar": (farmers_reported - Fraction(1, 2), farmers_reported + Fraction(1, 2)),
        "truncate": (farmers_reported, farmers_reported + 1),
    }
    fractions = [Fraction(n, 5) for n in range(1, 5)]
    scenarios = {}
    for mode, cents in {"direct": Fraction(0), "round_payment_to_cent_first": Fraction(1, 200)}.items():
        bounds = bounded_rate_set(amounts, fractions, cents)
        farmers_rate_bounds = {
            reporting_mode: tuple((amount - cents) / farmers_quantity for amount in limits)
            for reporting_mode, limits in farmers_amount_bounds.items()
        }
        scenarios[mode] = {
            "common_rate_usd_per_share": [interval(*limits) for limits in bounds],
            "farmers_rate_usd_per_share": {
                reporting_mode: interval(*limits)
                for reporting_mode, limits in farmers_rate_bounds.items()
            },
            "compatible_with_farmers": {
                reporting_mode: any(max(lower, first) < min(upper, last)
                                    for lower, upper in bounds)
                for reporting_mode, (first, last) in farmers_rate_bounds.items()
            },
            "compatible_fractions_by_filing": {
                row["object_id"]: [
                    str(q) for q in fractions
                    if any(max(lo, (amount - Fraction(1, 2) - cents) / q)
                           < min(hi, (amount + Fraction(1, 2) - cents) / q)
                           for lo, hi in bounds)
                ]
                for row, amount in zip(rows, amounts, strict=True)
            },
        }
    return {
        "reported_date_sold": "2020-10-16",
        "different_reporting_eins": 5,
        "asc_gross_sales_amounts_usd": sorted(int(amount) for amount in amounts),
        "assumption": "One positive residual per holder from whole FTV shares, a common rate, no holder-specific adjustments",
        "irs_rounding": "Nearest dollar",
        "farmers": farmers_vnt,
        "scenarios": scenarios,
    }


def compare_viatris(near):
    sources = json.loads((HERE / "sources.json").read_bytes())
    price = Fraction(sources["viatris_occ"]["cash_in_lieu_unit_price_usd"])
    half_dollar = Fraction(1, 2)
    maximum_rounded_usd = int(price + half_dollar)
    exceeding = [
        row for row in near if row["symbol"] == "VTRS"
        and row["gross_sales_price_usd"] is not None
        and Fraction(row["gross_sales_price_usd"]) > maximum_rounded_usd
    ]
    quantity_rows = []
    for row in exceeding:
        match = re.match(r"^(\d+(?:\.\d+)?) SHARES?\b", row["description"], flags=re.I)
        if match is None:
            continue
        quantity = Fraction(match.group(1))
        reported = Fraction(row["gross_sales_price_usd"])
        quantity_rows.append({
            "object_id": row["object_id"],
            "quantity_as_described": match.group(1),
            "reported_usd": int(reported),
            "nearest_dollar_usd_at_occ_rate": int(quantity * price + half_dollar),
            "rate_bounds_if_reported_amount_rounded_usd_per_share": interval(
                (reported - half_dollar) / quantity,
                (reported + half_dollar) / quantity,
            ),
        })
    return {
        "occ_option_reference_usd_per_share": sources["viatris_occ"]["cash_in_lieu_unit_price_usd"],
        "maximum_rounded_to_whole_usd_if_only_one_fractional_share": maximum_rounded_usd,
        "exceeding_filing_ids": [row["object_id"] for row in exceeding],
        "exceeding_with_explicit_quantity": quantity_rows,
    }


def scan_archive(path, by_id, seen, row_selector, *, read_member=None, repeat_checks=None):
    rows = []
    counts = Counter()
    files = {}
    with ZipFile(path) as archive:
        counts["archive_entries"] = len(archive.infolist())
        for member in archive.infolist():
            name = PurePosixPath(member.filename).name
            if not name.endswith("_public.xml"):
                continue
            object_id = name.removesuffix("_public.xml")
            if object_id not in by_id:
                continue
            repeated = object_id in seen
            if repeated and repeat_checks is None:
                raise ValueError(f"Duplicate Form 990-PF archive member: {object_id}")
            data = archive.read(member) if read_member is None else read_member(member)
            filing = list(row_selector(data, object_id))
            digest = sha256(data).hexdigest() if repeat_checks is not None or filing else None
            if repeat_checks is not None:
                selection = sorted(json.dumps(row, sort_keys=True) for row in filing)
            if repeated:
                first_digest, first_selection = repeat_checks[object_id]
                if selection != first_selection:
                    raise ValueError(f"Different selected rows for repeated Form 990-PF: {object_id}")
                counts["repeated_990pf_archive_entries_checked"] += 1
                counts["repeated_with_different_xml_same_selection"] += digest != first_digest
            else:
                seen.add(object_id)
                counts["scanned_990pf_archive_entries"] += 1
                if repeat_checks is not None:
                    repeat_checks[object_id] = (digest, selection)
                rows.extend(filing)
            if filing:
                files[object_id] = {
                    "archive_member": member.filename,
                    "crc32": f"{member.CRC:08x}",
                    "sha256": digest,
                }
    return rows, files, counts


def scan_rows(path, index, *, archive_sha256, index_sha256, expected_missing_index_ids=0):
    for source, pinned in ((path, archive_sha256), (index, index_sha256)):
        with source.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != pinned:
                raise ValueError(f"Different source SHA-256 for {source.name}")
    with index.open(encoding="utf-8-sig", newline="") as source:
        by_id = {
            row["OBJECT_ID"]: row["EIN"]
            for row in csv.DictReader(source)
            if row["RETURN_TYPE"] in ("990PF", "990-PF")
        }
    seen = set()
    rows, files, archive_counts = scan_archive(path, by_id, seen, selected_rows)
    counts = {"index_990pf_ids": len(by_id), **archive_counts}
    missing = by_id.keys() - seen
    if len(missing) != expected_missing_index_ids:
        raise ValueError(f"Unexpected indexed Form 990-PF coverage: {len(missing)} missing")

    return rows, by_id, files, counts


def rows_near_distribution(rows):
    return [
        row for row in rows
        if row["days_after_distribution_to_reported_sale"] is not None
        and 0 <= row["days_after_distribution_to_reported_sale"] <= 45
    ]


def summarize_events(near, by_id):
    return {
        symbol: {
            "matched_rows": sum(row["symbol"] == symbol for row in near),
            "different_reporting_eins": len({by_id[row["object_id"]] for row in near if row["symbol"] == symbol}),
            "counts_by_reported_date_sold": dict(sorted(Counter(
                row["date_sold"] for row in near if row["symbol"] == symbol
            ).items())),
        } for symbol in EVENTS
    }


def scan(path, index):
    rows, by_id, files, counts = scan_rows(
        path, index, archive_sha256=ARCHIVE_SHA256, index_sha256=INDEX_SHA256
    )
    near = rows_near_distribution(rows)
    return {
        "archive": {
            "url": "https://apps.irs.gov/pub/epostcard/990/xml/2021/2021_TEOS_XML_01A.zip",
            "bytes": path.stat().st_size,
            "sha256": ARCHIVE_SHA256,
        },
        "index": {
            "url": "https://apps.irs.gov/pub/epostcard/990/xml/2021/index_2021.csv",
            "bytes": index.stat().st_size,
            "sha256": INDEX_SHA256,
        },
        "counts": counts,
        "events": {
            symbol: {"distribution_date": anchor.isoformat(), "aliases": list(aliases)}
            for symbol, (anchor, aliases) in EVENTS.items()
        },
        "counts_in_first_45_calendar_days_after_distribution_inclusive": summarize_events(near, by_id),
        "vontier_same_date_common_rate_test": compare_vontier(near, by_id),
        "viatris_option_reference_test": compare_viatris(near),
        "primary_xml_members": files,
        "rows": sorted(rows, key=lambda x: (x["symbol"], x["date_sold"] or "", x["object_id"])),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--index", required=True, type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    body = json.dumps(scan(args.archive, args.index), indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if RESULT.read_bytes() != body.encode():
            raise SystemExit("Stored 990-PF corpus audit differs")
        print("Exact 990-PF corpus replay passed")
    else:
        print(body, end="")


if __name__ == "__main__":
    main()
