"""Independent offline verification of Dec 3 and 4 CTA marks; Python standard library only."""
import argparse
import csv
import gzip
import hashlib
import io
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from pathlib import Path


HEADER = ("Msg Cat/Type,TransTime,SeqNum,Symbol,instrumentType,partiId,prevClosePriceDate,"
          "lastClosePrice,highPrice,lowPrice,openPrice,totalVolume,shortSaleRestrictionInd,"
          "primaryListingMarketPartiId,financialStausInd,numberOfParticipants").split(",")
C, P = "FractionalConsolidatedEODSummary", "FractionalParticipantEODSummary"
BODY_SHA = {
    "02": "7be87b898dff9829b0ded37607fd627f6a96c87d9e4e415938dc5963ac3040a3",
    "03": "470e410b22e72a0cde73518bb2893646104e2c587123cbedb40f43986da38799",
    "04": "c4cc53358931b1f41d6b0dcd046ae3a61141a36be81123a94b14cb30521d1e79",
}
PREVIOUS = "7285a48b28e630b7375f3d84b4e8002575706f730bf3c13692d7cc11e4c25e9c"
FROZEN = "f1654b228ce95a56804425b1a558de192dad6ffee363bb8e9163e2370469ffe8"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def datestamp(day):
    return "2026-12-" + day


def cash(text):
    return Decimal(text or "0")


def decode_body(body, day, tickers):
    latest = {}
    kinds = Counter()
    lines = io.StringIO(body.decode("ascii"), newline="")
    banner = lines.readline().strip()
    date = datetime.strptime(banner, "%a %b %d %H:%M:%S EDT %Y prod")
    assert date.strftime("%Y-%m-%d") == datestamp(day) and date.strftime("%a") == banner[:3]
    reader = csv.reader(lines, strict=True)
    assert next(reader) == HEADER
    col = {field: i for i, field in enumerate(HEADER)}
    trailer = None
    count = 0
    for row in reader:
        source_line = 1 + reader.line_num
        assert trailer is None, "Body continues after the message-count footer"
        if len(row) == 1:
            trailer = re.fullmatch(r"total ([0-9]+)", row[0])
            assert trailer and int(trailer.group(1)) == count and source_line == count + 3
            continue
        assert len(row) == len(HEADER) + 1
        kind, symbol = row[col["Msg Cat/Type"]], row[col["Symbol"]]
        assert kind in (C, P)
        kinds[kind] += 1
        count += 1
        if symbol not in tickers or row[col["instrumentType"]] != "Equity":
            continue
        hhmmss, frac = row[col["TransTime"]].lstrip("_").split(".")
        # Identical textual times differing only in precision represent the same instant.
        key = (hhmmss, int(frac.ljust(9, "0")), int(row[col["SeqNum"]].lstrip("_")), source_line)
        venue = row[col["partiId"]] if kind == P else None
        field = (symbol, venue)
        if field not in latest or key > latest[field][0]:
            latest[field] = key, row, source_line
    assert trailer and count == sum(kinds.values())

    def quote(record):
        if record is None:
            return None
        _, row, line = record
        if row[col["prevClosePriceDate"]].strip("_ ") or cash(row[col["lastClosePrice"]]) <= 0 or cash(row[col["totalVolume"]]) <= 0:
            return None
        return dict(price_usd=row[col["lastClosePrice"]], open_usd=row[col["openPrice"]], volume=row[col["totalVolume"]],
                    source_line=line, time=row[col["TransTime"]], sequence=int(row[col["SeqNum"]].lstrip("_")))

    result = {}
    for symbol in sorted(tickers):
        consolidated = latest.get((symbol, None))
        venue = consolidated[1][col["primaryListingMarketPartiId"]] if consolidated else ""
        primary = quote(latest.get((symbol, venue))) if venue else None
        consolidated = quote(consolidated)
        result[symbol] = {"venue": venue if primary or consolidated else None,
                          "primary": primary, "consolidated": consolidated}
    return result, {"banner": banner, "message_counts": dict(sorted(kinds.items())),
                    "messages": count, "footer": trailer.group(0)}


