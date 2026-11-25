"""Собрать из исходных снимков два локальных окна SPY до конца 2015 года."""

from argparse import ArgumentParser
import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
from urllib.parse import urlencode
import xml.etree.ElementTree as ET
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
WINDOWS = {
    "calibration": ("1999-12-31", "2010-12-31", 133, ("1999_2008", "2009_2010")),
    "holdout": ("2010-12-31", "2015-12-31", 61, ("2010_2015",)),
}
CUSIP = "78462F103"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/SPY?period1=630720000&period2=1451606400&interval=1d&events=div%2Csplits"
ISSUER = "https://www.ssga.com/library-content/products/fund-data/etfs/us/spdr-etf-historical-distributions.xlsx"
BLS = "https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0"
ALFRED = "https://alfred.stlouisfed.org/graph/alfredgraph.csv"
NS = {"xlsx": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
PAYMENT_CORRECTIONS = {
    "2006-06-16": {
        "issuer_pay_date": "2006-06-16",
        "corrected_pay_date": "2006-07-31",
        "contemporaneous_trust_rule": "https://www.sec.gov/Archives/edgar/data/884394/000095013607000432/file1.htm",
        "date_cross_checks": ["https://dividendhistory.org/payout/SPY/", "https://etfpayout.com/etfs/SPY"],
    },
}


def sha(raw):
    return sha256(raw).hexdigest()


def event_day(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat()


def quoted_price(value):
    raw = Decimal(str(value))
    cents = raw.quantize(Decimal("0.01"))
    return cents if abs(raw - cents) < Decimal("0.00005") else raw


def calendar_input(path, first, last):
    sessions, months = {}, {}
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            day = row["date"]
            if day > last:
                break
            if day >= first:
                if day in sessions:
                    raise ValueError(f"Повтор даты в календаре {day}")
                sessions[day] = row
                months[day[:7]] = day
    if not sessions or (min(sessions), max(sessions)) != (first, last):
        raise ValueError("Не совпадают границы торговых сессий")
    return sessions, months


def market_input(raw, sessions, first, last):
    series, = json.loads(raw)["chart"]["result"]
    if (series["meta"]["symbol"], series["meta"]["currency"]) != ("SPY", "USD"):
        raise ValueError("Не совпадают инструмент или валюта цены")
    events = series["events"]
    if events.get("splits"):
        raise ValueError("Требуется отдельная обработка сплитов")
    fields = ("open", "high", "low", "close")
    quotes, = series["indicators"]["quote"]
    rows = {}
    for index, epoch in enumerate(series["timestamp"]):
        day = event_day(epoch)
        if not first <= day <= last:
            continue
        session = sessions[day]
        opening, high, low, close = (quoted_price(quotes[key][index]) for key in fields)
        volume = int(quotes["volume"][index])
        if (day in rows or not 0 < low <= min(opening, close) <= max(opening, close) <= high
                or volume <= 0 or Decimal(str(quotes["close"][index])) != Decimal(session["close_provider"])):
            raise ValueError(f"Связь номинальной цены и календаря нарушена: {day}")
        rows[day] = {
            "date": day, "open_usd": opening, "high_usd": high, "low_usd": low, "close_usd": close,
            "provider_volume": volume, "known_close_at_utc": session["daily_bar_available_at_utc"],
        }
    if list(rows) != list(sessions):
        raise ValueError("Даты закрытий не совпадают с календарем")
    dividends = {}
    for event in events["dividends"].values():
        day = event_day(event["date"])
        if first < day <= last:
            if day in dividends or day not in rows:
                raise ValueError(f"Лишняя или повторная ex-date {day}")
            dividends[day] = Decimal(str(event["amount"]))
    return list(rows.values()), dividends


def issuer_dividends(raw, reference, first, last):
    with ZipFile(BytesIO(raw)) as book:
        strings = []
        if "xl/sharedStrings.xml" in book.namelist():
            strings = [
                "".join(cell.itertext()) for cell in
                ET.fromstring(book.read("xl/sharedStrings.xml")).findall("xlsx:si", NS)
            ]
        data = ET.fromstring(book.read("xl/worksheets/sheet1.xml")).findall(".//xlsx:row", NS)
    rows = {}
    for row in data:
        values = {}
        for cell in row.findall("xlsx:c", NS):
            value = cell.findtext("xlsx:v", default="", namespaces=NS)
            if cell.get("t") == "s":
                value = strings[int(value)]
            elif cell.get("t") == "inlineStr":
                value = "".join(node.text or "" for node in cell.findall(".//xlsx:t", NS))
            values[cell.get("r").rstrip("0123456789")] = value
        if row.get("r") == "1" and [values.get(k) for k in "BCDEFGHI"] != [
                "TICKER", "CUSIP", "EX-DATE", "RECORD DATE", "PAYABLE DATE", "DIVIDEND ($)",
                "SHORT TERM CAPITAL GAIN ($)", "LONG TERM CAPITAL GAIN ($)"]:
            raise ValueError("Изменилась схема истории выплат State Street")
        if values.get("B") != "SPY":
            continue
        ex = datetime.strptime(values["D"], "%m/%d/%Y").date().isoformat()
        if not first < ex <= last:
            continue
        record, pay = (datetime.strptime(values[k], "%m/%d/%Y").date().isoformat() for k in "EF")
        if ex in PAYMENT_CORRECTIONS:
            correction = PAYMENT_CORRECTIONS[ex]
            if pay != correction["issuer_pay_date"]:
                raise ValueError(f"State Street обновил pay date для {ex}, проверьте необходимость коррекции")
            pay = correction["corrected_pay_date"]
        payout = Decimal(values["G"])
        gains = [Decimal(v) for k in "HI" if (v := values.get(k)) not in (None, "", "-")]
        if ex in rows or values["C"] != CUSIP or not ex <= record <= pay or payout <= 0 or any(gains):
            raise ValueError(f"Выплата {ex} требует отдельной сверки")
        rows[ex] = {
            "cusip": CUSIP, "ex_date": ex, "record_date": record, "pay_date": pay,
            "gross_dividend_per_share": payout, "yahoo_dividend": reference[ex],
        }
    if rows.keys() != reference.keys():
        raise ValueError("Даты выплат Yahoo и State Street различаются")
    return [rows[day] for day in sorted(rows)]


def actual_cpi(directory, blocks, months):
    values, receipts = {}, {}
    for interval in blocks:
        raw = (directory / (interval + ".json")).read_bytes()
        payload = json.loads(raw)
        series, = payload["Results"]["series"]
        if payload["status"] != "REQUEST_SUCCEEDED" or series["seriesID"] != "CUUR0000SA0":
            raise ValueError("Не получен CPI-U NSA от BLS")
        first_year, last_year = interval.split("_")
        receipts[BLS + "?" + urlencode({"startyear": first_year, "endyear": last_year})] = sha(raw)
        for row in series["data"]:
            month = row["year"] + "-" + row["period"][1:]
            if month in months:
                value = Decimal(row["value"])
                if value <= 0 or month in values:
                    raise ValueError(f"Повтор или некорректный CPI-U за {month}")
                values[month] = value
    if values.keys() != months.keys():
        raise ValueError("Не совпадает покрытие CPI-U NSA и закрытий")
    return [{"observation_month": month, "index": values[month]} for month in months], receipts


def known_cpi(directory, part, months):
    rows = []
    for month, day in months.items():
        raw = (directory / (day + ".csv")).read_bytes()
        vintage = date.fromisoformat(day) - timedelta(days=1)
        field = "CPIAUCNS_" + vintage.strftime("%Y%m%d")
        csv_rows = list(csv.DictReader(StringIO(raw.decode())))
        values = [
            (row["observation_date"], Decimal(row[field]))
            for row in csv_rows if row[field] not in ("", ".")
        ]
        observation, level = max(values)
        if observation[:7] >= month or level <= 0:
            raise ValueError(f"Нарушен порядок публикации CPI относительно {day}")
        if part == "holdout":
            begin = vintage - timedelta(days=80)
        else:
            begin = (date.fromisoformat(day).replace(day=1) - timedelta(days=35)).replace(day=1)
        url = ALFRED + "?" + urlencode({"id": "CPIAUCNS", "cosd": begin, "coed": vintage, "vintage_date": vintage})
        rows.append({
            "as_of": day, "observation_month": observation[:7], "index": level, "vintage_date": str(vintage),
            "source_url": url, "source_sha256": sha(raw),
        })
    return rows


def csv_bytes(rows):
    out = StringIO(newline="")
    writer = csv.DictWriter(out, tuple(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("ascii")


def build(args):
    first, last, month_count, blocks = WINDOWS[args.part]
    calendar, months = calendar_input(args.calendar, first, last)
    if len(months) != month_count:
        raise ValueError("Не совпадает число месячных отсечек")
    yahoo, issuer = args.yahoo.read_bytes(), args.issuer.read_bytes()
    prices, by_yahoo = market_input(yahoo, calendar, first, last)
    dividends = issuer_dividends(issuer, by_yahoo, first, last)
    actual, bls_sources = actual_cpi(args.bls, blocks, months)
    observed = known_cpi(args.vintages, args.part, months)
    files = {
        "prices.csv": prices, "dividends.csv": dividends, "cpi_actual.csv": actual, "cpi_as_of.csv": observed,
    }
    outputs = {name: csv_bytes(rows) for name, rows in files.items()}
    clock = csv_bytes([
        {"date": day, "close_provider": row["close_provider"], "known_close_at_utc": row["daily_bar_available_at_utc"]}
        for day, row in calendar.items()
    ])
    receipt = {
        "scope": args.part, "first_close": first, "last_close": last,
        "raw_sha256": {YAHOO: sha(yahoo), ISSUER: sha(issuer), **bls_sources},
        "pinned_calendar_slice_sha256": sha(clock),
        "issuer_pay_date_corrections": {
            day: details for day, details in PAYMENT_CORRECTIONS.items() if first < day <= last
        },
        "outputs": {name: {"rows": len(files[name]), "sha256": sha(data)} for name, data in outputs.items()},
        "sources": {
            "close": "Yahoo indicators.quote.close matched exactly to pinned session close_provider before normalization",
            "close_normalization": "Snap only representations within 0.00005 USD of a cent; retain legacy fractional ticks",
            "dividends": "Issuer USD dividend indexed by ex-date with separate pay date; both capital gain fields zero or empty",
            "cpi_actual": "BLS CUUR0000SA0 non-seasonally adjusted CPI-U, final series for ex-post mark",
            "cpi_as_of": "ALFRED CPIAUCNS as published by calendar day before each month-end signal",
        },
    }
    outputs["receipt.json"] = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")
    return outputs


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=WINDOWS)
    for path in ("calendar", "yahoo", "issuer", "bls", "vintages"):
        parser.add_argument("--" + path, type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    directory = HERE / args.part
    if not args.check:
        directory.mkdir(exist_ok=True)
    for name, data in build(args).items():
        path = directory / name
        if args.check:
            if not path.is_file() or path.read_bytes() != data:
                parser.exit(1, f"Не совпадает {path}\n")
        else:
            path.write_bytes(data)


if __name__ == "__main__":
    main()
