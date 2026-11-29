"""Verify the exact duration contexts of the published S03 Companyfacts keys."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path

from tools.repro import audit_s03_sec_quarters as sec
from tools.repro.audit_s03_sec_bridge import KEYS, REPO
from tools.repro.audit_s03_sec_mirror import cohort


TAGS = {"cfo": sec.CFO_TAG, "assets": sec.ASSETS_TAG}


def expected_rows():
    for path, digest in sec.REPO_HASHES.items():
        assert sec.sha(REPO / path) == digest
    table = cohort()
    assert table["_merge"].eq("both").all()
    return table.to_dict("records")


def source_document(cik, cases, collected):
    path = (REPO / cases[0]["source_path"]).resolve()
    assert path.is_relative_to(REPO)
    assert {row["source_path"] for row in cases} == {cases[0]["source_path"]}
    expected = {row["source_sha256"] for row in cases}
    if path.is_file():
        raw = path.read_bytes()
        digest = sha256(raw).hexdigest()
        if expected == {digest}:
            return raw, "original_sha256_match", digest
    live = collected / f"CIK{cik}.json"
    if live.is_file():
        raw = live.read_bytes()
        digest = sha256(raw).hexdigest()
        kind = "original_sha256_match" if expected == {digest} else "current_sec_snapshot"
        return raw, kind, digest
    return None, "missing", None


def relevant_facts(raw, cik, cases):
    document = json.loads(raw, parse_float=Decimal)
    assert int(document["cik"]) == int(cik)
    wanted = {(row["accession"], row["period_end"], row["filed"]) for row in cases}
    concepts = document.get("facts", {}).get("us-gaap", {})
    facts = {kind: defaultdict(list) for kind in TAGS}
    for kind, concept in TAGS.items():
        for fact in concepts.get(concept, {}).get("units", {}).get("USD", []):
            key = (fact.get("accn"), fact.get("end"), fact.get("filed"))
            if key in wanted and fact.get("val") is not None:
                facts[kind][key].append({
                    "start": fact.get("start"), "value_usd": str(fact["val"]), "form": fact.get("form"),
                })
    return facts


def make_projection(rows, collected, receipts):
    by_cik = defaultdict(list)
    for row in rows:
        by_cik[row["cik"]].append(row)
    sources, projection = {}, []
    for cik, cases in sorted(by_cik.items()):
        raw, kind, digest = source_document(cik, cases, collected)
        if cik in receipts:
            receipt = receipts[cik]
            assert raw is not None and len(raw) == receipt["bytes"] and digest == receipt["sha256"], cik
        facts = relevant_facts(raw, cik, cases) if raw is not None else {}
        sources[cik] = {"source": kind, "sha256": digest}
        for row in cases:
            context = (row["accession"], row["period_end"], row["filed"])
            projection.append({
                **{key: row[key] for key in KEYS},
                "filed": row["filed"],
                **{name: facts.get(name, {}).get(context, []) for name in TAGS},
            })
    return {"sources": sources, "rows": projection}


def read_receipts(path):
    acquisition = json.loads(gzip.decompress(path.read_bytes()))
    records = acquisition["records"]
    assert acquisition["counts"]["pending"] == 0
    assert len(records) == acquisition["planned_missing_ciks"] == len({row["cik"] for row in records})
    good = {row["cik"]: row for row in records if row["status"] == "ok"}
    assert len(good) == acquisition["counts"]["ok"]
    for cik, row in good.items():
        assert row["body_cik"] == cik and row["http_status"] == 200
        assert row["url"] == f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
    return good


def compare_values(candidates, expected):
    values = {Decimal(value) for value in candidates}
    if not values:
        return "missing_exact_context"
    if len(values) != 1:
        return "ambiguous_context"
    return "match" if Decimal(str(expected)) in values else "value_mismatch"


def audit(rows, projection):
    projected = {tuple(row[key] for key in KEYS): row for row in projection["rows"]}
    assert len(projected) == len(projection["rows"]) == len(rows)
    results = []
    for row in rows:
        key = tuple(row[column] for column in KEYS)
        actual = projected[key]
        source = projection["sources"][row["cik"]]
        assert actual["filed"] == row["filed"]
        if source["source"] == "original_sha256_match":
            assert source["sha256"] == row["source_sha256"]
        if source["source"] == "missing":
            cfo = assets = "source_unavailable"
        else:
            cfo = compare_values(
                [fact["value_usd"] for fact in actual["cfo"] if fact["start"] == row["period_start"]],
                row["cfo_usd"],
            )
            assets = compare_values([fact["value_usd"] for fact in actual["assets"]], row["assets_usd"])
        results.append({
            **dict(zip(KEYS, key)), "filed": row["filed"], "period_start": row["period_start"],
            "bridge_occurrences": row["provenance_rows"], "source": source["source"],
            "cfo_status": cfo, "assets_status": assets,
            "pair_status": "match" if cfo == assets == "match" else "not_matched",
        })
    return results


def run(collected, retained, receipt_path, output):
    rows = expected_rows()
    receipts = read_receipts(receipt_path)
    output.mkdir()
    if collected is not None:
        projection = make_projection(rows, collected, receipts)
        retained = output / "context_projection.json.gz"
        retained.write_bytes(gzip.compress(json.dumps(projection, ensure_ascii=False).encode(), mtime=0))
    else:
        projection = json.loads(gzip.decompress(retained.read_bytes()))
    assert set(projection["sources"]) == {row["cik"] for row in rows}
    for cik, source in projection["sources"].items():
        if cik in receipts:
            assert source["sha256"] == receipts[cik]["sha256"], cik
        else:
            assert source["source"] in {"original_sha256_match", "missing"}, cik
    results = audit(rows, projection)
    matched = [row for row in results if row["pair_status"] == "match"]
    exceptions = [row for row in results if row["pair_status"] != "match"]
    matched_uses = Counter()
    for row in matched:
        matched_uses[row["source"]] += row["bridge_occurrences"]
    summary = {
        "reference_commit": "4a9d885f98dc99bca90c4c9cb6c941da21fd69b1",
        "repository_inputs_sha256": sec.REPO_HASHES,
        "projection_sha256": sec.sha(retained),
        "acquisition_sha256": sec.sha(receipt_path),
        "bridge_keys": len(results),
        "bridge_occurrences": sum(row["bridge_occurrences"] for row in results),
        "exact_pair_keys": len(matched),
        "exact_pair_bridge_occurrences": sum(row["bridge_occurrences"] for row in matched),
        "exact_pair_keys_by_source": dict(Counter(row["source"] for row in matched)),
        "exact_pair_bridge_occurrences_by_source": dict(matched_uses),
        "source_documents": dict(Counter(item["source"] for item in projection["sources"].values())),
        "cfo_status_counts": dict(Counter(row["cfo_status"] for row in results)),
        "assets_status_counts": dict(Counter(row["assets_status"] for row in results)),
        "unconfirmed_pair_keys": len(exceptions),
        "reserved_outcomes_read": False,
    }
    for name, data in (("summary.json", summary), ("exceptions.json", exceptions)):
        (output / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--collected", type=Path)
    source.add_argument("--projection", type=Path)
    parser.add_argument("--acquisition", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.collected, args.projection, args.acquisition, args.output)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
