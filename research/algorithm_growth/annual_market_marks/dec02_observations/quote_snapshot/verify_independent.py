"""Reconcile the frozen Nasdaq capture with prior prices and its published diagnostic."""
import argparse
import csv
import json
from collections import Counter
from datetime import datetime
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
QUOTE_FIELDS = {
    "percentage_change": "percentageChange", "delta_indicator": "deltaIndicator",
    "is_real_time": "isRealTime", "currency": "currency", "bid_price": "bidPrice",
    "ask_price": "askPrice", "bid_size": "bidSize", "ask_size": "askSize", "volume": "volume",
}


def digest(raw):
    return sha256(raw).hexdigest()


def read_csv(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def price(text):
    return Q(text.replace("$", "").replace(",", ""))


def sign(x):
    return "down" if x < 0 else "up" if x > 0 else "tie"


def refs(protocol):
    file = ROOT.parents[1] / "dec01_prices.csv"
    assert digest(file.read_bytes()) == protocol["inputs"]["dec01_prices_sha256"]
    rows = read_csv(file)
    refs = {r["ticker"]: r["returned_nocp_usd"] for r in rows}
    assert len(refs) == len(rows) == 149 and all(r["date"] == "2026-12-01" for r in rows)
    daily_path = ROOT.parent / "after_0110.json"
    assert digest(daily_path.read_bytes()) == protocol["inputs"]["after_0110_sha256"]
    dash = next(r for r in json.loads(daily_path.read_bytes())["responses"] if r["name"] == "dash_historical")
    assert dash["last_row"]["date"] == "12/01/2026" and "DASH" not in refs
    refs["DASH"] = dash["last_row"]["close"].lstrip("$")
    assert digest("".join(k + "\n" for k in refs).encode()) == protocol["roster"]["ordered_symbols_sha256"]
    assert digest("".join(f"{k},{v}\n" for k,v in refs.items()).encode()) == protocol["roster"]["canonical_symbol_price_sha256"]
    return refs


def main(archive):
    protocol = json.loads((ROOT / "protocol.json").read_bytes())
    summary = json.loads((ROOT / "results.json").read_bytes())
    archive_hash = digest(archive.read_bytes())
    assert archive_hash == summary["scratch_zip_sha256"]
    roster = refs(protocol)
    csv_rows = read_csv(ROOT / "results.csv")
    assert list(roster) == [r["symbol"] for r in csv_rows] and len(roster) == 150
    assert summary["roster_count"] == summary["attempted_count"] == summary["valid_count"] == len(roster)
    assert summary["invalid_count"] == 0 and summary["capture_state"] == "completed"

    signs = Counter()
    changed = []
    tied = []
    prior_mismatches = {}
    primary_times = Counter()
    primary_change_present = 0
    secondary_rt = 0
    subcent = 0
    intervals = {}
    with ZipFile(archive) as z:
        names = z.namelist()
        assert z.testzip() is None and len(set(names)) == len(names) == 151
        assert set(names) == {"receipt.json"} | {f"raw/{s}.json" for s in roster}
        receipt = json.loads(z.read("receipt.json"))
        assert digest((ROOT / "protocol.json").read_bytes()) == receipt["protocol_sha256"] == summary["protocol_sha256"]
        records = receipt["records"]
        assert records == summary["request_records"] and set(records) == set(roster) == set(summary["raw_body_sha256_by_symbol"])
        for row in csv_rows:
            sym = row["symbol"]
            rec = records[sym]
            assert rec["symbol"] == sym and rec["request_url"] == f"https://api.nasdaq.com/api/quote/{sym}/info?assetclass=stocks"
            assert rec["http_status"] == 200 and rec["error"] is None
            member = f"raw/{sym}.json"
            raw = z.read(member)
            assert rec["body_path"] == member and rec["body_bytes"] == len(raw) == int(row["raw_bytes"])
            assert digest(raw) == rec["body_sha256"] == summary["raw_body_sha256_by_symbol"][sym] == row["raw_sha256"]
            start, end = [datetime.fromisoformat(rec[k].replace("Z", "+00:00")) for k in ("requested_at_utc", "completed_at_utc")]
            assert start <= end and end <= datetime.fromisoformat(protocol["capture_cutoff_utc"].replace("Z", "+00:00"))
            intervals[sym] = (start, end)
            assert row["requested_at_utc"] == rec["requested_at_utc"] and row["completed_at_utc"] == rec["completed_at_utc"]
            assert row["content_type"] == rec["response_headers"]["content-type"] and row["server_date"] == rec["response_headers"]["date"]

            obj = json.loads(raw)
            data = obj["data"]
            regular = data["secondaryData"]
            after = data["primaryData"]
            assert obj["status"]["rCode"] == int(row["rCode"]) == int(row["http_status"]) == 200
            assert data["symbol"] == sym and data["assetClass"] == "STOCKS" and data["marketStatus"] == "After-Hours"
            assert all(row[k] == data[k] for k in ("assetClass", "marketStatus", "exchange", "stockType", "companyName"))
            assert row["is_valid"] == "True" and row["invalid_reasons"] == ""
            for target, block in (("primary", after), ("secondary", regular)):
                for column, key in QUOTE_FIELDS.items():
                    val = block[key]
                    assert row[f"{target}_{column}"] == ("" if val is None else str(val))
            assert rec["fields_at"] == {k: sorted(v) for k,v in (("top_level", obj), ("data", data), ("primaryData", after), ("secondaryData", regular))}
            assert regular["currency"] is None and after["currency"] is None
            assert regular["lastTradeTimestamp"] == row["secondary_timestamp"] == "Closed at Dec 2, 2026 4:00 PM ET"
            assert after["lastTradeTimestamp"] == row["primary_last_trade_timestamp"]
            quote_minute = datetime.strptime(after["lastTradeTimestamp"], "%b %d, %Y %I:%M %p ET").replace(tzinfo=ZoneInfo("America/New_York"))
            assert quote_minute.date().isoformat() == "2026-12-02" and quote_minute.hour == 17 and quote_minute <= end
            primary_times[quote_minute.strftime("%H:%M")] += 1
            secondary_rt += int(regular["isRealTime"])
            assert after["isRealTime"] is True
            assert row["reference_date"] == "2026-12-01"
            assert row["reference_source"] == ("Nasdaq DASH historical daily" if sym == "DASH" else "Nasdaq NOCP")
            prior = Q(roster[sym])
            assert prior == Q(row["official_previous_close_usd"]) > 0
            c, p, change = price(regular["lastSalePrice"]), price(after["lastSalePrice"]), price(regular["netChange"])
            implied = c - change
            assert c == Q(row["secondary_close_usd"]) > 0 and implied == Q(row["implied_previous_close_usd"]) > 0
            assert change == Q(row["secondary_net_change_usd"]) and p > 0
            assert after["lastSalePrice"] == row["primary_last_sale_price"] and after["netChange"] == row["primary_net_change"]
            subcent += (p * 100).denominator > 1
            if after["netChange"]:
                assert price(after["netChange"]) == p - c
                primary_change_present += 1
            else:
                assert p == c
            d = implied - prior
            relative = abs(d) * 10000 / prior
            assert d == Q(row["implied_minus_official_usd"]) and abs(d) == Q(row["absolute_difference_usd"])
            assert relative == Q(row["relative_difference_bps_exact"])
            if d:
                prior_mismatches[sym] = (implied, prior, d, relative)
            before, afterhours = sign(c - prior), sign(p - prior)
            assert (before, afterhours) == (row["secondary_direction_vs_dec01"], row["primary_direction_vs_dec01"])
            signs[f"{before}_to_{afterhours}"] += 1
            assert (row["direction_changed_by_primary_substitution"] == "True") == (before != afterhours)
            if before != afterhours:
                changed.append(sym)
            if before == afterhours == "tie":
                tied.append(sym)

    events = sorted((t, d) for a,b in intervals.values() for t,d in ((a, 1), (b, -1)))
    active = peak = 0
    for _, delta in events:
        active += delta
        peak = max(active, peak)
    assert peak <= 4 and active == 0
    pilot = protocol["roster"]["pilot_symbols"]
    assert max(intervals[s][1] for s in pilot) <= min(intervals[s][0] for s in roster if s not in pilot)
    comp = summary["reference_comparison"]
    assert comp["valid_pairs_compared"] == comp["pairs_with_parseable_inferred_previous_close"] == 150
    assert comp["exact_mismatch_count"] == len(prior_mismatches) == 5
    reported = {r["symbol"]: tuple(Q(r[k]) for k in ("implied_previous_close_usd", "official_previous_close_usd", "difference_usd",
                                                     "relative_difference_bps_exact")) for r in comp["mismatches"]}
    assert reported == prior_mismatches
    worst_abs = max(prior_mismatches, key=lambda s: abs(prior_mismatches[s][2]))
    worst_rel = max(prior_mismatches, key=lambda s: prior_mismatches[s][3])
    assert comp["maximum_absolute_difference"]["symbol"] == worst_abs
    assert Q(comp["maximum_absolute_difference"]["difference_usd"]) == abs(prior_mismatches[worst_abs][2])
    assert comp["maximum_relative_difference_bps"]["symbol"] == worst_rel
    assert Q(comp["maximum_relative_difference_bps"]["relative_difference_bps_exact"]) == prior_mismatches[worst_rel][3]
    diag = summary["primary_afterhours_sign_diagnostic"]
    assert diag["transition_counts_secondary_to_primary"] == dict(signs) and sum(signs.values()) == diag["comparable_valid_pairs"]
    assert len(changed) == diag["sign_changes"] == 13
    assert len(tied) == diag["primary_ties"] == diag["secondary_ties"] == diag["ties_both"] == 1
    print("verified_bodies 150 prior_NOCP 149 prior_Nasdaq_historical_daily 1 symbol DASH dates 2026-12-01 to 2026-12-02")
    print("request_span_UTC", events[0][0].isoformat(), events[-1][0].isoformat(), "peak_concurrent", peak)
    print("secondary_timestamp_ET 2026-12-02_16:00 primary_timestamp_ET_counts", dict(sorted(primary_times.items())))
    print("secondary_isRealTime_true", secondary_rt, "primary_and_secondary_null_currency", len(roster))
    print("primary_netChange_matches_afterhours_minus_regular_when_present", primary_change_present,
          "empty_with_equal_prices", len(roster) - primary_change_present, "afterhours_subcent_prices", subcent)
    for sym, (_, _, d, relative) in prior_mismatches.items():
        print("implied_minus_prior_USD", sym, str(d), "absolute_relative_bps", str(relative))
    print("secondary_to_primary_sign_transition_counts", dict(sorted(signs.items())))
    print("changed_symbols", " ".join(changed), "ties_both", *tied)
    print("archive_sha256", archive_hash)
    for name in ("protocol.json", "results.json", "results.csv"):
        print(name + "_sha256", digest((ROOT / name).read_bytes()))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O to enable verification")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    main(parser.parse_args().archive)
