"""Audit monthly availability of exact SEC CFO/Assets at issuer level, 2000–2025."""

import hashlib
import json
import math
import re
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pandas as pd

from s03 import EXACT, LONG, OUT, ROOT, file_info, latest_exact, load_json, save_json


REGISTER = ROOT / "research/data_release_v1/fundamentals/issuer_layer_v5/source_register.json"
SIGNALS = ROOT / "data/long_history/market/monthly_signals.csv"
ASSETS = "Assets"
CASH_FLOW = "NetCashProvidedByUsedInOperatingActivities"


def sec_tag_facts(tag_data, tag):
    output = {}
    for fact in tag_data.get(tag, {}).get("units", {}).get("USD", []):
        accession, filed, start, end = (fact.get(key, "") for key in ("accn", "filed", "start", "end"))
        if fact.get("form") not in {"10-K", "10-K/A"} or not accession or not filed:
            continue
        if not "1998-01-01" <= end <= "2025-12-31" or not end <= filed <= "2026-12-31":
            continue
        if tag == ASSETS and start:
            continue
        if tag == CASH_FLOW and (not start or not 330 <= (date.fromisoformat(end) - date.fromisoformat(start)).days + 1 <= 400):
            continue
        output.setdefault((accession, end), set()).add((start, filed, Decimal(str(fact["val"]))))
    return output


def verify_source(versions, register):
    source_by_cik = {row["cik"]: row for row in register}
    assert len(source_by_cik) == len(register) == 519
    candidate_key = ["cik", "accession", "period_end"]
    assert not versions.duplicated(candidate_key).any()
    extracted = {}
    for cik, entry in source_by_cik.items():
        path = ROOT / entry["path"]
        payload = path.read_bytes()
        assert hashlib.sha256(payload).hexdigest() == entry["sha256"]
        raw = json.loads(payload)
        assert str(raw["cik"]).zfill(10) == cik
        tags = raw.get("facts", {}).get("us-gaap", {})
        cfo_cells, asset_cells = sec_tag_facts(tags, CASH_FLOW), sec_tag_facts(tags, ASSETS)
        for accession, period_end in cfo_cells.keys() & asset_cells.keys():
            cfo, asset = cfo_cells[accession, period_end], asset_cells[accession, period_end]
            if len(cfo) != 1 or len(asset) != 1:
                continue
            start, cfo_filed, numerator = next(iter(cfo))
            _, asset_filed, denominator = next(iter(asset))
            if denominator <= 0:
                continue
            extracted[cik, accession, period_end] = start, max(cfo_filed, asset_filed), numerator, denominator
    assert len(extracted) == len(versions)
    for row in versions.itertuples(index=False):
        expected = extracted[row.cik, row.accession, row.period_end]
        actual = row.period_start, row.filed, Decimal(row.cfo_usd), Decimal(row.assets_usd)
        assert actual == expected
        assert row.source_path == source_by_cik[row.cik]["path"]
        assert row.source_sha256 == source_by_cik[row.cik]["sha256"]
        assert (date.fromisoformat(row.filed) + timedelta(days=1)).isoformat() == row.available_date
        assert (date.fromisoformat(row.filed) - date.fromisoformat(row.period_end)).days == row.filing_lag_days
        assert float(actual[-2] / actual[-1]) == row.cfo_to_assets
    return len(extracted)


