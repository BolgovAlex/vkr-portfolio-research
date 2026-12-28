"""Check the full published S03 bridge against a public FSDS mirror extract."""

import argparse
from collections import defaultdict
import csv
from decimal import Decimal
import gzip
import json
from pathlib import Path

import pandas as pd

from tools.repro import audit_s03_sec_quarters as sec
from tools.repro.audit_s03_sec_bridge import ALL, EXPECTED, KEYS, REPO, quarter_of


CONTROL = "research/stages/s03/sec_quarter_audit/full_replay/control_comparisons.csv.gz"
CONTROL_SHA = "e7cd7cbc8d0348b52cec36402e4ddf8bfb02f844bba6475ab273bc6288c833a8"
DIRECT = REPO / "research/stages/s03/sec_quarter_audit/public_mirror/direct_filings.json"
MIRROR_REVISION = "75008a0c4943e108944d0bc3982a12ab699ad70a"
MIRROR_LFS_SHA = "fdfd9c5807dac4725a1fb0b84b42a547be75f9a70d3568280a45930d1776a044"
SUB_FIELDS = ["adsh", "cik", "form", "period", "filed"]
NUM_FIELDS = ["adsh", "tag", "version", "ddate", "qtrs", "uom", "segments", "coreg", "value"]
STATUSES = ("version_status", "bridge_status", "sub_status", "sec_cfo_status",
            "sec_assets_status", "sec_pair_status", "ratio_status")


def csv_rows(path, fields=None):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as source:
        rows = csv.DictReader(source)
        if fields is not None and rows.fieldnames != fields:
            raise ValueError(f"Unexpected columns in {path.name}: {rows.fieldnames}")
        yield from rows


def cohort():
    bridge = pd.read_parquet(REPO / "research/stages/s03/bridge/provenance_development.parquet")
    versions = pd.read_parquet(REPO / "data/long_history/fundamentals/companyfacts_cfo_versions.parquet")
    bridge = bridge.loc[bridge.accession.notna()].rename(columns={"issuer_cik": "cik"})
    assert not bridge[KEYS + ["source_filed"]].isna().any().any()
    bridge = bridge.assign(filing_quarter=bridge.source_filed.map(quarter_of))
    bridge = bridge[bridge.filing_quarter.isin(ALL)]
    grouped = bridge.groupby(KEYS, sort=True).agg(
        provenance_rows=("security_id", "size"),
        bridge_ratios=("reported_operating_cashflow_total_to_assets_end", list),
        bridge_sha=("source_sha256", lambda values: sorted(set(values))),
        bridge_filed=("source_filed", lambda values: sorted(set(values))),
        filing_quarter=("filing_quarter", "first"),
    ).reset_index()
    assert (len(grouped), len(bridge)) == EXPECTED["full"]
    merged = grouped.merge(versions, on=KEYS, how="left", indicator=True, validate="one_to_one")
    return merged


def load_mirror(sub_path, num_path, accessions):
    submissions = defaultdict(set)
    facts = defaultdict(list)
    sub_rows, num_rows = 0, 0
    for row in csv_rows(sub_path, SUB_FIELDS):
        assert row["adsh"] in accessions
        submissions[row["adsh"]].add(tuple(row[field] for field in SUB_FIELDS[1:]))
        sub_rows += 1
    for row in csv_rows(num_path, NUM_FIELDS):
        assert row["adsh"] in accessions and row["tag"] in (sec.CFO_TAG, sec.ASSETS_TAG)
        assert row["version"].startswith("us-gaap/")
        facts[(row["adsh"], row["tag"], row["ddate"])].append(row)
        num_rows += 1
    return submissions, facts, sub_rows, num_rows