def capture_info(folder, evidence, day, body, facts):
    stem = "CTA.Summary.EODSUM.202612" + day + ".csv"
    data = json.loads((folder / (stem + ".json")).read_text())
    assert data["day"] == datestamp(day) and data["url"] == "https://ftp.nyse.com/cts_summary_files/" + stem
    assert data["file_bytes"] == len(body) and data["body_sha256"] == sha(body) == BODY_SHA[day]
    assert data["messages"] == facts["messages"] and data["date_banner"] == facts["banner"]
    assert data["http_statuses"] == [206]
    capture = datetime.fromisoformat(data["archived_at_utc"])
    modified = parsedate_to_datetime(data["last_modified"])
    assert modified <= capture and capture.utcoffset() == timezone.utc.utcoffset(capture)
    expected = 0
    for first, last in data["response_ranges"]:
        assert first == expected and first <= last < len(body)
        expected = last + 1
    assert expected == len(body)
    result = {name:data[name] for name in ("url", "body_sha256", "file_bytes", "archived_at_utc", "last_modified", "etag")}
    result["contiguous_http_206_ranges"] = len(data["response_ranges"])
    if evidence:
        hdr = (evidence / (day + ".first.headers")).read_text().splitlines()
        assert hdr[0].split()[1] == "206"
        headers = dict(x.split(": ", 1) for x in hdr[1:] if ": " in x)
        prefix = (evidence / (day + ".first")).read_bytes()
        assert len(prefix) == int(headers["Content-Length"]) and body.startswith(prefix) and len(prefix) > 0
        assert headers["Content-Range"] == f"bytes 0-{len(prefix)-1}/{len(body)}"
        assert headers["ETag"] == data["etag"] and headers["Last-Modified"] == data["last_modified"]
        result["separately_captured_prefix_bytes"] = len(prefix)
        result["separately_captured_prefix_sha256"] = sha(prefix)
    return result


def parse_baseline(file, symbols):
    body = file.read_bytes()
    assert sha(body) == PREVIOUS
    rows = {r["symbol"]:r for r in csv.DictReader(io.StringIO(body.decode()))}
    assert set(rows) == symbols and len(rows) == 478
    return rows


def check_baseline(rows, marks, spy_source):
    checks = 0
    for sym, r in rows.items():
        mark = marks[sym]
        assert (mark["venue"] or "") == r["1202_cta_primary_market"]
        for typ in ("primary", "consolidated"):
            q = mark[typ] or {}
            assert bool(q) == bool(r["1202_cta_" + typ + "_close_usd"])
            assert cash(q.get("price_usd")) == cash(r["1202_cta_" + typ + "_close_usd"])
            assert str(q.get("source_line", "")) == r["1202_cta_" + typ + "_source_line"]
        assert cash((mark["primary"] or {}).get("volume")) == cash(r["1202_cta_primary_volume"])
        checks += 6
    spy = json.loads(spy_source.read_text())["spy"]["date_2026_12_02"]
    assert marks["SPY"]["venue"] == spy["primary_listing_market"] == "ARCA"
    for typ in ("primary", "consolidated"):
        q = marks["SPY"][typ]
        assert cash(q["price_usd"]) == Decimal(str(spy[typ + "_close_usd"]))
        assert (q["source_line"], q["time"]) == (spy[typ + "_source_line"], spy[typ + "_time"])
    return checks


