"""Публичный повтор R108 Sol 4 по двум закрепленным таблицам."""

import argparse
import csv
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from price_coverage import ALL, CALENDAR, COUNTS, HORIZONS, KNOWN_SIZE, THRESHOLDS, analyze

R108 = Path("research/hq_reviews/r108")
BASE = "4ec07aa85de147d61ef600b8871ab3138ecef435"
PEAK_FIELDS = (
    "years", "rank", "unknown_months", "scope", "return_month", "signal", "full", "signed", "quote_gain",
    "ex1_quote_gain", "ex2_quote_gain", "ex3_quote_gain",
)


def _decimal_count(field, value):
    if value in (None, "", "UNKNOWN"):
        return None
    if not value.isascii() or not value.isdigit():
        raise ValueError(f"STOP недопустимый счетчик {field}")
    return int(value)


def read_rows(path, *, grouped=False):
    numeric = (*COUNTS, "exchange") if grouped else (*COUNTS, "ex1", "ex2", "ex3")
    keys = ("signal", "size", "status") if grouped else ("signal", "return_month", "status")
    with path.open(newline="", encoding="utf-8") as file:
        for record in csv.DictReader(file):
            yield {
                **{name: record.get(name) for name in keys},
                **{name: _decimal_count(name, record.get(name)) for name in numeric},
            }


def write_table(out, name, rows):
    fields = list(rows[0]) if rows else PEAK_FIELDS
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: "UNKNOWN" if value is None else value for name, value in row.items()})


def _integer(value):
    return f"{value:,}".replace(",", " ") if value is not None else "UNKNOWN"


def _percent(ratio):
    return f"{float(100 * Fraction(ratio)):.2f}".replace(".", ",") + "%" if ratio is not None else "UNKNOWN"


def _share(numerator, denominator):
    return _percent(Fraction(numerator, denominator)) if numerator is not None and denominator else "UNKNOWN"


def _row(*values):
    return "| " + " | ".join(str(value) for value in values) + " |"


def _switch_text(row):
    lower, upper = row["switch_months_lower"], row["switch_months_upper"]
    return _integer(lower) if lower == upper else f"{_integer(lower)} - {_integer(upper)}"


def make_summary(tables, root):
    manifest = R108 / "sol_4.sha256"
    market = {(row["years"], row["size"]): row for row in tables["breakdown"] if row["exchange"] == "ALL"}
    month_minima = []
    for years in HORIZONS:
        for scope in (ALL[1], KNOWN_SIZE[1]):
            block = [row for row in tables["monthly"] if row["scope"] == scope][-12 * years:]
            values = {}
            dates = {}
            for field in ("positive", "full", "signed"):
                series = [row[field] for row in block]
                values[field] = min(series) if all(value is not None for value in series) else None
                dates[field] = [row["return_month"] for row in block
                                if values[field] is not None and row[field] == values[field]]
            month_minima.append({"years": years, "scope": scope, "minimum": values, "return_months": dates})
    return {
        "base_sha": BASE, "source_manifest": manifest.as_posix(),
        "source_manifest_sha256": hashlib.sha256((root / manifest).read_bytes()).hexdigest(),
        "python": "CPython 3.13", "calendar": {"first": CALENDAR[0], "last": CALENDAR[-1], "months": len(CALENDAR)},
        "unit": "PERMNO_SIGNAL_MONTH", "lookback_sessions": 253,
        "archive_scope": "FIXED_SECONDARY_PROJECTION", "point_in_time_vendor_availability": "UNKNOWN",
        "execution_price": "UNKNOWN", "order_book_depth_and_slippage": "UNKNOWN",
        "wide_market_run": "STOP", "wide_market_account_years": 0,
        "market": [market[years, scope] for years in HORIZONS for scope in ("ALL", "KNOWN", "UNKNOWN")],
        "minimum_by_signal": month_minima,
        "thresholds": tables["thresholds"],
        "peak_months": [row for row in tables["peaks"] if row["rank"] == 1],
    }