def compare_row(row, submissions, facts):
    result = {key: row[key] for key in KEYS + ["filing_quarter", "provenance_rows"]}
    filed = row["bridge_filed"]
    reference = row.get("filed")
    result.update({
        "filed": filed[0] if len(filed) == 1 else "",
        "version_status": str(row["_merge"]),
        "bridge_status": "unknown", "sub_status": "missing_from_mirror",
        "sec_cfo_status": "unknown", "sec_assets_status": "unknown",
        "sec_pair_status": "unknown", "ratio_status": "unknown",
    })
    if row["_merge"] != "both":
        return result
    result["bridge_status"] = ("match" if len(row["bridge_sha"]) == len(filed) == 1
        and row["bridge_sha"][0] == row["source_sha256"] and filed[0] == reference
        and all(pd.notna(x) and abs(x - row["cfo_to_assets"]) < 1e-12 for x in row["bridge_ratios"])
        else "mismatch_or_ambiguous")
    result.update({
        "source_cfo_usd": row["cfo_usd"], "source_assets_usd": row["assets_usd"],
        "source_ratio": row["cfo_to_assets"], "source_period_start": row["period_start"],
    })
    matches = submissions.get(row["accession"], set())
    if len(matches) != 1:
        if matches:
            result["sub_status"] = "ambiguous_in_mirror"
        return result
    cik, form, period, mirror_filed = next(iter(matches))
    result["sub_form"], result["sub_period"] = form, period
    result["sub_status"] = ("match" if cik.isdigit() and int(row["cik"]) == int(cik)
        and result["filed"].replace("-", "") == mirror_filed else "cik_or_filed_mismatch")
    sec.compare_sec(result, row, facts)
    end = pd.Timestamp(row["period_end"])
    previous = end.replace(day=1) - pd.Timedelta(days=1)
    current = end + pd.offsets.MonthEnd(0)
    rounded = min((previous, current), key=lambda date: abs((end - date).days)).strftime("%Y%m%d")
    for kind, tag in (("cfo", sec.CFO_TAG), ("assets", sec.ASSETS_TAG)):
        candidates = facts.get((row["accession"], tag, rounded), [])
        result[f"sec_{kind}_versions"] = "|".join(sorted({item["version"] for item in candidates}))
        result[f"sec_{kind}_contexts"] = "|".join(sorted({
            f"{item['uom']};qtrs={item['qtrs']};segments={item['segments']};coreg={item['coreg']}"
            for item in candidates
        }))
    return result


def control_matches(rows):
    # Compare the same SEC facts, context and values across the mirror and three ZIPs.
    by_key = {tuple(str(row[key]) for key in KEYS): row for row in rows}
    fields = ["sub_status", "sub_form", "sub_period", "date_is_rounded", "sec_pair_status"]
    fields += [f"sec_{kind}_{name}" for kind in ("cfo", "assets") for name in
               ("status", "candidates", "distinct_values", "other_contexts", "versions", "contexts", "values")]
    control_rows = []
    for official in csv_rows(REPO / CONTROL):
        key = tuple(official[column] for column in KEYS)
        mirror = by_key[key]
        mismatch = []
        for field in fields:
            actual, expected = str(mirror.get(field, "")), official[field]
            if field.endswith("_values"):
                same = {Decimal(v) for v in actual.split("|") if v} == {
                    Decimal(v) for v in expected.split("|") if v
                }
            else:
                same = actual == expected
            if not same:
                mismatch.append(field)
        control_rows.append({
            **dict(zip(KEYS, key)), "original_zip_quarter": official["quarter"], "different_fields": mismatch,
        })
    assert len(control_rows) == EXPECTED["control"][0]
    return control_rows


def verify_direct_filings(rows, path):
    unresolved = {
        tuple(row[key] for key in KEYS): row for row in rows
        if row["sec_pair_status"] != "match"
    }
    reviewed = {}
    document = json.loads(path.read_bytes())
    assert document["method"] == "manual_sec_filing_statement_transcription"
    for filing in document["filings"]:
        key = tuple(filing[column] for column in KEYS)
        assert key in unresolved and key not in reviewed
        source = unresolved[key]
        assert filing.get("mirror_sub_status", "missing_from_mirror") == source["sub_status"]
        assert (filing.get("mirror_cfo_status", source["sec_cfo_status"]) == source["sec_cfo_status"]
                and filing.get("mirror_assets_status", source["sec_assets_status"]) == source["sec_assets_status"])
        assert filing["source_url"].startswith("https://www.sec.gov/Archives/edgar/data/")
        assert filing["filed"] == source["filed"] and source["bridge_status"] == "match"
        assert Decimal(filing["cfo_usd"]) == Decimal(str(source["source_cfo_usd"]))
        assert Decimal(filing["assets_usd"]) == Decimal(str(source["source_assets_usd"]))
        reviewed[key] = source
    return reviewed


