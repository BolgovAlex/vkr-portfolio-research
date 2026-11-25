"""Сборка локального месячного ряда SPY из замороженных входов."""

import argparse
import csv
from decimal import Decimal, localcontext
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EARLY = ROOT / "vkr_goal_policy_2026-11-25" / "data" / "inputs"
LATE = ROOT / "vkr_long_history_2026-11-25" / "benchmark" / "inputs"
LATE_CPI = ROOT / "vkr_long_goal_2026-11-25" / "cashflow" / "cpi_u_2016_2021.csv"
NET_DIVIDEND_FRACTION = Decimal("0.85")


def merge_csv(sources):
    """Сверяет совпадающие записи источников по всем полям."""
    merged = {}
    for path, key_field in sources:
        seen = set()
        with path.open(encoding="ascii", newline="") as source:
            for row in csv.DictReader(source):
                key = row.pop(key_field)
                if key in seen or (key in merged and merged[key] != row):
                    raise ValueError(f"Конфликт записей для {key} в {path.name}")
                seen.add(key)
                merged[key] = row
    return dict(sorted(merged.items()))


def source_groups(early, late, late_cpi):
    return (
        ((early / "prices.csv", "date"), (late / "prices.csv", "date")),
        ((early / "dividends.csv", "ex_date"), (late / "dividends.csv", "ex_date")),
        ((early / "cpi_actual.csv", "observation_month"), (late_cpi, "month")),
    )


def build(early=EARLY, late=LATE, late_cpi=LATE_CPI):
    sources = source_groups(early, late, late_cpi)
    prices, dividends, cpi_rows = (merge_csv(group) for group in sources)
    month_end = {day[:7]: day for day in prices}
    expected_months = ["2015-12"] + [f"{year}-{month:02d}" for year in range(2016, 2022) for month in range(1, 13)]
    if (len(prices) != 1512 or next(iter(prices)) != "2015-12-31"
            or month_end.get("2021-12") != "2021-12-31" or list(month_end) != expected_months):
        raise ValueError("Неполная или расширенная история закрытий SPY")
    if list(cpi_rows) != expected_months:
        raise ValueError("Не совпадает покрытие фактического CPI")
    if len(dividends) != 24 or any(day not in prices or row["cusip"] != "78462F103"
                                    for day, row in dividends.items()):
        raise ValueError("Не совпадает календарь дивидендов SPY")

    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(("month", "real_total_return", "nominal_price_return"))
    with localcontext() as arithmetic:
        arithmetic.prec = 42
        closes = {day: Decimal(row["close_usd"]) for day, row in prices.items()}
        net_dividends = {
            day: NET_DIVIDEND_FRACTION * Decimal(row["gross_dividend_per_share"])
            for day, row in dividends.items()
        }
        month_factors = dict.fromkeys(expected_months, Decimal(1))
        dates = list(closes)
        for previous, day in zip(dates, dates[1:]):
            dividend = net_dividends.get(day, Decimal(0))
            month_factors[day[:7]] *= (closes[day] + dividend) / closes[previous]
        for previous, month in zip(expected_months, expected_months[1:]):
            start, end = closes[month_end[previous]], closes[month_end[month]]
            inflation_factor = Decimal(cpi_rows[previous]["index"]) / Decimal(cpi_rows[month]["index"])
            real_return = month_factors[month] * inflation_factor - 1
            nominal_price_return = end / start - 1
            writer.writerow((month, f"{real_return:.12f}", f"{nominal_price_return:.12f}"))

    monthly_csv = output.getvalue().encode("ascii")
    receipt = {
        "first_month": expected_months[1],
        "last_month": expected_months[-1],
        "months": len(expected_months) - 1,
        "daily_closes": len(prices),
        "dividend_events": len(dividends),
        "net_dividend_fraction": str(NET_DIVIDEND_FRACTION),
        "net_dividend_reinvestment": "ex_date_close",
        "cpi_measure": "actual_observation_month",
        "monthly_csv_sha256": sha256(monthly_csv).hexdigest(),
        "source_sha256": {
            label.relative_to(ROOT).as_posix(): sha256(path.read_bytes()).hexdigest()
            for group, labels in zip(sources, source_groups(EARLY, LATE, LATE_CPI))
            for (path, _), (label, _) in zip(group, labels)
        },
    }
    return monthly_csv, (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Сверить CSV и квитанцию без записи")
    parser.add_argument("--early", type=Path, default=EARLY, help="Ранний каталог prices, dividends, cpi_actual")
    parser.add_argument("--late", type=Path, default=LATE, help="Поздний каталог prices и dividends")
    parser.add_argument("--late-cpi", type=Path, default=LATE_CPI, help="Поздний CSV с колонками month и index")
    parser.add_argument("--output-dir", type=Path, default=HERE, help="Каталог для CSV и квитанции")
    args = parser.parse_args()
    for name, generated in zip(
        ("monthly_inputs.csv", "monthly_inputs.sources.json"), build(args.early, args.late, args.late_cpi)
    ):
        path = args.output_dir / name
        if args.check:
            if not path.is_file() or path.read_bytes() != generated:
                parser.exit(1, f"Не совпадает {path}\n")
        else:
            path.write_bytes(generated)


if __name__ == "__main__":
    main()
