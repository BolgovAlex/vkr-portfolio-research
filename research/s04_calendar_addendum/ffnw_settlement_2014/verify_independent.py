"""Reconcile SEC Item 5(c) with trading sessions and nominal price bounds."""
import argparse
import csv
import hashlib
import json
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path


HERE = Path(__file__).resolve().parent
CALENDAR = HERE.parents[1] / "s04_next/daily_calendar.csv"
# Ручная сверка строк и сноски Item 5(c), CUSIP 32022K 10 2
SALES = {
    2012: [
        ("08-21", 1600, "7.6545"), ("08-22", 3000, "7.6283"), ("08-23", 1600, "7.6519"),
        ("08-24", 1500, "7.7104"), ("08-27", 600, "7.6763"), ("08-28", 1500, "7.6000"),
        ("08-29", 3100, "7.6285"), ("08-30", 4000, "7.6625"), ("09-04", 2500, "7.7940"),
        ("09-05", 500, "7.8440"), ("09-06", 500, "7.8205"), ("09-07", 1300, "7.7231"),
        ("09-10", 4300, "7.8447"), ("09-11", 8000, "7.9783"), ("09-12", 6000, "8.0087"),
        ("09-13", 400, "7.9781"), ("09-14", 3600, "8.0000"), ("09-17", 600, "7.9382"),
        ("11-08", 500, "7.8800"), ("11-13", 2500, "7.8000"), ("11-21", 5000, "7.4512"),
        ("11-27", 400, "7.5100"), ("11-29", 2200, "7.5584"), ("11-30", 1000, "7.5405"),
        ("12-03", 1700, "7.5263"), ("12-04", 1000, "7.5029"), ("12-05", 2000, "7.5191"),
        ("12-06", 1400, "7.5500"), ("12-07", 1000, "7.5228"),
    ],
    2014: [
        ("11-06", 3000, "11.49000"), ("11-07", 3000, "11.53740"), ("11-10", 5000, "11.53200"),
        ("11-12", 3000, "11.45630"), ("11-17", 5000, "11.38000"), ("11-18", 2000, "11.33360"),
        ("11-19", 5600, "11.37320"), ("11-21", 5000, "11.35000"), ("11-26", 3000, "11.62000"),
    ],
}
FILINGS = {"sch13da123112.htm": 2012, "schedule13da123114.htm": 2014}
WINDOWS = {
    2012: (date(2012, 8, 15), date(2012, 12, 10), 80, 63300, "11-13"),
    2014: (date(2014, 11, 3), date(2014, 11, 28), 19, 34600, "11-12"),
}
CALENDAR_DIFFERENCES = {
    2012: [("2012-10-08", "1", "0"), ("2012-10-29", "0", "1"), ("2012-10-30", "0", "1"), ("2012-11-12", "1", "0")],
    2014: [("2014-11-11", "1", "0")],
}
FIELDS = {"s04": "candidate_standard_equity_settlement_day", "xnys": "xnys_trading_session"}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def csv_rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def settlement_preimage(calendar, settlement, field):
    # Идем назад до четвертого расчетного дня и допускаем торги в банковский выходной
    if calendar[settlement][field] == "0":
        return []
    count = 0
    day = settlement
    trades = []
    while count <= 3:
        count += int(calendar[day][field])
        day -= timedelta(days=1)
        if count == 3 and calendar[day]["xnys_trading_session"] == "1":
            trades.append(day.isoformat())
    return sorted(trades)


