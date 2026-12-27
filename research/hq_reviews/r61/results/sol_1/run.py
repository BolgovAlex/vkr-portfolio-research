"""Контроль пилота и независимая сверка квартальных показателей"""

import argparse
import csv
from decimal import Decimal, localcontext
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r61.results.sol_1.adapter import (
    BOOKS, LOG_FIELDS, MICRO, PAIRS, SCHEDULE, SCHEDULE_HASH, Day, Refusal, Trades, calendar, measure,
    metrics, number, one_book, require, serial,
)
from research.hq_reviews.r61.results.sol_1.fixtures import fixture, write_rows


BASE = "8edb55807aa2eab9f58d904fee6d134ae29f5af6"
R59 = "research/hq_reviews/r59"
R60 = "research/hq_reviews/r60"
R61 = "research/hq_reviews/r61"
MANIFEST = "research/hq_reviews/r58/inputs/manifest.csv"
PILOT = "research/hq_reviews/r25/pilot/nominal"
QUARTER = f"{R60}/study"
PILOT_END, QUARTER_END = "2020-02-03", "2020-03-31"
LISTS = {
    f"{R59}/kit.sha256": "c8cc6a6221f42f938a44846f5f8c404b6372ae31af18eed5d28e8332f999f9e2",
    f"{R60}/kit.sha256": "5adf8404e565e898d5f4661719dd5a2906860c5203a051e88c5cd72f59f376bf",
    f"{R61}/kit.sha256": "c5c04a778f848216c60fbe5f6b1944201350c98c01273954c8345c851374f074",
}


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def checked_hash(path, digest):
    file = ROOT / path
    require(file.is_file(), path, "нет закрепленного файла", "UNKNOWN")
    require(file.resolve() == file and sha256(file.read_bytes()).hexdigest() == digest, path, "отличается SHA-256")


def input_versions():
    listings = {}
    for path, digest in LISTS.items():
        checked_hash(path, digest)
        entries = [line.split("  ", 1) for line in (ROOT / path).read_text().splitlines()]
        manifest = {file: sha for sha, file in entries}
        require(len(manifest) == len(entries), path, "повтор файла")
        listings[path] = manifest
    old = listings[f"{R59}/kit.sha256"]
    checked_hash(MANIFEST, old[MANIFEST])
    archived = {r["path"]: r["sha256"] for r in read_csv(ROOT / MANIFEST)}
    checked = {
        **LISTS, MANIFEST: old[MANIFEST], SCHEDULE: old[SCHEDULE],
        **{path: listings[f"{R60}/kit.sha256"][path] for path in
           (f"{QUARTER}/daily.csv", f"{QUARTER}/quarter.csv", f"{QUARTER}/pairs.csv", f"{R60}/QUARTER.md")},
        **{path: listings[f"{R61}/kit.sha256"][path] for path in (f"{R61}/CONTRACT.md", f"{R61}/HQ_REVIEW_R61.md")},
        **{path: archived[path] for path in (f"{PILOT}/{m}/{table}.csv" for m in BOOKS for table in ("daily", *LOG_FIELDS))},
    }
    require(checked[SCHEDULE] == SCHEDULE_HASH, SCHEDULE, "разные хеши календаря")
    for path, digest in checked.items():
        checked_hash(path, digest)
    return checked


