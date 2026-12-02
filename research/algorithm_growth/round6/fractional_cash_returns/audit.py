"""Reproduce the external cash observations and the conditional Vontier test."""

from argparse import ArgumentParser
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from xml.etree import ElementTree
from zlib import crc32

from pypdf import PdfReader


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
IRS_NAMESPACE = {"irs": "http://www.irs.gov/efile"}
TRANSACTION = (
    "irs:ReturnData/irs:IRS990PF/irs:CapGainsLossTxInvstIncmDetail/"
    "irs:CapGainsLossTxInvstIncmGrp"
)


def checked_bytes(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"SHA-256 differs for {path.name}")
    return data


def irs_vontier_rows(data, ein, tax_year):
    root = ElementTree.fromstring(data)
    header = root.find("irs:ReturnHeader", IRS_NAMESPACE)

    def read(field):
        return header.findtext(field, namespaces=IRS_NAMESPACE)

    if read("irs:Filer/irs:EIN") != ein or read("irs:TaxYr") != tax_year:
        raise ValueError(f"Wrong IRS filing for EIN {ein} and tax year {tax_year}")

    rows = []
    for row in root.findall(TRANSACTION, IRS_NAMESPACE):
        description = row.findtext("irs:PropertyDesc", namespaces=IRS_NAMESPACE)
        if "VONTIER" not in (description or "").upper():
            continue
        basis = row.findtext("irs:CostOrOtherBasisAmt", namespaces=IRS_NAMESPACE)
        rows.append({
            "description": description,
            "acquired_date_as_reported": row.findtext("irs:AcquiredDt", namespaces=IRS_NAMESPACE),
            "sold_date_as_reported": row.findtext("irs:SoldDt", namespaces=IRS_NAMESPACE),
            "gross_sales_price_usd": int(row.findtext("irs:GrossSalesPriceAmt", namespaces=IRS_NAMESPACE)),
            "basis_usd": int(basis) if basis is not None else None,
            "explicit_cash_in_lieu": "CASH IN LIEU" in description.upper(),
        })
    if not rows:
        raise ValueError(f"No Vontier rows in IRS filing for EIN {ein}")
    return {
        "ein": ein,
        "tax_year": int(tax_year),
        "period_start": read("irs:TaxPeriodBeginDt"),
        "period_end": read("irs:TaxPeriodEndDt"),
        "rows": rows,
    }


def interval(lower, upper):
    return {"lower_inclusive": str(lower), "upper_exclusive": str(upper)}


def rates_that_match(fractions, rate_bounds, amount_bounds):
    matching = {}
    for fraction in fractions:
        lower = max(rate_bounds[0], amount_bounds[0] / fraction)
        upper = min(rate_bounds[1], amount_bounds[1] / fraction)
        if lower < upper:
            matching[str(fraction)] = interval(lower, upper)
    return matching


def common_rate_test(farmers, irs_row, ratio):
    quantity = Fraction(farmers["quantity_shares"])
    farmers_reported = Fraction(farmers["consideration_usd_whole_dollars"])
    reported = Fraction(irs_row["gross_sales_price_usd"])
    half_dollar = Fraction(1, 2)
    half_cent = Fraction(1, 200)
    irs_bounds = (reported - half_dollar, reported + half_dollar)
    irs_nearest_after_cent_rounding = tuple(bound - half_cent for bound in irs_bounds)
    irs_exact_after_cent_rounding = (reported - half_cent, reported + half_cent)
    fractions = sorted({
        (count * ratio) % 1 for count in range(1, ratio.denominator)
    })
    scenarios = {}
    for mode, bounds in {
        "nearest_dollar": (farmers_reported - half_dollar, farmers_reported + half_dollar),
        "truncate": (farmers_reported, farmers_reported + 1),
    }.items():
        rate_bounds = tuple(bound / quantity for bound in bounds)
        rates_with_cent_rounding = tuple((bound - half_cent) / quantity for bound in bounds)
        scenarios[mode] = {
            "implied_rate_usd_per_child_share": interval(*rate_bounds),
            "common_rates_by_irs_fraction_if_nearest_dollar": rates_that_match(
                fractions, rate_bounds, irs_bounds
            ),
            "compatible_fractions_if_irs_product_exact": [
                str(fraction) for fraction in fractions
                if fraction * rate_bounds[0] <= reported < fraction * rate_bounds[1]
            ],
            "payment_rounded_to_cents": {
                "common_rates_by_irs_fraction_if_nearest_dollar": rates_that_match(
                    fractions, rates_with_cent_rounding, irs_nearest_after_cent_rounding
                ),
                "common_rates_by_irs_fraction_if_exact_cash_amount": rates_that_match(
                    fractions, rates_with_cent_rounding, irs_exact_after_cent_rounding
                ),
            },
        }
    return {
        "assumptions": [
            "One pooled fractional entitlement per reporting holder derived from whole parent shares",
            "A common proceeds rate applicable to both records with no holder-specific adjustments",
        ],
        "farmers": farmers,
        "irs": irs_row,
        "enumerated_irs_fractions_shares": [str(fraction) for fraction in fractions],
        "irs_report_usd_if_nearest_dollar": interval(*irs_bounds),
        "farmers_reporting_scenarios": scenarios,
    }