def compare_table(folder, quotes, receipt):
    table = (folder / "marks.csv").read_bytes()
    proposed_bytes = (folder / "result.json").read_bytes()
    assert sha(proposed_bytes) == "a69090728bac99167a7276bbb2d3f70b90717b0da8e535048138a78e778d7a1f"
    proposed = json.loads(proposed_bytes)
    assert sha(table) == proposed["marks_csv_sha256"]
    records = list(csv.DictReader(io.StringIO(table.decode())))
    keys = {(r["date"], r["symbol"]) for r in records}
    assert len(keys) == len(records) and keys == set(quotes)
    expected_columns = {"date", "symbol", "cta_primary_market", "primary_open_usd", "primary_close_usd",
                        "cta_consolidated_close_usd", "primary_source_line", "consolidated_source_line",
                        "primary_shares", "primary_trans_time"}
    assert set(records[0]) == expected_columns
    for row in records:
        mark = quotes[row["date"], row["symbol"]]
        assert row["cta_primary_market"] == mark["venue"]
        primary, consolidated = mark["primary"], mark["consolidated"]
        assert row["primary_trans_time"] == primary["time"]
        assert (row["primary_source_line"], row["consolidated_source_line"]) == (str(primary["source_line"]), str(consolidated["source_line"]))
        for csv_field, value in (("primary_open_usd",primary["open_usd"]), ("primary_close_usd",primary["price_usd"]),
                                 ("cta_consolidated_close_usd",consolidated["price_usd"]), ("primary_shares",primary["volume"])):
            assert Decimal(row[csv_field]) == Decimal(value)
    for day, facts in receipt["dates"].items():
        if day == "2026-12-02":
            continue
        new = proposed["new_sessions"][day]
        source = new["source"]
        assert source["date"] == day and source["status"] == "verified"
        for left, right in (("source_messages","messages"), ("primary","primary"), ("neither_positive","no_current_primary_or_consolidated"),
                            ("source_date_banner","banner"), ("source_last_modified","last_modified"), ("source_archived_at_utc","archived_at_utc"),
                            ("body_sha256","body_sha256")):
            assert source[left] == facts[right]
        prev = f"{int(day[-2:])-1:02d}"
        change = facts["primary_change_from_dec" + prev]
        assert new["primary_symbols_added"] == change["added"] and new["primary_symbols_missing_vs_previous"] == change["lost"]
        assert new["primary_by_market"] == facts["primary_by_venue"]
        assert new["consolidated_only_symbols"] == facts["consolidated_only"] and source["consolidated_without_primary"] == len(facts["consolidated_only"])
        spy = facts["spy_outside_cohort"]
        a, c = Decimal(spy["primary"]["price_usd"]), Decimal(spy["consolidated"]["price_usd"])
        old = Decimal(receipt["dates"][datestamp(prev)]["spy_outside_cohort"]["primary"]["price_usd"])
        assert (Decimal(new["spy_arca_close_usd"]), Decimal(new["spy_consolidated_close_usd"])) == (a, c)
        assert (Decimal(new["spy_close_difference_usd"]), Decimal(new["spy_arca_close_change_usd"])) == (a - c, a - old)
    for key, value in receipt["cumulative"].items():
        assert proposed[key] == value
    assert (proposed["before"], proposed["through"], proposed["symbols"]) == ("2026-12-02", "2026-12-04", 478)
    return {"result_sha256":sha(proposed_bytes), "marks_sha256":sha(table), "data_rows":len(records), "columns_per_row":len(expected_columns)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", required=True, type=Path)
    p.add_argument("--raw", required=True, type=Path)
    p.add_argument("--prefix-evidence", type=Path)
    p.add_argument("--receipt", required=True, type=Path)
    p.add_argument("--marks", required=True, type=Path)
    p.add_argument("--compare", type=Path, help="Optional directory containing the proposed result.json and marks.csv")
    args = p.parse_args()
    market = args.repo / "research/algorithm_growth/annual_market_marks"
    targets_body = (market / "cta_result.json").read_bytes()
    assert sha(targets_body) == FROZEN
    baseline = json.loads(targets_body)
    symbols = baseline["target_symbols"]
    cohort = set(symbols)
    assert len(cohort) == len(symbols) == 478 and "SPY" not in cohort
    rows = parse_baseline(market / "dec03_annual_cohort/cohort.csv", cohort)
    receipt = {"schema":1, "cohort_size":len(cohort), "frozen_target_source_sha256":FROZEN,
               "dec02_cohort_csv_sha256":PREVIOUS, "dates":{},
               "scope":"Official CTA closing marks for a frozen 478-symbol cohort. SPY is separate. No inference about fills, executability or the cause of missing marks."}
    coverage, quotes = {}, {}
    with args.marks.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["date", "symbol", "universe", "primary_listing_market", "primary_open_usd", "primary_time", "primary_usd", "primary_volume", "primary_source_line", "consolidated_usd", "consolidated_volume", "consolidated_source_line"])
        for day in ("02", "03", "04"):
            folder = market / "dec03_cta_reconciliation/raw" if day == "02" else args.raw
            archive = folder / ("CTA.Summary.EODSUM.202612" + day + ".csv.gz")
            raw = gzip.decompress(archive.read_bytes())
            assert sha(raw) == BODY_SHA[day]
            marks, meta = decode_body(raw, day, cohort | {"SPY"})
            if day == "02":
                meta.update({"body_sha256": sha(raw), "file_bytes": len(raw)})
                receipt["dec02_frozen_table_fields_verified"] = check_baseline(rows, marks, market / "dec03_cta_reconciliation/result.json")
            else:
                meta.update(capture_info(folder, args.prefix_evidence, day, raw, meta))
            primary = {s for s in cohort if marks[s]["primary"]}
            consolidated = {s for s in cohort if marks[s]["consolidated"]}
            coverage[day] = primary
            meta.update({"primary":len(primary), "consolidated":len(consolidated), "consolidated_only":sorted(consolidated-primary),
                         "no_current_primary_or_consolidated":len(cohort-primary-consolidated),
                         "primary_by_venue": dict(sorted(Counter(marks[s]["venue"] for s in primary).items())),
                         "non_nyse_primary_symbols":{s:marks[s]["venue"] for s in sorted(primary) if marks[s]["venue"]!="NYSE"},
                         "spy_outside_cohort":marks["SPY"]})
            if day != "02":
                for prev in sorted(set(("02", f"{int(day)-1:02d}"))):
                    meta["primary_change_from_dec" + prev] = {"added":sorted(primary-coverage[prev]), "lost":sorted(coverage[prev]-primary)}
            receipt["dates"][datestamp(day)] = meta
            for sym, q in sorted(marks.items()):
                values = [datestamp(day), sym, "benchmark" if sym == "SPY" else "cohort", q["venue"] or ""]
                values.extend((q["primary"] or {}).get(k, "") for k in ("open_usd", "time"))
                if day != "02" and sym in cohort and (q["primary"] or q["consolidated"]):
                    quotes[datestamp(day), sym] = q
                for typ in ("primary", "consolidated"):
                    values.extend((q[typ] or {}).get(k, "") for k in ("price_usd", "volume", "source_line"))
                w.writerow(values)
    receipt["marks_csv_sha256"] = sha(args.marks.read_bytes())
    during_baseline = baseline["daily_source_observations"]
    dates = [r["date"] for r in during_baseline]
    assert dates == sorted(set(dates)) and len(dates) == baseline["calendar_sessions"]
    assert dates[0] == baseline["opening_mark_session"] and dates[-1] == baseline["as_of_session"]
    original = sum(row["primary"] for row in during_baseline)
    assert original == baseline["primary_rows"] == sum(baseline["primary_rows_by_market"].values())
    markets = Counter(baseline["primary_rows_by_market"])
    for day, facts in receipt["dates"].items():
        # All three extension sessions are consecutive calendar days after the prior data.
        assert (datetime.fromisoformat(day)-datetime.fromisoformat(dates[-1])) == timedelta(days=1)
        dates.append(day)
        markets.update(facts["primary_by_venue"])
    base_as_of_dec02 = original + len(coverage["02"])
    added = len(coverage["03"]) + len(coverage["04"])
    assert base_as_of_dec02 + added == sum(markets.values())
    receipt["cumulative"] = {"baseline_primary_rows":base_as_of_dec02, "new_primary_rows":added,
                             "primary_rows_total":sum(markets.values()), "primary_rows_by_market":dict(sorted(markets.items())),
                             "sessions_with_opening_mark":len(dates), "completed_transitions":len(dates)-1,
                             "target_transitions":baseline["target_transitions"]}
    if args.compare:
        receipt["primary_submission_crosscheck"] = compare_table(args.compare, quotes, receipt)
    args.receipt.write_text(json.dumps(receipt, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