def quarter_from_published():
    """Использовать раздельно опубликованные уровни и проводки, без чтения пилота"""
    calendar_dates, signals = calendar()
    dates = [d for d in calendar_dates if d <= QUARTER_END]
    key_map = {}
    for row in read_csv(ROOT / QUARTER / "daily.csv"):
        key = (row["model"], row["date"])
        require(key not in key_map, "/".join(key), "повтор опубликованного закрытия")
        key_map[key] = row
    require(set(key_map) == {(m, d) for m in BOOKS for d in dates}, "quarter/daily", "неполный календарь 62 переходов")
    panel: dict[str, dict[str, Day]] = {m: {} for m in BOOKS}
    activity: dict[str, dict[str, Trades]] = {m: {} for m in BOOKS}
    earnings = {}
    for m in BOOKS:
        for i, d in enumerate(dates):
            key = f"quarter/{m}/{d}"
            row = key_map[m, d]
            nav, equity, price, buy, sell, fee, earned = (number(row[k], key) for k in (
                "nav", "equity", "price", "buy", "sell", "fee", "earned",
            ))
            require(nav > 0 and min(equity, buy, sell, fee, earned) >= 0, key, "неверный уровень или поток")
            panel[m][d] = Day(nav, equity)
            if i:
                prev = panel[m][dates[i - 1]]
                require(price == equity - prev.equity - buy + sell, key, "ценовой вклад не восстановлен")
                require(nav - prev.nav == price + earned - fee, key, "баланс NAV не восстановлен")
                earnings[m, d] = earned
                activity[m][d] = Trades(buy, sell, fee)
            else:
                require(price == buy == sell == fee == earned == 0, key, "ненулевые начальные проводки")
    accounts, pairs, errors = metrics(dates, signals, panel, activity, earnings)
    require(not errors, "quarter", "найдены противоречия дневной декомпозиции")
    return dates, accounts, pairs, panel, activity, earnings


def decimal_fraction(value):
    return Decimal(value.numerator) / Decimal(value.denominator)


def validate_quarter(dates, quarterly, pairs, panel, trades, earned):
    checks = []
    seen = set()
    whole_span = (dates[0], dates[-1])
    expected_spans = {(window["start"], window["end"]) for window in pairs["B-M"]["windows"]} | {whole_span}
    for row in read_csv(ROOT / QUARTER / "quarter.csv"):
        model, start, end = (row[k] for k in ("model", "start", "end"))
        key = f"quarter/{model}/{start}/{end}"
        require(model in BOOKS and (start, end) in expected_spans and (model, start, end) not in seen,
                key, "лишний или повторный интервал")
        seen.add((model, start, end))
        window = [day for day in dates if start <= day <= end]
        result = quarterly[model] if (start, end) == whole_span else one_book(
            window, panel[model], trades[model], {day: earned[model, day] for day in window[1:]},
        )
        exact_fields = {
            "sessions": result["transitions"], "start_micro": result["start_nav_micro"], "end_micro": result["end_nav_micro"],
            "price_micro": result["price_micro"], "earned_micro": result["earned_micro"], "fee_micro": result["commission_micro"],
            "buy_micro": result["buy_micro"], "sell_micro": result["sell_micro"],
        }
        require(all(value == number(row[field], f"{key}/{field}") for field, value in exact_fields.items()),
                key, "опубликованные суммы или число переходов отличаются")
        require((row["peak"], row["bottom"]) == (result["peak"], result["trough"]), key, "другие даты просадки")
        with localcontext() as ctx:
            ctx.prec = 70
            dd = decimal_fraction(result["drawdown"]) * 100
            turnover = decimal_fraction(result["gross_turnover_micro"] / panel[model][dates[0]].nav) * 100
            expected = (Decimal(row["log_bp"]), Decimal(row["drawdown_pct"]), Decimal(row["gross_turnover_pct"]))
            actual = (result["log_growth_bp"], dd, turnover)
            require(all(abs(a - b) <= Decimal("5.000000001e-9") for a, b in zip(actual, expected, strict=True)),
                    key, "логарифм, просадка или оборот отличаются от округления публикации")
        checks.append(dict(model=model, start=start, end=end, measured_log_bp=actual[0], published_log_bp=expected[0],
                           measured_drawdown_pct=dd, published_drawdown_pct=expected[1], measured_turnover_pct=turnover,
                           published_turnover_pct=expected[2], peak=result["peak"], trough=result["trough"], status="OK"))
    require(seen == {(model, a, b) for model in BOOKS for a, b in expected_spans}, "quarter", "неполная сводка квартала")

    pair_seen = set()
    pair_checks = []
    for row in read_csv(ROOT / QUARTER / "pairs.csv"):
        pair, a, b = (row[k] for k in ("pair", "start", "end"))
        key = f"quarter/{pair}/{a}/{b}"
        require(pair in pairs and (a, b) in expected_spans and (pair, a, b) not in pair_seen, key, "лишний или повторный интервал")
        pair_seen.add((pair, a, b))
        summary = pairs[pair]
        part = summary if (a, b) == whole_span else next(window for window in summary["windows"]
                                                         if (window["start"], window["end"]) == (a, b))
        fields = {"price_micro": "price_gap_micro", "earned_micro": "earned_gap_micro", "fee_micro": "commission_gap_micro"}
        require(all(part[field] == number(row[legacy], key) for legacy, field in fields.items()),
                key, "парные вклады отличаются от опубликованных")
        change_gap = part["final_nav_gap_micro"] if (a, b) == whole_span else part["change_gap_micro"]
        log_value, publication = part["log_growth_gap_bp"], Decimal(row["log_gap_bp"])
        require(change_gap == number(row["change_gap_micro"], key)
                and abs(log_value - publication) <= Decimal("5.000000001e-9"), key, "парная денежная или логарифмическая разность")
        pair_checks.append(dict(pair=pair, start=a, end=b, measured_log_bp=log_value, published_log_bp=publication, status="OK"))
    require(pair_seen == {(pair, a, b) for pair in pairs for a, b in expected_spans}, "quarter/pairs", "неполная парная сводка")
    return checks, pair_checks