def run(sub_path, num_path, direct_path, output):
    for relative, digest in {**sec.REPO_HASHES, CONTROL: CONTROL_SHA}.items():
        assert sec.sha(REPO / relative) == digest, relative
    merged = cohort()
    accessions = set(merged.accession)
    submissions, facts, sub_rows, num_rows = load_mirror(sub_path, num_path, accessions)
    rows = [compare_row(row, submissions, facts) for row in merged.to_dict("records")]
    control = control_matches(rows)
    direct = verify_direct_filings(rows, direct_path)
    frame = pd.DataFrame(rows)
    exceptions = frame[(frame.version_status != "both") | (frame[list(STATUSES[1:])] != "match").any(axis=1)]
    by_key = {column: {str(k): int(v) for k, v in frame[column].value_counts(dropna=False).items()}
              for column in STATUSES}
    by_provenance_row = {column: {str(k): int(v) for k, v in frame.groupby(column).provenance_rows.sum().items()}
                         for column in STATUSES}
    by_quarter = {quarter: {
        "bridge_keys": len(group), "confirmed_pairs": int((group.sec_pair_status == "match").sum()),
    } for quarter, group in frame.groupby("filing_quarter")}
    direct_by_status = pd.Series([row["sub_status"] for row in direct.values()]).value_counts()
    direct_provenance_rows = sum(row["provenance_rows"] for row in direct.values())
    assert set(by_quarter) == set(ALL)
    output.mkdir()
    frame.to_csv(output / "comparisons.csv", index=False)
    exceptions.to_csv(output / "exceptions.csv", index=False)
    (output / "control.json").write_text(json.dumps(control, indent=2, allow_nan=False) + "\n")
    receipt = {
        "source": "public_third_party_sec_fsds_mirror",
        "mirror_repository": "https://huggingface.co/datasets/erlenbusch/sec-edgar",
        "mirror_revision": MIRROR_REVISION,
        "host_reported_database_lfs_sha256": MIRROR_LFS_SHA,
        "original_quarter_zip_equivalence_claimed": False,
        "reference_project_revision": "5e211161906b6e4c252d3063886aaef4f2421311",
        "repository_inputs_sha256": {**sec.REPO_HASHES, CONTROL: CONTROL_SHA},
        "sub_sha256": sec.sha(sub_path), "num_sha256": sec.sha(num_path),
        "mirror_sub_rows": sub_rows, "mirror_num_rows": num_rows,
        "bridge_keys": len(frame), "bridge_rows": int(frame.provenance_rows.sum()),
        "required_accessions": len(accessions), "provided_submission_accessions": len(submissions),
        "by_key": by_key, "by_provenance_row": by_provenance_row, "by_filing_quarter": by_quarter,
        "control_keys": len(control), "control_keys_with_differences": sum(bool(row["different_fields"]) for row in control),
        "exception_keys": len(exceptions),
        "direct_filings_sha256": sec.sha(direct_path),
        "direct_filings_confirmed_keys_by_sub_status": {key: int(value) for key, value in direct_by_status.items()},
        "direct_filings_confirmed_provenance_rows": int(direct_provenance_rows),
        "combined_confirmed_value_keys": by_key["sec_pair_status"].get("match", 0) + len(direct),
        "combined_confirmed_value_provenance_rows": by_provenance_row["sec_pair_status"].get("match", 0)
            + int(direct_provenance_rows),
        "outputs_sha256": {name: sec.sha(output / name) for name in ("comparisons.csv", "exceptions.csv", "control.json")},
    }
    (output / "receipt.json").write_text(json.dumps(receipt, indent=2, allow_nan=False) + "\n")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sub", type=Path, required=True)
    parser.add_argument("--num", type=Path, required=True)
    parser.add_argument("--direct-filings", type=Path, default=DIRECT)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.sub, args.num, args.direct_filings, args.output)
    print(json.dumps({key: result[key] for key in (
        "bridge_keys", "bridge_rows", "by_key", "control_keys_with_differences",
        "combined_confirmed_value_keys",
    )}, indent=2))


if __name__ == "__main__":
    main()
