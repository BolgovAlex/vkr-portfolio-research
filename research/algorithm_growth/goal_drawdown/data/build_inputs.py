"""Подготовить локальную калибровку SPY до отсечки и независимое окно 1995–1999."""

import argparse
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO, StringIO
import json
from pathlib import Path
from urllib.parse import urlencode
from xml.etree import ElementTree
from zipfile import ZipFile

import exchange_calendars


HERE = Path(__file__).resolve().parent
EARLY_BUILDER = HERE.parents[1] / "goal_early_spy" / "data" / "build_inputs.py"
if not EARLY_BUILDER.is_file():
    EARLY_BUILDER = HERE.parents[1] / "early_spy" / "data" / "build_inputs.py"
SOURCE_SPEC = spec_from_file_location("early_spy_input_checks", EARLY_BUILDER)
SOURCE = module_from_spec(SOURCE_SPEC)
SOURCE_SPEC.loader.exec_module(SOURCE)
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/SPY?period1=725846400&period2=946684800&interval=1d&events=div%2Csplits"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCNS&cosd=1994-12-01&coed=1999-12-01"
ALFRED_CHECK = SOURCE.ALFRED + "?id=CPIAUCNS&cosd=1994-12-01&coed=1999-12-01&vintage_date=2000-01-31"
ALFRED_CALIBRATION = SOURCE.ALFRED + "?id=CPIAUCNS&cosd=1993-01-01&coed=1994-12-29&vintage_date=1994-12-29"
DELAYED_CPI_RELEASE = "https://fraser.stlouisfed.org/files/docs/publications/cpidr/cpi_199512.pdf"
NET_DIVIDEND_FRACTION = Decimal("0.85")
EARLIEST, TRAIN_END, BOUNDARY, FINAL = "1993-01-29", "1994-11-30", "1994-12-30", "1999-12-31"


def sha(raw):
    return sha256(raw).hexdigest()


def csv_rows(raw):
    return list(csv.DictReader(StringIO(raw.decode("ascii"))))


def market(yahoo):
    data, = json.loads(yahoo)["chart"]["result"]
    if (data["meta"]["symbol"], data["meta"]["currency"]) != ("SPY", "USD") or data["events"].get("splits"):
        raise ValueError("Не совпадает инструмент или история требует учета сплитов")
    quotes, = data["indicators"]["quote"]
    dates = [SOURCE.event_day(epoch) for epoch in data["timestamp"]]
    calendar = exchange_calendars.get_calendar("XNYS", start=EARLIEST, end=FINAL)
    schedule = {day.date().isoformat(): row["close"] for day, row in calendar.schedule.iterrows()}
    if dates != list(schedule) or (dates[0], dates[-1], len(dates)) != (EARLIEST, FINAL, 1749):
        raise ValueError(f"Календарь XNYS и Yahoo расходятся: "
                         f"пропуски={sorted(schedule.keys() - set(dates))}, лишние={sorted(set(dates) - schedule.keys())}")
    rows = []
    for index, day in enumerate(dates):
        o, h, l, c = (SOURCE.quoted_price(quotes[key][index]) for key in ("open", "high", "low", "close"))
        volume = int(quotes["volume"][index])
        if not (0 < l <= min(o, c) <= max(o, c) <= h and volume > 0):
            raise ValueError(f"Некорректные OHLCV SPY {day}")
        rows.append({
            "date": day, "open_usd": o, "high_usd": h, "low_usd": l, "close_usd": c,
            "provider_volume": volume, "known_close_at_utc": (schedule[day] + timedelta(hours=1)).isoformat(),
        })
    by_yahoo = {}
    for v in data["events"]["dividends"].values():
        day = SOURCE.event_day(v["date"])
        if day in by_yahoo or day not in schedule:
            raise ValueError(f"Повтор или неверная дата выплаты {day}")
        by_yahoo[day] = Decimal(str(v["amount"]))
    if len(by_yahoo) != 28:
        raise ValueError("Изменилось число выплат SPY")
    return rows, by_yahoo


def parse_cpi(raw, value_field, expected):
    observations = csv_rows(raw)
    result = {row["observation_date"][:7]: Decimal(row[value_field]) for row in observations}
    if list(result) != expected or len(observations) != len(expected) or min(result.values()) <= 0:
        raise ValueError("Не совпадает покрытие CPI")
    return result