def synthetic_controls():
    result = {}
    with TemporaryDirectory() as temp:
        scratch = Path(temp)
        dates, _ = calendar()
        for label, kwargs, expected_status, common in (
            ("FULL", {}, "OK", dates[-1]),
            ("MISSING_DAY", {"omitted": ("B", dates[10])}, "UNKNOWN", dates[9]),
            ("UNEQUAL_ENDS", {"truncated": ("M", dates[-3])}, "UNKNOWN", dates[-3]),
        ):
            place = scratch / label
            fixture(place, **kwargs)
            report = measure(place, dates[-1])
            require(report["status"] == expected_status and report["last_common"] == common,
                    f"synthetic/{label}", "ожидаемый общий префикс не подтвержден")
            result[label] = dict(scope="SYNTHETIC_ONLY", requested_end=dates[-1], common=common, status=report["status"],
                                 transitions=report["accounts"]["H"]["transitions"], issues=report["issues"])
    return result


def usd_exact(value):
    return None if value is None else serial(F(value) / MICRO)


def emit_tables(out, reports):
    books, daily, pairs, windows, thresholds = [], [], [], [], []
    for scope, (accounts, comparisons) in reports.items():
        for model, report in accounts.items():
            books.append(dict(scope=scope, model=model, **{k: v for k, v in report.items() if k != "daily"}))
            daily.extend(dict(scope=scope, model=model, **row) for row in report["daily"])
        for pair, report in comparisons.items():
            summary = {k: v for k, v in report.items() if k not in ("windows", "break_even")}
            for field in ("gross_turnover_gap", "commission_effect", "additional_1bp_effect", "final_nav_gap"):
                summary[f"{field}_usd"] = usd_exact(summary[f"{field}_micro"])
            pairs.append(dict(scope=scope, pair=pair, **summary))
            windows.extend(dict(scope=scope, pair=pair, **row) for row in report["windows"])
            thresholds.append(dict(scope=scope, pair=pair, **report["break_even"]))
    for filename, rows in (("books.csv", books), ("daily.csv", daily), ("pairs.csv", pairs), ("pair_windows.csv", windows)):
        write_rows(out / filename, tuple(rows[0]), serial(rows))
    write_json(out, "break_even.json", thresholds)


