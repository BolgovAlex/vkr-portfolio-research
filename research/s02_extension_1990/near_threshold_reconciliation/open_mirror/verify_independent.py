"""Verify the frozen sample with an exchange calendar, raw HTTP bodies and a separate CRSP reader."""

import argparse
import csv
from decimal import Decimal
from fractions import Fraction as F
import hashlib
from io import StringIO
import json
from pathlib import Path
from zipfile import ZipFile

import exchange_calendars as xc


HERE = Path(__file__).resolve().parent
EXT = HERE.parent.parent
SIGNALS = ("1992-06-30", "1992-09-30")
FIELDS = ("open", "hi", "lo", "close", "volume")
EXPECTED_BAD = "1992-02-18"
HISTORICAL = {"AAPL", "CMCSA", "MAS", "GWW"}


def load(path):
    return json.loads(path.read_bytes(), parse_float=Decimal)


def verify_digest(path, expected):
    sha = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(8*1024*1024), b""):
            sha.update(chunk)
    assert sha.hexdigest() == expected, path


def calendar_dates():
    market = xc.get_calendar("XNYS", start="1991-01-01", end="1992-12-31")
    windows = {s: [x.date().isoformat() for x in market.sessions_window(s, -253)] for s in SIGNALS}
    assert [days[0] for days in windows.values()] == ["1991-07-02", "1991-10-02"]
    assert all(len(days) == 253 and EXPECTED_BAD in days and days[-1] == s for s, days in windows.items())
    return windows


def crsp_dates(archive, member, needed):
    # Scan full archive in binary blocks without passing the source's data/date filters to a CSV slicer.
    selected = []
    with ZipFile(archive) as z:
        assert z.namelist() == [member]
        with z.open(member) as csv_file:
            header = csv_file.readline().decode().strip()
            assert header.split(",") == ["PERMNO", "date", "SHRCD", "EXCHCD", "PRC", "RET", "SHROUT", "vwretd"]
            tail = b""
            while True:
                block = csv_file.read(8*1024*1024)
                data = tail + block
                if block:
                    end = data.rfind(b"\n")
                    if end < 0:
                        tail = data
                        continue
                    data, tail = data[:end], data[end+1:]
                data = b"\n"+data+b"\n"
                offset = 0
                while (start := data.find(b"\n14593,", offset)) != -1:
                    finish = data.index(b"\n", start+1)
                    if data[start+7:start+17].decode() in needed:
                        selected.append(data[start+1:finish].decode())
                    offset = finish
                if not block:
                    break
    rows = list(csv.DictReader(StringIO(header+"\n"+"\n".join(selected))))
    assert all(r["PERMNO"] == "14593" and F(r["PRC"]) > 0 for r in rows)
    out = {r["date"]: F(r["PRC"]) for r in rows}
    assert len(out) == len(rows) and set(out) == needed
    return out


def mirror(receipt, raw):
    verify_digest(raw/"receipt.json", receipt["mirror"]["receipt_sha256"])
    records = load(raw/"receipt.json")
    assert records == receipt["mirror"]["requests"]
    pairs = {(r["ticker"], r["year"]) for r in records}
    expected = {(ticker, year) for ticker in HISTORICAL for year in ("1991","1992")} | {("AAPL","2024")}
    assert pairs == expected and len(records) == 9
    daily = {}
    for entry in records:
        ticker, year = entry["ticker"], entry["year"]
        body = raw/f"{ticker}_{year}.body"
        verify_digest(body, entry["sha256"])
        assert body.stat().st_size == entry["bytes"]
        assert entry["url"].endswith(f"/{ticker}/prices/{year}.json")
        if ticker != "AAPL":
            assert entry["status"] == 404 and "html" in entry["content_type"]
            continue
        assert entry["status"] == 200 and "json" in entry["content_type"]
        payload = load(body)
        assert payload["symbol"] == ticker and payload["year"] == year and payload["period"] == "day"
        if year == "2024":
            continue
        assert {o["source"] for o in payload["provenance"]} == {"legacy", "yahoo"}
        for row in payload["prices"]:
            day = row["date"]
            assert day not in daily and day.startswith(year+"-")
            assert set(row) <= {"date", *FIELDS}
            daily[day] = {field: F(row[field]) if row.get(field) is not None else None for field in FIELDS}
    return daily