def issuer_distributions(raw, reference):
    with ZipFile(BytesIO(raw)) as book:
        strings = [
            "".join(node.text or "" for node in entry.findall(".//xlsx:t", SOURCE.NS))
            for entry in ElementTree.fromstring(book.read("xl/sharedStrings.xml")).findall("xlsx:si", SOURCE.NS)
        ]
        sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
    distributions = {}
    expected_header = [
        "TICKER", "CUSIP", "EX-DATE", "RECORD DATE", "PAYABLE DATE", "DIVIDEND ($)",
        "SHORT TERM CAPITAL GAIN ($)", "LONG TERM CAPITAL GAIN ($)",
    ]
    for row in sheet.findall(".//xlsx:row", SOURCE.NS):
        values = {}
        for cell in row.findall("xlsx:c", SOURCE.NS):
            value = cell.findtext("xlsx:v", default="", namespaces=SOURCE.NS)
            values[cell.get("r").rstrip("0123456789")] = strings[int(value)] if cell.get("t") == "s" else value
        if row.get("r") == "1" and [values.get(k) for k in "BCDEFGHI"] != expected_header:
            raise ValueError("Изменилась схема истории выплат State Street")
        if values.get("B") != "SPY":
            continue
        ex = datetime.strptime(values["D"], "%m/%d/%Y").date().isoformat()
        if not EARLIEST < ex <= FINAL:
            continue
        record, pay = (datetime.strptime(values[k], "%m/%d/%Y").date().isoformat() for k in "EF")
        dividend, short_gain, long_gain = (Decimal(values[k] or "0") for k in "GHI")
        if ex in distributions or values["C"] != SOURCE.CUSIP or not ex <= record <= pay or dividend <= 0:
            raise ValueError(f"Расхождение полей выплаты State Street {ex}")
        distributions[ex] = {
            "cusip": SOURCE.CUSIP, "ex_date": ex, "record_date": record, "pay_date": pay,
            "gross_dividend_per_share": dividend, "short_term_capital_gain_per_share": short_gain,
            "long_term_capital_gain_per_share": long_gain,
            "gross_cash_distribution_per_share": dividend + short_gain + long_gain,
            "yahoo_dividend": reference[ex],
        }
    if distributions.keys() != reference.keys():
        raise ValueError("Не совпали ex-date Yahoo и State Street")
    return [distributions[day] for day in sorted(distributions)]


def differences(distributions):
    return [
        {
            "ex_date": row["ex_date"], "issuer_total": str(row["gross_cash_distribution_per_share"]),
            "yahoo": str(row["yahoo_dividend"]),
        }
        for row in distributions if abs(row["gross_cash_distribution_per_share"] - row["yahoo_dividend"]) > Decimal(".001")
    ]


def calibration_rows(prices, dividends, raw):
    window = {row["date"]: row["close_usd"] for row in prices if row["date"] <= TRAIN_END}
    ends = {day[:7]: day for day in window}
    values = parse_cpi(raw, "CPIAUCNS_19941229", list(ends))
    rights = {
        row["ex_date"]: row["gross_cash_distribution_per_share"] * NET_DIVIDEND_FRACTION
        for row in dividends if row["ex_date"] <= TRAIN_END
    }
    with localcontext() as context:
        context.prec = 42
        balances = dict.fromkeys(ends, Decimal(1))
        for previous, day in zip(window, list(window)[1:]):
            balances[day[:7]] *= (window[day] + rights.get(day, Decimal(0))) / window[previous]
        output = [
            {
                "month": month,
                "real_total_return": f"{balances[month] * values[prior] / values[month] - 1:.12f}",
                "nominal_price_return": f"{window[ends[month]] / window[ends[prior]] - 1:.12f}",
            }
            for prior, month in zip(ends, list(ends)[1:])
        ]
    if (len(output), output[0]["month"], output[-1]["month"]) != (22, "1993-02", "1994-11"):
        raise ValueError("Не совпадает закрытая до отсечки калибровка")
    return output


def vintages(cache, signals):
    rows = []
    for month, day in signals.items():
        vintage = date.fromisoformat(day) - timedelta(days=1)
        delta = 100 if day == "1996-01-31" else 80
        raw = (cache / (day + ".csv")).read_bytes()
        field = "CPIAUCNS_" + vintage.strftime("%Y%m%d")
        obs, index = max(
            (r["observation_date"], Decimal(r[field])) for r in csv_rows(raw) if r[field] not in ("", ".")
        )
        prior = (date.fromisoformat(day).replace(day=1) - timedelta(days=1)).isoformat()[:7]
        if day == "1996-01-31":
            prior = "1995-11"
        if obs[:7] != prior or index <= 0:
            raise ValueError(f"Не совпадает доступное наблюдение CPI на {day}")
        url = SOURCE.ALFRED + "?" + urlencode({
            "id": "CPIAUCNS", "cosd": vintage - timedelta(days=delta), "coed": vintage, "vintage_date": vintage,
        })
        rows.append({
            "as_of": day, "observation_month": obs[:7], "index": index, "vintage_date": str(vintage),
            "source_url": url, "source_sha256": sha(raw),
        })
    return rows