def render_section(summary, tables):
    if any(row["status"] != "OK" or row["bounds_status"] != "OK" for row in tables["breakdown"]):
        return (
            "# Ширина ценовой истории по площадкам и размеру выпусков США\n\n"
            "Полнота хотя бы одного разреза UNKNOWN. Доступные численности и границы сохранены "
            "в [разложении](breakdown.csv). Зависимые выводы о ширине остаются UNKNOWN. "
            "Рыночный расчет STOP\n"
        )
    rows = {(r["years"], (r["exchange"], r["size"])): r for r in tables["breakdown"]}
    runs = {(r["years"], r["scope"], r["threshold"]): r for r in tables["thresholds"]}
    minima = {(r["years"], r["scope"]): r["minimum"] for r in summary["minimum_by_signal"]}
    largest = {(r["years"], r["scope"]): r for r in summary["peak_months"]}
    market_table, repair_table, thresholds_table, peaks_table = [], [], [], []
    for years in HORIZONS:
        r = rows[years, ALL]
        market_table.append(_row(years, *map(_integer, (
            r["n"], r["positive"], r["full"], r["signed"], r["signal_deficit"], r["history_deficit"],
        )), _percent(r["full_rate_exact"]), _percent(r["signed_rate_exact"])))
        repair_table.append(_row(years, *map(_integer, (
            r["quote_gain"], r["gap1"], r["strict_one_gap_cap"],
            r["signal_gap1_lower"], r["signal_gap1_upper"],
            r["quote_gap1_overlap_lower"], r["quote_gap1_overlap_upper"],
        ))))
        base_min = minima[years, ALL[1]]
        known_min = minima[years, KNOWN_SIZE[1]]
        thresholds_table.append(_row(years, _integer(base_min["full"]), _integer(base_min["signed"]),
                                     _integer(known_min["signed"]),
                                     *(_switch_text(runs[years, ALL[1], t]) for t in THRESHOLDS),
                                     *(_switch_text(runs[years, KNOWN_SIZE[1], t]) for t in THRESHOLDS)))
        peak = largest.get((years, ALL[1]))
        if peak is not None:
            peaks_table.append(_row(years, peak["return_month"], *map(_integer, (
                peak["full"], peak["signed"], peak["quote_gain"],
                peak["ex1_quote_gain"], peak["ex2_quote_gain"], peak["ex3_quote_gain"],
            ))))

    first = rows[25, ALL]
    known = rows[25, KNOWN_SIZE]
    missing_size = rows[25, ("ALL", "UNKNOWN")]
    market50 = rows[50, ALL]
    known50 = rows[50, KNOWN_SIZE]
    quote_at_signal = first["signal_quote_gain_lower"]
    quote_gain = first["quote_gain"]
    quote_in_history = quote_gain - quote_at_signal if quote_gain is not None and quote_at_signal is not None else None
    small = rows[25, (3, "SMALL")]
    by_exchange = []
    for exchange, label in ((1, "NYSE"), (2, "AMEX/NYSE MKT"), (3, "NASDAQ")):
        row = rows[25, (exchange, "ALL")]
        by_exchange.append(_row(label, *map(_integer, (
            row["n"], row["deficit"], row["signal_deficit"], row["history_deficit"], row["quote_gain"],
        )), _percent(row["deficit_share_exact"]), _percent(row["quote_gain_share_exact"])))
    t50 = runs[50, ALL[1], 3000]
    t50_known = runs[50, KNOWN_SIZE[1], 3000]
    mkt = "\n".join(market_table)
    repair = "\n".join(repair_table)
    site = "\n".join(by_exchange)
    threshold_rows = "\n".join(thresholds_table)
    peak_rows = "\n".join(peaks_table)

    return f"""# Ширина ценовой истории по площадкам и размеру выпусков США

Единица анализа - пара выпуска PERMNO и месячного сигнала. Каждое окно заканчивается декабрем 2021 в шкале месяца управления. На сигнале кандидаты имеют SHRCD 10 или 11 и EXCHCD 1, 2 или 3. Размер - номинальная стоимость выпуска по положительному PRC и положительному SHROUT. Нижняя граница MID составляет 300 млн USD, LARGE начинается с 2 млрд USD. При неполноте полей используется отдельная корзина UNKNOWN

## Где теряется ширина

На сигнале positive требует положительного PRC. Строгий full требует положительных PRC в каждой из 253 сессий XNYS, включая сигнал. Вариант signed требует 253 ненулевых PRC и допускает отрицательные котировочные оценки. Разность n − full раскладывается на n − positive с неположительным или отсутствующим PRC сигнала и positive − full с положительным сигналом и разрывом ранее. Доли получены делением сумм по парам на общее n

| Лет | Кандидаты n | Positive | Full | Signed | Проблема на сигнале | Проблема в истории при positive | Full / n | Signed / n |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{mkt}

За 25 лет {_integer(first["history_deficit"])} из {_integer(first["deficit"])} потерянных пар ({_share(first["history_deficit"], first["deficit"])}) имели положительную цену сигнала. На малые выпуски NASDAQ приходится {_integer(small["deficit"])} пар дефицита ({_percent(small["deficit_share_exact"])}) и {_integer(small["quote_gain"])} пар прибавки signed ({_percent(small["quote_gain_share_exact"])}). Это самая крупная ячейка на 25-летнем окне по обоим счетчикам

| Площадка, 25 лет | n | Дефицит | На сигнале | В истории | Прибавка signed | Доля дефицита | Доля прибавки |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{site}

Полные разрезы даны в [таблице корзин](groups.csv) и [разложении](breakdown.csv). В [годовых результатах](annual.csv) знаменатель указан для каждой корзины, включая явный ноль для наблюденной пустой группы

## Котировочные оценки и ремонт одного пробела

| Лет | Точная прибавка signed | Ровно один пробел G | Потолок full + G | Восстановится при ремонте сигнала, от | До | Из G уже в signed, от | До |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{repair}

Политика ремонта допускает максимум одно восстановленное положительное наблюдение на историю. Если все одиночные пробелы G устранены, число полных историй достигает потолка full + G. Для ремонта только на сигнале в каждой корзине и месяце размер искомого пересечения лежит от max(0, G − (positive − full)) до min(G, n − positive). Границы суммируются по корзинам и датам. На 25 годах из {_integer(first["gap1"])} случаев с одним пробелом лишь {_integer(first["signal_gap1_lower"])} пришлись на сигнал. Остальные требуют восстановления ранней цены

Для пересечения G с прибавкой Q = signed − full общая база равна n − full. Нижняя граница max(0, G + Q − (n − full)), верхняя min(G, Q). Например, у трех выпусков с положительным сигналом в одном варианте есть один отрицательный PRC у первого и по два нулевых у остальных. Во втором варианте у первого отсутствует одна цена, у второго две отрицательные и у третьего две нулевые. Все остальные PRC положительные. В обоих случаях значения n, positive, full, signed, G равны 3, 3, 0, 1, 1. В первом пересечение равно 1, во втором 0. Края достигаются на уровне численностей корзины и даты. Суммы ограничивают варианты при неизвестном соответствии выпусков между датами

Совместный учет signed и ремонта G на 25 годах дает от {_integer(first["signed_plus_strict_gap1_lower"])} до {_integer(first["signed_plus_strict_gap1_upper"])} пар при полном устранении одиночных пробелов строгого правила. Пересечение вычитается один раз. Для поиска одного пропуска уже в ненулевых PRC потребовалось бы отдельное разбиение

## Чувствительность к размеру UNKNOWN

Положительный PRC требуется для вычисления размера, поэтому каждый неположительный или пустой PRC сигнала относится к UNKNOWN. Теоретически положительный PRC также попадает в UNKNOWN при неизвестном или неположительном SHROUT. В этом 25-летнем срезе у UNKNOWN всего {_integer(missing_size["n"])} пар, из них {_integer(missing_size["negative"])} с отрицательным PRC, {_integer(missing_size["zero"])} с нулем, {_integer(missing_size["blank"])} без PRC и {_integer(missing_size["positive"])} с положительным PRC

В signed из проблемных сигналов могут войти только отрицательные котировки. Число таких пар в каждой корзине ограничено снизу max(0, Q − (positive − full)), сверху min(Q, negative). На 25 годах обе границы совпали. Из {_integer(quote_gain)} дополнительных пар {_integer(quote_at_signal)} пришлись на отрицательную котировку на сигнале и {_integer(quote_in_history)} на положительный сигнал с котировочной оценкой в истории

Исключение UNKNOWN оставляет на 25 годах {_integer(known["n"])} пар. Доля full меняется с {_percent(first["full_rate_exact"])} до {_percent(known["full_rate_exact"])}, его числитель равен {_integer(known["full"])} в обоих расчетах. Прибавка signed уменьшается с {_integer(first["quote_gain"])} до {_integer(known["quote_gain"])}. На 50 годах доля full меняется с {_percent(market50["full_rate_exact"])} до {_percent(known50["full_rate_exact"])}. Повышение доли full обусловлено составом знаменателя и отражает отбор по полям текущей цены и числа акций

## Когда меняется проверка ширины

Смена результата - месяц, где full ниже порога, а signed его достигает. В таблице минимум числа выпусков на сигнал и число таких месяцев. Два набора пороговых столбцов относятся ко всем кандидатам и только к выпускам с известным размером

| Лет | Минимум full | Минимум signed | Минимум signed без UNKNOWN | Все 1000 | Все 2000 | Все 3000 | Без UNKNOWN 1000 | Без UNKNOWN 2000 | Без UNKNOWN 3000 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{threshold_rows}

| Лет | Месяц максимальной прибавки | Full | Signed | Прибавка | NYSE | AMEX/NYSE MKT | NASDAQ |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
{peak_rows}

На 50 годах порог 3 000 меняет исход в {_switch_text(t50)} месяцах. Прибавка NASDAQ в парах на этих датах составляет {_integer(t50['ex3_gain_on_switches_observed'])}. Если убрать только эту прибавку, в {_integer(t50['ex3_necessary_on_switches_observed'])} месяцах ширина снова опустится ниже порога. После исключения UNKNOWN смен остается {_switch_text(t50_known)}. Вклады площадок в число переключений могут перекрываться. [Пороги](thresholds.csv), [крупнейшие месяцы](peaks.csv) и [помесячная сверка](monthly.csv)

## Как использовать отметки

В программе хранить знак исходного PRC, тип отметки, идентификатор выпуска, дату наблюдения, базу цены, версию и время доступности. Котировочное значение с известным происхождением можно хранить как отдельную отметку для проверки покрытия и, при подтвержденной базе цены, для оценки. Для цены сделки нужны запись о сделке с площадкой, временем и условием, а для исполнения конкретной заявки еще и подтверждение количества по этой заявке. Для оценки стакана и проскальзывания нужны наблюдения глубины и фактического исполнения. По этому агрегату цена сделки, объем и проскальзывание остаются UNKNOWN

Это проверка наблюдаемости на закрепленной вторичной копии. Историческая доступность версии, сопоставимость цен после корпоративных событий и пригодность меток для обучения остаются UNKNOWN. Пройденных программой лет на широком рынке в R108 нет, рыночный расчет STOP. [Описание источника](../../../README.md#происхождение-и-поля)
"""


def run(root, out):
    tables = analyze(
        read_rows(root / R108 / "shared/months.csv"),
        read_rows(root / R108 / "reference/groups.csv", grouped=True),
    )
    summary = make_summary(tables, root)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        write_table(out, name, rows)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(render_section(summary, tables), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