def verify_window(window, days, rows, prices):
    available = {day for day in rows if days[0] <= day <= days[-1]}
    assert available == set(days) and window["first_session"] == days[0]
    assert window["provider_rows"] == window["crsp_positive_prc_rows"] == 253
    invalid, errors = [], {}
    for day in days:
        bar = rows[day]
        if all(x is not None and x > 0 for x in bar.values()):
            assert bar["lo"] <= min(bar["open"],bar["close"]) <= max(bar["open"],bar["close"]) <= bar["hi"]
        else:
            assert [field for field, value in bar.items() if value is None or value <= 0] == ["open"]
            invalid.append(day)
        errors[day] = 100 * abs(bar["close"]/prices[day]-1)
    assert invalid == [EXPECTED_BAD] and len(days)-len(invalid) == window["coherent_ohlcv_rows"] == 252
    assert [(r["date"], r["missing_or_nonpositive_fields"]) for r in window["incoherent_ohlcv_rows"]] == [(EXPECTED_BAD, ["open"])]
    reported = window["maximum_relative_close_error"]
    assert F(reported["percent_exact"]) == max(errors.values()) == errors[reported["date"]]
    failed = sorted(d for d, e in errors.items() if e > F(1,2))
    assert window["close_errors_over_0_50_percent"] == len(failed)
    assert [r["date"] for r in window["failing_rows"]] == failed
    assert window["passes_numeric_strict_threshold"] == (len(failed) == 0)
    assert not window["passes_single_origin_requirement"] and not window["strict_admission_increase_supported"]
    return failed, sorted(day for day, err in errors.items() if err == max(errors.values()))


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    receipt, result = load(HERE/"receipt.json"), load(HERE/"result.json")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mirror-dir", type=Path, required=True)
    parser.add_argument("--crsp-archive", type=Path, required=True)
    args = parser.parse_args()
    checksums = receipt["input_sha256"]
    verify_digest(HERE/"receipt.json", result["receipt_sha256"])
    verify_digest(args.crsp_archive, checksums["crsp_archive"])
    windows = calendar_dates()
    prices = crsp_dates(args.crsp_archive, receipt["crsp_archive"]["member"], set.union(*(set(x) for x in windows.values())))
    daily = mirror(receipt, args.mirror_dir)
    selected = {row["signal"]: row for row in result["windows"]}
    assert selected.keys() == windows.keys()
    details = {}
    for s, dates in windows.items():
        details[s] = verify_window(selected[s], dates, daily, prices)
    assert details[SIGNALS[0]][0] == [] and details[SIGNALS[1]][0] == ["1992-07-10"]
    assert F(selected[SIGNALS[0]]["maximum_relative_close_error"]["percent_exact"]) == F(2, 9625)
    assert prices["1992-07-10"] == 46 and daily["1992-07-10"]["close"] == F(183,4)
    threshold = HERE.parent/"threshold_sensitivity"
    for path, key in ((threshold/"remaining_after_kibot.csv","dated_candidate_identity"), (threshold/"result.json","prior_threshold_result"),
                      (EXT/"eodhd_aapl/result.json","prior_eodhd_result")):
        verify_digest(path, checksums[key])
    with (threshold/"remaining_after_kibot.csv").open(newline="") as file:
        candidates = [r for r in csv.DictReader(file) if r["provider_symbol"] == "AAPL" or r["permno"] == "14593"]
    assert candidates == [{"signal": SIGNALS[1], "permno": "14593", "provider_symbol": "AAPL"}]
    baseline = load(threshold/"result.json")["strict_baseline"]
    prior = load(EXT/"eodhd_aapl/result.json")
    assert prior["minimum_names"] == 200 and all(baseline[s]["strictly_admitted"] == 198 for s in SIGNALS)
    earlier = prior["windows"][SIGNALS[1]]
    assert earlier["valid_bars"] == 253 and earlier["matched_sessions"] == 252
    assert len(earlier["price_mismatches"]) == 1
    old = earlier["price_mismatches"][0]
    assert old["session"] == "1992-07-10" and F(old["restored_close"]) == F("45.752")
    assert F(old["crsp_close"]) == prices[old["session"]]
    assert 100 * abs(F(old["restored_close"])/prices[old["session"]]-1) == F(62,115)
    assert F(old["restored_close"])-daily[old["session"]]["close"] == F(1,500)
    assert not result["strict_increase"]
    print("result_sha256", hashlib.sha256((HERE/"result.json").read_bytes()).hexdigest())
    print("HTTP requests 9, bodies_verified 9, HTTP 200: 3, HTTP 404: 6")
    print("XNYS sessions 253/253; coherent OHLCV 252/252; absent open 1992-02-18")
    print("unique_positive_CRSP_session_prices", len(prices), "PERMNO 14593")
    for s in SIGNALS:
        errors, maxima = details[s]
        print(s, "failures", ",".join(errors) or "none", "all_maximum_dates", ",".join(maxima))
    print("1992-07-10 mirror 45.75, EODHD 45.752, CRSP 46; exact percent errors 25/46 and 62/115")
    print("prior strict admission 198/200 on each signal; supported increments 0; provenance only at payload level")


if __name__ == "__main__":
    main()