def write_json(out, name, value):
    (out / name).write_text(json.dumps(serial(value), indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def human(value, digits=2):
    with localcontext() as ctx:
        ctx.prec = 60
        x = decimal_fraction(F(value))
        return format(x, f",.{digits}f").replace(",", " ").replace(".", ",")


def thesis_section(quarter):
    b_m = quarter["B-M"]
    lines = []
    for a, b in PAIRS:
        compare = quarter[f"{a}-{b}"]
        numbers = (F(compare["final_nav_gap_micro"]) / MICRO, F(compare["commission_effect_micro"]) / MICRO,
                   compare["break_even"]["additional_fee_bp"])
        lines.append(f"| {a} минус {b} | " + " | ".join(human(value) for value in numbers) + " |")
    tab = "\n".join(lines)
    february, march = b_m["windows"][1:]
    return f"""## Как оборот повлиял на разрыв итоговой стоимости за квартал

В условном расчете на данных разработки США Келли с бустингом завершил первый квартал 2020 года с капиталом на {human(b_m['final_nav_gap_micro'] / MICRO)} USD выше календарного Марковица. На сохраненных сделках его оборот был выше на {human(b_m['gross_turnover_gap_micro'] / MICRO)} USD. При комиссии 3 базисных пункта за покупку или продажу разница оборотов уменьшила преимущество на {human(b_m['commission_gap_micro'] / MICRO)} USD. Конечная стоимость счета уже включает эти расходы

| Сравнение | Разность стоимости, USD | Вклад уплаченной комиссии, USD | Дополнительная ставка равенства, б.п. |
|---|---:|---:|---:|
{tab}

B обозначает Келли с бустингом, H - Келли с историческим прогнозом, M - календарный Марковиц. Парная разность накопленного логарифмического роста складывается из вкладов отдельных интервалов между решениями. В феврале B прибавил к сравнению с M {human(february['log_growth_gap_bp'])} б.п., в марте вклад составил {human(march['log_growth_gap_bp'])} б.п. Дневная просадка измеряется от предыдущего пика каждой книги и характеризует другой аспект результата

Граница равенства получена из разности конечных стоимостей и разности валовых оборотов. Каждый дополнительный базисный пункт сокращал бы преимущество B перед M на {human(-b_m['additional_1bp_effect_micro'] / MICRO, 6)} USD на фиксированных исполнениях. При изменении торговых издержек на момент решения могли бы измениться целевые веса, кассовый резерв и сами исполнения. Фактическое проскальзывание требует наблюдений цены исполнения и отдельного ценового ориентира
"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    if args.root.resolve() != ROOT:
        parser.error("укажите корень репозитория этого расчета")
    args.out.mkdir(parents=True, exist_ok=False)
    out = args.out
    receipt = dict(base_revision=BASE, scope="STATIC_CONTROL", annual_authorization="NOT_GRANTED", annual_slots=72,
                   annual_trajectory="UNKNOWN", submission="STOP", real_slippage="UNKNOWN")
    try:
        pins = input_versions()
        pilot = measure(ROOT / PILOT, PILOT_END)
        require(pilot["status"] == "OK" and pilot["last_common"] == PILOT_END, f"pilot/{PILOT_END}",
                str(pilot.get("issues")), pilot["status"])
        require(sum(pilot["accounts"][model]["filled"] for model in BOOKS) == 64, "pilot/fills", "не совпали 64 исполнения")
        dates, quarter, comparisons, panel, trades, earned = quarter_from_published()
        checks, pair_checks = validate_quarter(dates, quarter, comparisons, panel, trades, earned)
        synthetic = synthetic_controls()
        emit_tables(out, {"PILOT_THROUGH_0203": (pilot["accounts"], pilot["pairs"]), "PUBLISHED_QUARTER": (quarter, comparisons)})
        write_rows(out / "quarter_checks.csv", tuple(checks[0]), serial(checks))
        write_rows(out / "quarter_pair_checks.csv", tuple(pair_checks[0]), serial(pair_checks))
        write_json(out, "input_versions.json", dict(base_revision=BASE, python="CPython 3.13", sha256=pins))
        write_json(out, "synthetic_controls.json", synthetic)
        (out / "section.md").write_text(thesis_section(comparisons), encoding="utf-8")
        write_json(out, "receipt.json", dict(**receipt, status="OK", pilot_end=pilot["last_common"], pilot_fills=64,
                                            pilot_dividend_postings="UNKNOWN", pilot_diagnostics=pilot["diagnostics"],
                                            quarter_end=QUARTER_END, quarter_transitions=len(dates) - 1,
                                            quarter_checks=len(checks), quarter_pair_checks=len(pair_checks),
                                            quarter_order_level_counts="UNKNOWN"))
    except Refusal as error:
        write_json(out, "receipt.json", dict(**receipt, status=error.status, issues=[error.issue]))
        return 2 if error.status == "STOP" else 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
