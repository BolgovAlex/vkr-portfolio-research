"""Reproduce the SPY close/NAV sign audit from the pinned issuer workbook."""

import argparse
import csv
import hashlib
import json
from datetime import datetime
from fractions import Fraction
from pathlib import Path

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parent
GRID = (1, 5, 10, 25, 50, 100)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def sign(value):
    return (value > 0) - (value < 0)


def read_nav(book_path, first, last):
    workbook = load_workbook(book_path, read_only=True, data_only=True)
    series = {}
    try:
        assert workbook.sheetnames == ["navhist"]
        cells = workbook["navhist"].values
        assert next(cells)[1] == "State Street® SPDR® S&P 500® ETF Trust"
        assert next(cells)[:2] == ("Ticker Symbol:", "SPY")
        next(cells)
        assert next(cells)[:2] == ("Date", "NAV")
        for day, nav, *_ in cells:
            if nav is None:
                continue
            date = datetime.strptime(day, "%d-%b-%Y").date().isoformat()
            if first <= date <= last:
                assert date not in series
                series[date] = Fraction(str(nav))
    finally:
        workbook.close()
    return series


def margin(low, high, epsilon):
    return high * (1 - epsilon) - low * (1 + epsilon)


def main(source):
    protocol = json.loads((ROOT / "protocol.json").read_text())
    report = json.loads((ROOT / "result.json").read_text())
    marks_path = ROOT.parent / "spy_close_comparison" / "marks.csv"
    nav_path = ROOT / "issuer_nav.csv"
    assert digest(source) == protocol["issuer_nav"]["sha256"]
    assert source.stat().st_size == protocol["issuer_nav"]["bytes"]
    assert digest(marks_path) == protocol["reference"]["sha256"]
    marks = rows(marks_path)
    dates = [row["date"] for row in marks]
    assert dates == sorted(set(dates)) and len(dates) == 231
    assert (dates[0], dates[-1]) == ("2025-12-31", "2026-12-01")
    assert all(row["status"] == "verified" and row["primary_listing_market"] == "ARCA" for row in marks)
    close = {row["date"]: Fraction(row["primary_close_usd"]) for row in marks}
    nav = read_nav(source, dates[0], dates[-1])
    assert sorted(nav) == dates
    assert [(r["date"], Fraction(r["nav_usd"])) for r in rows(nav_path)] == [(d, nav[d]) for d in dates]
    assert min(min(nav.values()), min(close.values())) > 0

    gaps = {day: abs(nav[day] / close[day] - 1) for day in dates}
    max_day = max(gaps, key=gaps.get)
    worst = report["max_relative_nav_gap"]
    assert max_day == worst["date"] and gaps[max_day] == Fraction(worst["exact_fraction"])
    assert (close[max_day], nav[max_day]) == (Fraction(worst["primary_close_usd"]), Fraction(worst["issuer_nav_usd"]))
    assert round(float(10000 * gaps[max_day]), 9) == worst["bps"]

    disagreements = []
    counts = dict.fromkeys(GRID, 0)
    first = report["first_transition"]
    for i, (a, b) in enumerate(zip(dates, dates[1:]), 1):
        primary = sign(close[b] / close[a] - 1)
        issuer = sign(nav[b] / nav[a] - 1)
        assert primary == int(marks[i]["primary_sign_vs_prior"]) and primary != 0 and issuer != 0
        lo, hi = sorted((close[a], close[b]))
        eps = (hi - lo) / (hi + lo)
        assert margin(lo, hi, eps / 2) > 0
        assert margin(lo, hi, eps) == 0
        assert margin(lo, hi, 2 * eps) < 0
        for bps in counts:
            counts[bps] += margin(lo, hi, Fraction(bps, 10000)) <= 0
        if i == 1:
            assert [a, b] == first["dates"]
            assert tuple(map(Fraction, first["primary_close_usd"])) == (close[a], close[b])
            assert tuple(map(Fraction, first["issuer_nav_usd"])) == (nav[a], nav[b])
            assert (primary, issuer) == (first["primary_sign"], first["issuer_nav_sign"])
            assert eps == Fraction(first["critical_relative_error_fraction"])
            assert round(float(eps * 10000), 9) == first["critical_relative_error_bps"]
        if primary != issuer:
            disagreements.append(([a, b], [close[a], close[b]], [nav[a], nav[b]], primary, issuer))

    expected = [(r["dates"], list(map(Fraction, r["primary_close_usd"])), list(map(Fraction, r["issuer_nav_usd"])),
                 r["primary_sign"], r["issuer_nav_sign"]) for r in report["sign_disagreements"]]
    assert disagreements == expected
    assert counts == {int(k): v for k, v in report["can_lose_original_strict_sign_count"].items()}
    assert (len(dates), len(dates) - 1) == (report["session_count"], report["transition_count"])
    print("workbook_sha256", digest(source))
    print("marks_sha256", digest(marks_path))
    print("issuer_nav_csv_sha256", digest(nav_path))
    print("matched_sessions", len(dates), "transitions", len(dates) - 1, "disagreements", len(disagreements))
    for period, _, _, primary, issuer in disagreements:
        print("sign_difference", *period, "ARCA", primary, "NAV", issuer)
    print("maximum_gap", max_day, gaps[max_day], f"{float(10000 * gaps[max_day]):.9f}", "bps")
    print("first_transition", *first["dates"], "ARCA", first["primary_sign"], "NAV", first["issuer_nav_sign"],
          first["critical_relative_error_fraction"], first["critical_relative_error_bps"], "bps")
    print("threshold_cases_smaller_equal_larger_per_pair", len(dates) - 1)
    print("at_risk_by_bps", " ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O to enable verification")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    main(parser.parse_args().source)