def payload_with_receipt(files, receipt, receipt_name):
    outputs = {name: SOURCE.csv_bytes(values) for name, values in files.items()}
    receipt["outputs"] = {name: {"rows": len(files[name]), "sha256": sha(data)} for name, data in outputs.items()}
    outputs[receipt_name] = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")
    return outputs


def build(args):
    raw = {name: (args.sources / name).read_bytes() for name in (
        "yahoo_1990s.json", "calibration_cpi_19941229.csv", "fred_actual.csv", "alfred_actual_asof20000131.csv",
    )}
    issuer = args.issuer.read_bytes()
    prices, by_yahoo = market(raw["yahoo_1990s.json"])
    dividends = issuer_distributions(issuer, by_yahoo)
    calibration = calibration_rows(prices, dividends, raw["calibration_cpi_19941229.csv"])
    market_sources = {YAHOO: sha(raw["yahoo_1990s.json"]), SOURCE.ISSUER: sha(issuer)}
    calibration_outputs = payload_with_receipt({"calibration_monthly.csv": calibration}, {
        "scope": "pre-boundary calibration",
        "months": [calibration[0]["month"], calibration[-1]["month"]],
        "cpi_vintage_date": "1994-12-29",
        "dividend_convention": "reinvest dividend net of 15% withholding at ex-date close",
        "issuer_yahoo_cash_distribution_differences_above_one_mill": differences(
            row for row in dividends if row["ex_date"] <= TRAIN_END
        ),
        "raw_sha256": {**market_sources, ALFRED_CALIBRATION: sha(raw["calibration_cpi_19941229.csv"])},
    }, "calibration_receipt.json")

    held_prices = [row for row in prices if BOUNDARY <= row["date"] <= FINAL]
    held_dividends = [row for row in dividends if BOUNDARY < row["ex_date"] <= FINAL]
    signals = {row["date"][:7]: row["date"] for row in held_prices}
    if (len(held_prices), len(held_dividends), len(signals)) != (1264, 20, 61):
        raise ValueError("Изменилось число закрытий, выплат или месячных отсечек holdout")
    actual = parse_cpi(raw["fred_actual.csv"], "CPIAUCNS", list(signals))
    second = parse_cpi(raw["alfred_actual_asof20000131.csv"], "CPIAUCNS_20000131", list(signals))
    if actual != second:
        raise ValueError("Итоговый ряд CPI не совпадает с архивным срезом")
    held_files = {
        "prices.csv": held_prices, "dividends.csv": held_dividends,
        "cpi_actual.csv": [{"observation_month": month, "index": level} for month, level in actual.items()],
        "cpi_as_of.csv": vintages(args.vintages, signals),
    }
    holdout_outputs = payload_with_receipt(held_files, {
        "scope": "untouched chronological market window",
        "first_close": BOUNDARY, "last_close": FINAL,
        "calendar": {
            "source": "exchange-calendars XNYS",
            "version": exchange_calendars.__version__,
            "sessions": "all 1749 Yahoo rows from inception through 1999 matched",
            "daily_bar_availability_proxy": "scheduled exchange close plus one hour",
        },
        "known_cpi_delay": {"1996-01-31": {"observation_month": "1995-11", "evidence": DELAYED_CPI_RELEASE}},
        "issuer_yahoo_cash_distribution_differences_above_one_mill": differences(held_dividends),
        "capital_gain_distributions": [row["ex_date"] for row in held_dividends
                                       if row["short_term_capital_gain_per_share"] or row["long_term_capital_gain_per_share"]],
        "raw_sha256": {
            **market_sources, FRED: sha(raw["fred_actual.csv"]),
            ALFRED_CHECK: sha(raw["alfred_actual_asof20000131.csv"]),
        },
    }, "receipt.json")
    return {**calibration_outputs, **{"holdout/" + file: data for file, data in holdout_outputs.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("sources", "issuer", "vintages"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    outputs = build(args)
    for name, content in outputs.items():
        path = HERE / name
        if args.check:
            if not path.is_file() or path.read_bytes() != content:
                parser.exit(1, f"Не совпадает {path}\n")
        else:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(content)


if __name__ == "__main__":
    main()