def main(inputs):
    protocol = json.loads((inputs / "protocol.json").read_text())
    result = json.loads((inputs / "result.json").read_text())
    assert (protocol["ticker"], protocol["cusip"], protocol["lag_days"]) == ("FFNW", "32022K102", 3)
    for source, file in (("filing", "filing_sales.csv"), ("wiki", "wiki_prices.csv"), ("kibot", "kibot_prices.csv")):
        assert digest(inputs / file) == protocol[source]["snapshot_csv_sha256"]
    assert digest(CALENDAR) == protocol["daily_calendar_sha256"]
    calendar_rows = csv_rows(CALENDAR)
    calendar = {date.fromisoformat(r["date"]): r for r in calendar_rows}
    assert len(calendar_rows) == len(calendar)
    year = FILINGS[protocol["filing"]["url"].rsplit("/", 1)[-1]]
    first, last, expected_sessions, expected_shares, target = WINDOWS[year]
    window = {d: r for d, r in calendar.items() if first <= d <= last}
    assert len(window) == (last - first).days + 1
    sessions = sorted(d.isoformat() for d, r in window.items() if r[FIELDS["xnys"]] == "1")
    assert len(sessions) == expected_sessions
    differences = sorted((d.isoformat(), r[FIELDS["xnys"]], r[FIELDS["s04"]]) for d, r in window.items()
                         if r[FIELDS["xnys"]] != r[FIELDS["s04"]])
    assert differences == CALENDAR_DIFFERENCES[year]

    wiki = {}
    for r in csv_rows(inputs / "wiki_prices.csv"):
        assert r["ticker"] == "FFNW" and r["date"] not in wiki
        wiki[r["date"]] = D(r["low"]), D(r["high"]), D(r["volume"])
    kibot = {}
    with (inputs / "kibot_prices.csv").open(newline="") as stream:
        for day, _, high, low, _, volume in csv.reader(stream):
            iso = datetime.strptime(day, "%m/%d/%Y").date().isoformat()
            assert iso not in kibot
            kibot[iso] = D(low), D(high), D(volume)
    assert sorted(kibot) == sorted(wiki) == sessions
    sources = {"wiki": wiki, "kibot": kibot}
    assert result["price_sessions_per_source"] == {s: expected_sessions for s in sources}
    sale_rows = csv_rows(inputs / "filing_sales.csv")
    sales = SALES[year]
    n = len(sales)
    assert len(sale_rows) == len(result["sales"]) == result["sale_count"] == n
    assert sum(shares for _, shares, _ in sales) == result["shares_sold"] == expected_shares
    totals = {label: dict.fromkeys(sources, 0) for label in FIELDS}

    print("SEC Item_5c CUSIP 32022K102 settlement_rows", n, "open_market_shares", expected_shares)
    for (day, shares, price_text), extracted, row in zip(sales, sale_rows, result["sales"], strict=True):
        settlement = date.fromisoformat(f"{year}-{day}")
        identity = {"settlement_date": settlement.isoformat(), "shares": str(shares), "price_per_share_usd": price_text}
        assert extracted == identity and all(row[k] == v for k, v in identity.items())
        price = D(price_text)
        for label, field in FIELDS.items():
            dates = settlement_preimage(calendar, settlement, field)
            recorded = row["calendar_checks"][label]
            assert dates == [r["trade_date"] for r in recorded] and len(dates) == 1
            date_key = dates[0]
            assert set(recorded[0]["sources"]) == set(sources)
            for source, bars in sources.items():
                low, high, volume = bars[date_key]
                assert volume == int(volume) and low <= high
                gap = max(D(0), low - price, price - high)
                yes = gap == 0 and volume >= shares
                claim = recorded[0]["sources"][source]
                assert (D(claim["low_usd"]), D(claim["high_usd"]), claim["volume"]) == (low, high, volume)
                assert claim["compatible"] == yes and D(claim["price_outside_by_usd"]) == gap
                totals[label][source] += int(yes)
                assert yes == (day != target or label == "s04")
                if day == target:
                    print("settlement", settlement, label, date_key, source, "low_high_volume", low, high, int(volume),
                          "abs_price_outside", format(gap, ".5f"), "volume_covers_sale", volume >= shares)
    assert totals == result["calendar_compatible_sales_by_source"]
    assert totals == {"s04": dict.fromkeys(sources, n), "xnys": dict.fromkeys(sources, n - 1)}
    print(f"all_{4*n}_calendar_source_sale_checks_passed S04 {n}_of_{n} XNYS {n-1}_of_{n}")
    print("result_sha256", digest(inputs / "result.json"))
    print("protocol_sha256", digest(inputs / "protocol.json"))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O to enable verification")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=HERE)
    main(parser.parse_args().inputs)
