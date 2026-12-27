"""Повтор статического расчета R70 для Сол 3 на CPython 3.13"""

import csv
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from chapter import section
from claims import MODELS, UNKNOWN, YEARS, annual_claims, archive_accounts, daily_bounds, gross_cases, require, synthetic_worlds
from comparison import compare_2020, pair_rows, reference_accounts


BASE_SHA = "1358088f23896d74c70a446abfb5559f983ca302"
R68_ANNUAL_SHA = "fba6f05fbe67b1d51834559d9e3a492edd50eb5a"
R70 = Path("research/hq_reviews/r70")
R68 = Path("research/hq_reviews/r68")


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_inputs(root):
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split("  ", 1)
        require(sha(root / relative) == expected, relative)


def read_rows(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def csv_value(value):
    if not isinstance(value, D):
        return value
    if value == 0:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def write_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        table = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        table.writeheader()
        table.writerows({k: csv_value(v) for k, v in r.items()} for r in rows)


def analyze(root):
    archive_path = root / R70 / "archive"
    accounts, accounting = archive_accounts(read_rows(archive_path / "daily.csv"), read_rows(archive_path / "books.csv"),
                                            read_rows(root / R70 / "fields.csv"))
    reference = reference_accounts(read_rows(root / R68 / "shared/accounts.csv"))
    claims, daily, gross, pairs = [], [], [], []
    for year in YEARS:
        for model in MODELS:
            key = year, model
            profile = daily_bounds(year, model, accounts[key])
            stats = annual_claims(year, model, accounts[key], accounting[key], profile)
            daily.extend(profile)
            claims.append(stats)
            gross.extend(gross_cases(year, model, stats["accounting_gross_distributions_usd"],
                                     stats["accrual_lower_usd"], stats["payment_lower_usd"]))
        pairs.extend(pair_rows(year, "ARCHIVE_FULL", {model: accounts[year, model][-1] for model in MODELS}))
    common, comparison, tails = compare_2020(accounts, reference)
    pairs.extend(pair_rows(2020, "ARCHIVE_COMMON", {model: accounts[2020, model][-2] for model in MODELS}))
    pairs.extend(pair_rows(2020, "R68_COMMON", {model: reference[model][-1] for model in MODELS}))
    return dict(claims=claims, daily_bounds=daily, gross_scenarios=gross, pairs=pairs, comparison_2020=common,
                comparison_2020_summary=comparison, archive_2020_tail=tails, synthetic_worlds=synthetic_worlds())


def summary(root, tables):
    meta = json.loads((root / R70 / "archive/manifest.json").read_bytes())
    full_pairs = [r for r in tables["pairs"] if r["version"] == "ARCHIVE_FULL"]
    gross = tables["gross_scenarios"]
    return dict(assignment_sha=BASE_SHA, archive_extraction_base=meta["base"], archive_schema=meta["schema"],
                archive_sources={year: dict(name=name, blob=blob, sha256=digest)
                                 for year, (name, blob, digest) in meta["sources"].items()},
                r68_annual_sha=R68_ANNUAL_SHA, archive_books=len(tables["claims"]),
                archive_closings_after_start=len(tables["daily_bounds"]),
                positive_count_zero_sum_days=sum(r["days_positive_count_zero_sum"] for r in tables["claims"]),
                gross_hypothetical_accruals_stop=sum(r["conditional_status"] == "STOP" for r in gross
                                                    if r["assumed_gross_meaning"] == "ACCRUALS"),
                gross_hypothetical_payments_compatible=sum(r["conditional_status"] == "COMPATIBLE" for r in gross
                                                           if r["assumed_gross_meaning"] == "PAYMENTS"),
                full_year_pair_sign_reversals=sum(r["sign_reversal"] for r in full_pairs),
                full_year_pair_tie_changes=sum(r["tie_changed"] for r in full_pairs),
                comparison_2020_matched_rows=len(tables["comparison_2020"]),
                gross_field_meaning=UNKNOWN, actual_credit=UNKNOWN, actual_spendability=UNKNOWN,
                current_version_2019_and_2021=UNKNOWN, controls_ec="NOT_GRANTED")


def run(root, out):
    verify_inputs(root)
    tables = analyze(root)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        write_rows(out / f"{name}.csv", rows)
    report = summary(root, tables)
    (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                      encoding="utf-8")
    text = section(tables["claims"], tables["gross_scenarios"], tables["pairs"], tables["comparison_2020_summary"],
                   tables["archive_2020_tail"])
    (out / "section.md").write_text(text, encoding="utf-8")
    checksums = [f"{sha(path)}  {path.name}" for path in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("\n".join(checksums) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python3.13 -I -B run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