def verify_primary_examples():
    rows = pd.read_csv(LONG / "verified_examples.csv", dtype={"cik": str}).set_index("accession")
    filings = pd.read_csv(LONG / "cohort_annual_accessions.csv", dtype={"cik": str}).set_index("accession")
    definitions = load_json(LONG / "document_observations.json")
    checks = Counter()
    primary_files = []
    for example in definitions:
        accession = example["accession"]
        row = rows.loc[accession]
        assert example["period_end"] == row.period_end and example["url"] == row.source_url
        filing = filings.loc[accession]
        assert filing.cik == row.cik and filing.filed == row.filed
        assert filing.report_date == row.period_end and filing.primary_url == row.source_url
        assert example["cfo_usd_millions"] == row.cfo_usd_millions
        assert example["assets_usd_millions"] == row.assets_usd_millions
        assert math.isclose(row.cfo_usd_millions / row.assets_usd_millions, row.cfo_to_assets, abs_tol=1e-15)
        if row.archive_bytes_saved:
            path = LONG / "raw/filings" / f"{accession}_{row.source_url.rsplit('/', 1)[-1]}"
            assert file_info(path)["sha256"] == row.archive_sha256
            primary_files.append(path)
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            for feature in ("assets", "cfo"):
                pattern = re.compile(example[f"{feature}_regex"], re.IGNORECASE)
                values = [match.group(1) for line in lines if (match := pattern.match(line))]
                assert len(values) == 1 and int(values[0].replace(",", "")) == row[f"{feature}_usd_millions"]
            checks["local_primary_txt_reparsed"] += 1
        elif row.companyfacts_exact_report_cfo_to_assets:
            path = LONG / "raw/companyfacts" / f"CIK{row.cik}.json"
            receipt_path = path.with_suffix(".json.receipt.json")
            receipt = load_json(receipt_path)
            assert file_info(path)["sha256"] == receipt["sha256"]
            primary_files.extend([path, receipt_path])
            snapshot = load_json(path)
            assert str(snapshot["cik"]).zfill(10) == row.cik
            tags = snapshot["facts"]["us-gaap"]
            for tag, amount in [(CASH_FLOW, row.cfo_usd_millions), (ASSETS, row.assets_usd_millions)]:
                cell = sec_tag_facts(tags, tag)[accession, row.period_end]
                assert len(cell) == 1
                _, filed, value = next(iter(cell))
                assert filed == row.filed and value == 1000000 * int(amount)
            checks["primary_html_figures_matched_to_exact_tags"] += 1
        else:
            assert row.verification == "manual_public_primary_html"
            checks["prior_manual_primary_html_audit_without_local_bytes"] += 1
    return dict(checks), primary_files


def build_issuer_grid(versions, ciks, signals):
    converted = versions.rename(columns={"filed": "source_filed", "cfo_usd": "numerator", "assets_usd": "denominator"})
    converted["version_id"] = converted.accession
    by_cik = {cik: list(group.itertuples(index=False)) for cik, group in converted.groupby("cik")}
    records = []
    dates = [(signal, date.fromisoformat(signal)) for signal in signals]
    for cik in ciks:
        for signal, signal_day in dates:
            status, chosen = latest_exact(by_cik.get(cik, []), signal, signal_day)
            selected = (None,) * 6 if chosen is None else (
                chosen.accession, chosen.period_start, chosen.period_end, chosen.source_filed, chosen.available_date,
                chosen.cfo_to_assets,
            )
            records.append((signal, cik, *selected, status))
    return pd.DataFrame(records, columns=["signal_date", "issuer_cik", "accession", "period_start", "period_end",
                                         "source_filed", "available_date", EXACT, "status"]).sort_values(
                                             ["signal_date", "issuer_cik"], ignore_index=True,
                                         )


