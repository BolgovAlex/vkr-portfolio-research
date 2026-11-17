"""Audit historical SEC data availability. Reads v1 sources and writes a separate data probe."""

import argparse
import csv
import hashlib
import json
import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd
import requests


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/long_history/fundamentals"
RAW = OUT / "raw"
V1 = ROOT / "data/release_v1/fundamentals/issuer_layer_v5"
REGISTER = ROOT / "research/data_release_v1/fundamentals/issuer_layer_v5/source_register.json"
COHORT = {
    "0000320193": ("AAPL", "continuing"),
    "0000789019": ("MSFT", "continuing"),
    "0000051143": ("IBM", "continuing"),
    "0000021344": ("KO", "continuing"),
    "0001024401": ("ENRON", "early_exit"),
    "0000723527": ("WORLDCOM_MCI", "early_exit"),
    "0000806085": ("LEHMAN", "early_exit"),
    "0000933136": ("WAMU", "early_exit"),
    "0001310067": ("SHLD", "later_exit"),
    "0000719739": ("SIVB", "later_exit"),
    "0001813756": ("WE", "later_exit"),
    "0000718877": ("ATVI", "later_exit"),
}
DATA_SEC = "https://data.sec.gov"
ARCHIVES = "https://www.sec.gov/Archives/edgar/data"
AVAILABLE_DAYS = 1
PRIOR_AGE_DAYS = 550
WINDOWS = ((2000, 2006), (2007, 2021), (2022, 2025))
CFO = "NetCashProvidedByUsedInOperatingActivities"
FLOW = {CFO, "NetIncomeLoss", "ProfitLoss"}
INSTANT = {
    "Assets", "CashAndCashEquivalentsAtCarryingValue", "Liabilities",
    "StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
}
FEATURE_TAGS = {
    "cfo_to_assets": CFO,
    "net_income_parent_to_assets": "NetIncomeLoss",
    "profit_consolidated_to_assets": "ProfitLoss",
    "cash_to_assets": "CashAndCashEquivalentsAtCarryingValue",
    "liabilities_to_assets": "Liabilities",
    "equity_parent_to_assets": "StockholdersEquity",
    "equity_total_including_nci_to_assets": "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
}
FORMS = {"10-K", "10-K/A"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    with path.open(encoding="utf-8-sig") as source:
        return json.load(source)


def dump_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def archive_url(cik, accession, primary):
    return f"{ARCHIVES}/{int(cik)}/{accession.replace('-', '')}/{primary}"


def window(year):
    return next((f"{first}-{last}" for first, last in WINDOWS if first <= year <= last), None)


class SourceCache:
    def __init__(self, allow_fetch, user_agent):
        self.allow_fetch = allow_fetch
        self.user_agent = user_agent
        self.records = {}

    def get(self, url, name):
        path = RAW / name
        metadata = path.with_name(f"{path.name}.receipt.json")
        previous = read_json(metadata) if metadata.exists() else None
        if previous is None or (self.allow_fetch and previous["status"] is None):
            if not self.allow_fetch:
                raise FileNotFoundError(f"Missing receipt {metadata}")
            path.parent.mkdir(parents=True, exist_ok=True)
            before = datetime.now(timezone.utc).isoformat()
            try:
                response = requests.get(url, headers={"User-Agent": self.user_agent}, timeout=12)
                result = {"status": response.status_code, "response_bytes": len(response.content)}
                if response.ok:
                    path.write_bytes(response.content)
                    result["sha256"] = sha(response.content)
                else:
                    result["response_sha256"] = sha(response.content)
            except requests.RequestException as exc:
                result = {"status": None, "error": str(exc)}
            result.update(url=url, retrieved_utc=before, path=path.relative_to(ROOT).as_posix())
            if previous is not None:
                history = previous.pop("previous_network_attempts", [])
                result["previous_network_attempts"] = [*history, previous]
            dump_json(metadata, result)
            time.sleep(0.30)
        result = read_json(metadata)
        if url != result["url"]:
            raise ValueError(f"Source URL changed for {path}")
        self.records[name] = result
        if result["status"] != 200:
            return None
        payload = path.read_bytes()
        if sha(payload) != result["sha256"]:
            raise ValueError(f"Source hash changed for {path}")
        return payload


def fetch_submissions(cache, cik):
    name = f"CIK{cik}.json"
    payload = cache.get(f"{DATA_SEC}/submissions/{name}", f"submissions/{name}")
    if payload is None:
        return None, []
    data = json.loads(payload)
    batches = [data["filings"]["recent"]]
    for entry in data["filings"]["files"]:
        if entry["filingTo"] < "1998-01-01" or entry["filingFrom"] > "2026-12-31":
            continue
        part_name = entry["name"]
        part = cache.get(f"{DATA_SEC}/submissions/{part_name}", f"submissions/{part_name}")
        if part is None:
            raise RuntimeError(f"Incomplete filing metadata for {cik}; failed to read {part_name}")
        batches.append(json.loads(part))
    filings = {}
    for batch in batches:
        for index, form in enumerate(batch["form"]):
            if form not in FORMS:
                continue
            fields = {
                "accession": "accessionNumber", "report_date": "reportDate", "filed": "filingDate",
                "acceptance_datetime_as_reported": "acceptanceDateTime", "primary_document": "primaryDocument",
                "is_xbrl": "isXBRL", "is_inline_xbrl": "isInlineXBRL",
            }
            row = {field: batch[key][index] if key in batch else "" for field, key in fields.items()}
            if not row["report_date"] or not "1998-01-01" <= row["report_date"] <= "2025-12-31":
                continue
            row.update(cik=cik, form=form, label=COHORT[cik][0], group=COHORT[cik][1])
            if row["primary_document"]:
                row["primary_url"] = archive_url(cik, row["accession"], row["primary_document"])
            else:
                row["primary_url"] = ""
            filings[row["accession"]] = row
    return data, list(filings.values())


def collect_facts(snapshot):
    groups = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    us_gaap = snapshot.get("facts", {}).get("us-gaap", {})
    for tag in sorted(FLOW | INSTANT):
        for fact in us_gaap.get(tag, {}).get("units", {}).get("USD", []):
            accession, filed, end = (fact.get(key) for key in ("accn", "filed", "end"))
            if fact.get("form") not in FORMS or not all((accession, filed, end)):
                continue
            if not "1998-01-01" <= end <= "2025-12-31" or filed < end or filed > "2026-12-31":
                continue
            start = fact.get("start", "")
            if tag in FLOW:
                if not start or not 330 <= (date.fromisoformat(end) - date.fromisoformat(start)).days + 1 <= 400:
                    continue
            elif start:
                continue
            groups[accession][end][tag].add((start, filed, Decimal(str(fact["val"]))))
    return groups


def unique(cells, tag):
    values = cells.get(tag, ())
    return next(iter(values)) if len(values) == 1 else None


def direct_features(groups, accession, end):
    ends = groups.get(accession, {})
    cells = ends.get(end, {})
    assets = unique(cells, "Assets")
    if assets is None or assets[2] <= 0 or not any(unique(cells, tag) for tag in FLOW):
        return {}
    result = {"annual_assets_reference": (assets, assets)}
    for feature, tag in FEATURE_TAGS.items():
        numerator = unique(cells, tag)
        if numerator:
            result[feature] = (numerator, assets)
    prior = [
        unique(prior_cells, "Assets") for prior_end, prior_cells in ends.items()
        if 330 <= (date.fromisoformat(end) - date.fromisoformat(prior_end)).days <= 400
    ]
    prior = [value for value in prior if value and value[2] > 0]
    if len(prior) == 1:
        result["asset_growth_same_accession"] = (assets, prior[0])
    return result


def write_rows(path, rows):
    frame = pd.DataFrame(rows)
    frame.to_csv(path, index=False, encoding="utf-8")
    return frame


def v1_cases():
    component = read_json(ROOT / "data/release_v1/fundamentals/component_manifest.json")
    if component["canonical_build_id"] != "issuer_layer_v5":
        raise ValueError("Unexpected v1 canonical build")
    inputs = [REGISTER, V1 / "annual_feature_versions.parquet", V1 / "security_numeric_view.parquet"]
    for path in inputs:
        record = next(item for item in component["files"] if item["path"] == path.relative_to(ROOT).as_posix())
        if sha(path.read_bytes()) != record["sha256"]:
            raise ValueError(f"Unexpected v1 component hash for {path}")
    annual = pd.read_parquet(inputs[1])
    signals = pd.read_parquet(inputs[2], columns=["signal_date"])["signal_date"]
    return {
        "sources": len(read_json(REGISTER)),
        "annual_versions": len(annual), "annual_admitted": int(annual["annual_admitted"].sum()),
        "annual_first_filed": str(annual["source_filed"].min()),
        "annual_last_filed": str(annual["source_filed"].max()),
        "first_signal": str(signals.min()), "last_signal": str(signals.max()),
        "distinct_signals": int(signals.nunique()),
    }


def scan_v1_source_register():
    cfo_rows = []
    feature_support = defaultdict(set)
    source_cik_years = defaultdict(set)
    v1_paths = read_json(REGISTER)
    for entry in v1_paths:
        cik = str(entry["cik"]).zfill(10)
        path = ROOT / entry["path"]
        raw = path.read_bytes()
        if sha(raw) != entry["sha256"]:
            raise ValueError(f"CompanyFacts content changed for {cik}")
        snapshot = json.loads(raw)
        if int(snapshot["cik"]) != int(cik):
            raise ValueError(f"Unexpected CIK in {path}")
        groups = collect_facts(snapshot)
        for accession, periods in groups.items():
            for end in periods:
                year = int(end[:4])
                if 2000 <= year <= 2025:
                    source_cik_years[year].add(cik)
                for feature, (numerator, assets) in direct_features(groups, accession, end).items():
                    start, numerator_filed, numerator_value = numerator
                    filed = max(numerator_filed, assets[1])
                    filed_date = date.fromisoformat(filed)
                    lag = (filed_date - date.fromisoformat(end)).days
                    if 2000 <= year <= 2025:
                        feature_support[year, feature, "all_observed_vintages"].add(cik)
                        if lag <= 180:
                            feature_support[year, feature, "filed_within_180_days"].add(cik)
                    if feature == "cfo_to_assets" and filed <= "2026-12-31":
                        cfo_rows.append({
                            "cik": cik, "accession": accession, "period_start": start, "period_end": end,
                            "filed": filed, "available_date": str(filed_date + timedelta(days=AVAILABLE_DAYS)),
                            "filing_lag_days": lag, "cfo_usd": str(numerator_value), "assets_usd": str(assets[2]),
                            "cfo_to_assets": float(numerator_value / assets[2]),
                            "source_sha256": entry["sha256"], "source_path": entry["path"],
                        })
    frame = pd.DataFrame(cfo_rows).sort_values(["cik", "period_end", "filed", "accession"])
    frame.to_parquet(OUT / "companyfacts_cfo_versions.parquet", index=False, compression="zstd")
    yearly = []
    for year in range(2000, 2026):
        for feature in [*FEATURE_TAGS, "annual_assets_reference", "asset_growth_same_accession"]:
            timely = feature_support[year, feature, "filed_within_180_days"]
            all_vintages = feature_support[year, feature, "all_observed_vintages"]
            yearly.append({
                "fiscal_end_year": year, "window": window(year), "feature": feature,
                "locked_companyfacts_files": len(v1_paths), "ciks_with_any_candidate_tag": len(source_cik_years[year]),
                "ciks_with_feature_any_filing_lag": len(all_vintages),
                "ciks_with_feature_filed_within_180_days": len(timely),
            })
    write_rows(OUT / "v1_raw_coverage_by_fiscal_year.csv", yearly)
    return {"source_files_verified": len(v1_paths), "cfo_versions": len(frame), "cfo_distinct_ciks": frame["cik"].nunique()}


def scan_cohort(cache):
    rows = []
    issuers = []
    for cik, (label, group) in COHORT.items():
        file_name = f"CIK{cik}.json"
        submissions, filings = fetch_submissions(cache, cik)
        payload = cache.get(f"{DATA_SEC}/api/xbrl/companyfacts/{file_name}", f"companyfacts/{file_name}")
        raw = json.loads(payload) if payload else {}
        groups = collect_facts(raw)
        issuers.append({
            "cik": cik, "label": label, "group": group,
            "entity_name_submissions": (submissions or {}).get("name", ""),
            "entity_name_companyfacts": raw.get("entityName", ""),
            "submissions_http_status": cache.records[f"submissions/{file_name}"]["status"],
            "companyfacts_http_status": cache.records[f"companyfacts/{file_name}"]["status"],
        })
        for filing in filings:
            features = direct_features(groups, filing["accession"], filing["report_date"])
            as_filed = {
                field: pair for field, pair in features.items() if all(fact[1] == filing["filed"] for fact in pair)
            }
            row = {**filing, "fiscal_end_year": int(filing["report_date"][:4])}
            row["wamu_successor_after_cancellation"] = cik == "0000933136" and filing["report_date"] >= "2012-03-19"
            row.update({f"has_{field}": field in as_filed for field in [*FEATURE_TAGS, "annual_assets_reference", "asset_growth_same_accession"]})
            row["cfo_usd"] = str(as_filed["cfo_to_assets"][0][2]) if "cfo_to_assets" in as_filed else ""
            row["assets_usd"] = str(as_filed["cfo_to_assets"][1][2]) if "cfo_to_assets" in as_filed else ""
            rows.append(row)
    frame = write_rows(OUT / "cohort_annual_accessions.csv", sorted(rows, key=lambda row: (row["cik"], row["report_date"], row["filed"], row["accession"])))
    write_rows(OUT / "cohort_source_status.csv", issuers)
    summary = []
    for first, last in WINDOWS:
        years = frame["fiscal_end_year"].between(first, last)
        for group in ("all_cik_inventory", "excluding_wamu_successor", "continuing", "early_exit", "later_exit"):
            if group == "all_cik_inventory":
                scope = years
            elif group == "excluding_wamu_successor":
                scope = years & ~frame["wamu_successor_after_cancellation"]
            else:
                scope = years & (frame["group"] == group) & ~frame["wamu_successor_after_cancellation"]
            subset = frame[scope]
            ordinary = subset[subset["form"] == "10-K"]
            feature_counts = {column: int(ordinary[column].sum()) for column in ordinary if column.startswith("has_")}
            summary.append({
                "window": f"{first}-{last}", "group": group, "cohort_ciks_with_form_10k": int(ordinary["cik"].nunique()),
                "form_10k_count": len(ordinary), "form_10ka_count": int((subset["form"] == "10-K/A").sum()),
                "form_10k_html_filename_count": int(ordinary["primary_document"].str.lower().str.endswith((".htm", ".html")).sum()),
                "form_10k_txt_filename_count": int(ordinary["primary_document"].str.lower().str.endswith(".txt").sum()),
                "form_10k_flagged_xbrl": int((ordinary["is_xbrl"].astype(str) == "1").sum()),
                "form_10k_filed_by_2025_end": int((ordinary["filed"] <= "2025-12-31").sum()),
                **feature_counts,
            })
    write_rows(OUT / "cohort_window_coverage.csv", summary)
    return {row["accession"]: row for row in rows}


def verify_text_lines(payload, values):
    lines = payload.decode("utf-8", errors="replace").splitlines()
    for locator, value in values:
        expression = re.compile(locator, re.IGNORECASE)
        hits = [line.strip() for line in lines if expression.match(line)]
        if len(hits) != 1:
            raise ValueError((locator, hits))
        first_value = expression.match(hits[0]).group(1)
        if int(first_value.replace(",", "")) != value:
            raise ValueError((locator, value, hits))
    return True


def example_rows(cache, filings):
    definitions = read_json(OUT / "document_observations.json")
    results = []
    for entry in definitions:
        filing = filings[entry["accession"]]
        if filing["primary_url"] != entry["url"] or filing["report_date"] != entry["period_end"]:
            raise ValueError(f"SEC metadata mismatch: {entry['accession']}")
        archive = cache.get(entry["url"], f"filings/{entry['accession']}_{filing['primary_document']}")
        if entry["check"] == "local_text_and_public_primary":
            if archive is None:
                raise ValueError(f"Missing primary text: {entry['accession']}")
            verify_text_lines(archive, [(entry["assets_regex"], entry["assets_usd_millions"]), (entry["cfo_regex"], entry["cfo_usd_millions"])])
        if entry["check"] == "companyfacts_and_public_primary":
            if (int(filing["cfo_usd"]), int(filing["assets_usd"])) != (
                1000000 * entry["cfo_usd_millions"], 1000000 * entry["assets_usd_millions"]
            ):
                raise ValueError(f"CompanyFacts disagrees with primary report: {entry['accession']}")
        filed = date.fromisoformat(filing["filed"])
        period_end = date.fromisoformat(filing["report_date"])
        eligibility_day = filed + timedelta(days=AVAILABLE_DAYS)
        age_on_eligibility = (eligibility_day - period_end).days
        if not period_end <= filed < eligibility_day or age_on_eligibility > PRIOR_AGE_DAYS:
            raise ValueError(f"Unexpected dates for {entry['accession']}")
        results.append({
            "cik": filing["cik"], "label": filing["label"], "accession": entry["accession"],
            "period_end": entry["period_end"], "filed": str(filed), "earliest_available_date": str(eligibility_day),
            "period_age_at_availability_days": age_on_eligibility,
            "assets_usd_millions": entry["assets_usd_millions"], "cfo_usd_millions": entry["cfo_usd_millions"],
            "cfo_to_assets": entry["cfo_usd_millions"] / entry["assets_usd_millions"],
            "source_url": entry["url"], "verification": entry["check"], "archive_bytes_saved": archive is not None,
            "archive_sha256": sha(archive) if archive else "",
            "companyfacts_exact_report_cfo_to_assets": filing["has_cfo_to_assets"],
            "caveat": entry["caveat"],
        })
    write_rows(OUT / "verified_examples.csv", results)
    return len(results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch only files for which a local receipt is missing.")
    parser.add_argument("--user-agent", default="VKRPortfolioResearch/0.1 (public academic dataset audit)", help="Declared SEC User-Agent for fetch mode.")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    cache = SourceCache(args.fetch, args.user_agent)
    findings = {"v1_locked_release": v1_cases()}
    filings = scan_cohort(cache)
    findings["verified_document_examples"] = example_rows(cache, filings)
    findings["v1_locked_raw_extension"] = scan_v1_source_register()
    findings["cohort_ciks"] = len(COHORT)
    findings["cohort_annual_accessions_1998_2025"] = len(filings)
    findings["source_receipts"] = len(cache.records)
    findings["models_fitted"] = 0
    dump_json(OUT / "source_receipts.json", cache.records)
    dump_json(OUT / "summary.json", findings)
    print(json.dumps(findings, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