def issuer_vontier(data):
    pages = PdfReader(BytesIO(data)).pages
    terms = " ".join(pages[5].extract_text().split())
    tax_example = " ".join(pages[1].extract_text().split())
    required = (
        "On October 9, 2020",
        "two shares of Vontier common stock for every five shares of Fortive",
        "September 25, 2020",
        "aggregated and sold in the public market",
    )
    if any(fragment not in terms for fragment in required) or "$30.38" not in tax_example:
        raise ValueError("Vontier issuer terms differ")
    return {
        "parent": "FTV",
        "child": "VNT",
        "VNT_shares_per_FTV_share": "2/5",
        "record_date": "2020-09-25",
        "distribution_date": "2020-10-09",
        "tax_basis_example_vnt_per_share_usd": "30.38",
    }


def run(sources):
    manifest = json.loads((HERE / "sources.json").read_text())
    farmers_source = manifest["farmers_audit"]
    farmers = json.loads(checked_bytes(REPO / farmers_source["path"], farmers_source["sha256"]))
    by_symbol = {row["symbol"]: row for row in farmers["rows"]}
    forms = {}
    for name, metadata in manifest["irs_xml"].items():
        data = checked_bytes(sources / name, metadata["sha256"])
        if f"{crc32(data):08x}" != metadata["zip_crc32"]:
            raise ValueError(f"IRS ZIP member CRC differs for {name}")
        forms[metadata["label"]] = irs_vontier_rows(data, metadata["ein"], metadata["tax_year"])
    crosswicks, = (row for row in forms["Crosswicks"]["rows"] if row["explicit_cash_in_lieu"])

    issuer = manifest["vontier_issuer"]
    terms = issuer_vontier(checked_bytes(sources / issuer["file"], issuer["sha256"]))
    scanned = []
    for name, metadata in manifest["irs_scanned_pdf"].items():
        data = checked_bytes(sources / name, metadata["sha256"])
        pages = PdfReader(BytesIO(data)).pages
        if len(pages) != metadata["pages"]:
            raise ValueError(f"Page count differs for {name}")
        for row in metadata["verified_transcription"]:
            if row["page"] > len(pages):
                raise ValueError(f"Transcribed page outside PDF for {name}")
            scanned.append({"file": name, **row})

    organon, = (row for row in scanned if row["symbol"] == "OGN")
    organon_test = common_rate_test(
        by_symbol["OGN"], organon, Fraction(manifest["organon_issuer"]["organon_shares_per_merck_share"])
    )

    krs_source = manifest["krs_custody_audit"]
    krs = json.loads(checked_bytes(REPO / krs_source["path"], krs_source["sha256"]))
    krs_rate, = set(krs["implied_rates_if_account_records_match"]["MRK"].values())
    krs_rate = Fraction(krs_rate)
    irs_organon_amount = Fraction(organon["gross_sales_price_usd"])
    organon_test["compatible_irs_fractions_using_conditional_krs_rate"] = [
        str(Fraction(numerator, 10)) for numerator in range(1, 10)
        if irs_organon_amount - Fraction(1, 2)
        <= krs_rate * Fraction(numerator, 10) < irs_organon_amount + Fraction(1, 2)
    ]
    organon_test["conditional_krs_rate_usd_per_ogn"] = str(krs_rate)

    price = Decimal(manifest["viatris_occ"]["cash_in_lieu_unit_price_usd"])
    viatris_amount = price * Decimal(by_symbol["VTRS"]["quantity_shares"])
    return {
        "scope": "External account disclosures, with no transfer or cash posting recorded for the model",
        "issuer_vontier_terms": terms,
        "irs_vontier_part_iv": forms,
        "irs_scanned_part_iv_transcriptions": scanned,
        "vontier_common_rate_test": common_rate_test(
            by_symbol["VNT"], crosswicks, Fraction(terms["VNT_shares_per_FTV_share"])
        ),
        "organon_common_rate_test": organon_test,
        "viatris_option_reference_check": {
            "occ_memo_unit_price_usd": str(price),
            "farmers": by_symbol["VTRS"],
            "amount_at_option_reference_usd": str(viatris_amount.normalize()),
            "nearest_dollar_usd": int(viatris_amount + Decimal("0.5")),
            "truncated_usd": int(viatris_amount),
        },
        "new_model_cash_bookings": 0,
        "new_model_child_share_deliveries": 0,
        "new_strict_window_admissions": 0,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = run(args.sources)
    body = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if (HERE / "result.json").read_bytes() != body.encode():
            raise SystemExit("Stored fractional cash result differs")
        print("Fractional cash source and calculation replay passed")
    else:
        print(body, end="")


if __name__ == "__main__":
    main()