def test_selection_edges():
    def record(period, filed, accession="1", numerator="10", denominator="100"):
        return SimpleNamespace(period_end=period, source_filed=filed,
                               available_date=(date.fromisoformat(filed) + timedelta(days=1)).isoformat(),
                               period_start=period[:4] + "-01-01", accession=accession, version_id=accession,
                               numerator=numerator, denominator=denominator)

    def select(candidates, signal):
        return latest_exact(candidates, signal, date.fromisoformat(signal))

    first = record("2023-12-31", "2024-02-10")
    second = record("2023-12-31", "2024-03-25", "2")
    retrospective = record("2022-12-31", "2024-04-03", "3")
    conflict = record("2023-12-31", "2024-03-25", "4", "15", "150")
    age_550 = (date.fromisoformat(first.period_end) + timedelta(days=550)).isoformat()
    age_551 = (date.fromisoformat(first.period_end) + timedelta(days=551)).isoformat()
    assert select([first], "2024-02-10")[1] is None
    assert select([first], "2024-02-11")[1] is first
    assert select([first, second], "2024-03-25")[1] is first
    assert select([first, second, retrospective], "2024-04-04")[1] is second
    assert select([first, second, conflict], "2024-03-26")[0] == "ambiguous_latest_filing_or_annual_context"
    assert select([first], age_550)[1] is first
    assert select([first], age_551)[0] == "stale_reporting_period_over_550_days"
    return 7


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    path = LONG / "companyfacts_cfo_versions.parquet"
    versions = pd.read_parquet(path)
    register = load_json(REGISTER)
    checks, primary_files = verify_primary_examples()
    checks["asof_selection_edge_cases"] = test_selection_edges()
    checks["direct_formula_and_raw_tag_match"] = verify_source(versions, register)
    checks["issuer_json_sha256_checked"] = len(register)
    ciks = sorted(entry["cik"] for entry in register)
    signals = pd.read_csv(SIGNALS, usecols=["date"]).date.tolist()
    assert len(signals) == len(set(signals)) == 312
    assert signals == sorted(signals) and signals[0] == "2000-01-31" and signals[-1] == "2025-12-31"
    issuer_grid = build_issuer_grid(versions, ciks, signals)
    assert not issuer_grid.duplicated(["signal_date", "issuer_cik"]).any()
    observed = issuer_grid.loc[issuer_grid[EXACT].notna()]
    assert observed.source_filed.lt(observed.signal_date).all() and observed.available_date.le(observed.signal_date).all()
    assert (pd.to_datetime(observed.signal_date) - pd.to_datetime(observed.period_end)).dt.days.between(0, 550).all()
    cutoff = "2021-12-31"
    prefix = build_issuer_grid(versions.loc[versions.available_date.le(cutoff)], ciks,
                               [signal for signal in signals if signal <= cutoff])
    pd.testing.assert_frame_equal(issuer_grid.loc[issuer_grid.signal_date.le(cutoff)].reset_index(drop=True), prefix)
    checks["prefix_rows_invariant_to_later_reports"] = len(prefix)
    checks["available_issuer_signals_timed"] = len(observed)

    counts = issuer_grid.groupby("signal_date")[EXACT].agg(available_ciks="count", registered_ciks="size")
    counts_by_year = counts.assign(year=counts.index.str[:4]).groupby("year").agg(
        signals=("registered_ciks", "size"), available_cik_rows=("available_ciks", "sum"),
        min_ciks=("available_ciks", "min"), max_ciks=("available_ciks", "max"),
        december_ciks=("available_ciks", "last"), registered_cik_rows=("registered_ciks", "sum"),
    )
    issuer_grid.to_parquet(OUT / "long_cfo_issuer_availability.parquet", index=False, compression="zstd")
    counts.to_csv(OUT / "long_cfo_coverage_by_signal.csv")
    counts_by_year.to_csv(OUT / "long_cfo_coverage_by_year.csv")
    save_json(OUT / "long_verification.json", {
        "status": "PASS_issuer_source_availability_only", "scope": "Fixed 519 CIK register regardless of monthly membership or trading",
        "checks": checks, "start": signals[0], "end": signals[-1], "signals": len(signals),
        "first_observed_signal": str(observed.signal_date.min()), "registered_issuer_signal_rows": len(issuer_grid),
        "observed_issuer_signal_rows": len(observed), "observed_issuer_ciks": int(observed.issuer_cik.nunique()),
        "targets_read": False, "fits": 0, "issuer_ids_prove_security_identity": False,
        "dated_security_link_gate": "A security comparison must filter annual versions by the dated link before the as-of selection. The issuer grid alone cannot be joined on a current ticker or used as an admission mask.",
        "segment_rule": "This grid tracks selected SEC tags. Legacy examples are audited separately and are not used to backfill the structured snapshot.",
    })
    outputs = [OUT / name for name in ("long_cfo_issuer_availability.parquet", "long_cfo_coverage_by_signal.csv",
                                      "long_cfo_coverage_by_year.csv", "long_verification.json")]
    save_json(OUT / "long_manifest.json", {
        "inputs": [file_info(item) for item in (path, REGISTER, SIGNALS, LONG / "verified_examples.csv",
                                                 LONG / "document_observations.json", LONG / "cohort_annual_accessions.csv",
                                                 *primary_files)],
        "outputs": [file_info(item) for item in outputs],
        "script": file_info(ROOT / "tools/stage_close/s03_long.py"),
        "selection_code": file_info(ROOT / "tools/stage_close/s03.py"),
        "command": "python tools/stage_close/s03_long.py", "random_seed": None, "fits": 0,
    })
    print((OUT / "long_verification.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
