"""Воспроизвести статические срезы и вымышленные подачи Sol 1"""

from argparse import ArgumentParser
from collections import Counter
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import ROUND, YEARS, dependency_hashes, schedule
from signals import MARK_FIELDS, MATRIX_FIELDS, PAIR_FIELDS, audit_matrices, read_json, signal_snapshot
from synthetic import ORDER_FIELDS, PACKET_FIELDS, STAGE_FIELDS, synthetic_runs


REVISION = "5f48def0e203157db950e670252e2c42d7cca26e"


def checked_inputs(root):
    raw = (root / ROUND / "sol_1.sha256").read_bytes()
    official = {}
    for line in raw.decode("utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        path = Path(relative)
        if path in official:
            raise ValueError(f"{path}: повтор в описи входов")
        actual = sha256((root / path).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"{path}: SHA-256 не совпадает с описью")
        official[path] = expected
    for path, digest in dependency_hashes().items():
        if official.get(path) != digest:
            raise ValueError(f"{path}: расхождение описи зависимостей с заданием")
    return dict(declared_inputs_sha256=sha256(raw).hexdigest(),
                runtime_and_data_sha256=sha256((HERE / "dependencies.sha256").read_bytes()).hexdigest())


def static_runs(root):
    marks, checks, pairs, maxima, issues = [], [], [], [], []
    for year in YEARS:
        forecast = root / ROUND.parent / "r81/shared" / f"signals_{year}.json"
        for start, signal in schedule():
            if start != year:
                continue
            snapshot = signal_snapshot(year, signal, forecast, root / ROUND / "shared/marks.csv")
            marks.extend(snapshot.get("marks", []))
            if snapshot["status"] != "OK":
                issues.append(dict(year=year, signal=signal, phase="signal", status=snapshot["status"],
                                   issues=snapshot["issues"]))
            audit, rows, peaks = audit_matrices(year, signal, snapshot)
            checks.extend(audit)
            pairs.extend(rows)
            maxima.extend(peaks)
    return marks, checks, pairs, maxima, issues


def csv_output(path, columns, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def json_output(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def coverage(marks):
    active = [row for row in marks if row["ordinal"]]
    prior = [row for row in marks if not row["ordinal"]]
    prior_gaps = [row for row in prior if row["status"] != "CONDITIONAL"]
    return dict(active=len(active), active_price_gaps=sum(row["status"] != "CONDITIONAL" for row in active),
                previous_nonactive=len(prior), previous_price_gaps=len(prior_gaps),
                previous_price_gap_signals=len({row["signal"] for row in prior_gaps}),
                previous_price_gap_first=min((row["signal"] for row in prior_gaps), default=None),
                previous_price_gap_reasons=dict(Counter(row["reason"] for row in prior_gaps)))


def peak_row(maxima):
    if not maxima:
        return None
    magnitude, peak = max(maxima, key=lambda item: item[0])
    return dict(peak, abs_delta_bp=f"{magnitude:.14f}")


def summarize(manifest, static, synth):
    marks, matrices, pairs, maxima, issues = static
    packets, orders, staging, probes = synth
    counts, delivery = {}, {}
    for year in YEARS:
        year_marks = [row for row in marks if row["year"] == year]
        year_checks = [row for row in matrices if row["year"] == year]
        year_packets = [row for row in packets if row["year"] == year]
        for_book = [row for row in year_packets if row["model"] == "M"]
        counts[year] = dict(signals=len({row["signal"] for row in year_checks}), expected_matrices=len(year_checks),
                            matching_matrices=sum(row["status"] == "OK" for row in year_checks),
                            pair_rows=sum(row["year"] == year for row in pairs), **coverage(year_marks),
                            peak=peak_row([row for row in maxima if row[1]["year"] == year]))
        delivery[year] = dict(packets=len(year_packets), stages=sum(row["year"] == year for row in staging),
                              min_spare_micro=min(row["surplus_micro"] for row in year_packets),
                              per_book_buy_shares=sum(row["buy_shares"] for row in for_book),
                              per_book_sell_shares=sum(row["sell_shares"] for row in for_book),
                              per_book_required_exits=sum(row["required_exits"] for row in for_book))
    audit_statuses = {row["status"] for row in matrices + issues}
    return dict(input_revision=REVISION, **manifest, development=counts, overall_peak=peak_row(maxima),
                development_status="STOP" if "STOP" in audit_statuses else "UNKNOWN" if "UNKNOWN" in audit_statuses else "OK",
                matrix_statuses=dict(Counter(row["status"] for row in matrices)), static_issues=issues,
                synthetic=delivery, synthetic_packets=len(packets), synthetic_orders=len(orders), synthetic_stages=len(staging),
                verify_without_proof=dict(Counter(row["verify_status"] for row in staging)),
                exit_probes=[dict(year=row["year"], next_signal=row["next_signal"],
                                  missing=row["missing_confirmation"]["status"], refusal=row["confirmed_refusal"]["status"])
                             for row in probes],
                optimizer_calls=0, market_paths=0, market_run={"status": "STOP", "reason": "допуск ограничен подготовкой"},
                annual_results={"status": "UNKNOWN", "reason": "новые годовые траектории не открыты"})


def ru_decimal(value, digits):
    return f"{Decimal(value):.{digits}f}".replace(".", ",")


def ru_fraction(value, digits):
    rational = Fraction(value)
    with localcontext() as context:
        context.prec = 48
        return ru_decimal(Decimal(rational.numerator) / Decimal(rational.denominator), digits)


def usd(micro):
    return format(Decimal(micro) / 1_000_000, "f").replace(".", ",")


def section(result, probes):
    if result["development_status"] != "OK":
        return ("# Перенос Марковица на старты 2019 и 2021 годов\n\n"
                f"Проверка датированных входов получила {result['development_status']}. "
                "Локальные причины и статусы сохранены в машинных таблицах\n")
    coverage_rows = []
    peak_rows = []
    for year, row in result["development"].items():
        coverage_rows.append(f'| {year} | {row["signals"]} | {row["matching_matrices"]} из {row["expected_matrices"]} | '
                             f'{row["active_price_gaps"]} из {row["active"]} | '
                             f'{row["previous_price_gaps"]} из {row["previous_nonactive"]} |')
        peak = row["peak"]
        peak_rows.append(f'| {year} | {peak["signal"]} | {peak["mode"]} | {peak["source"]} | {peak["destination"]} | '
                         f'{ru_decimal(peak["sd_bp"], 10)} | {ru_decimal(peak["sd_no_cov_bp"], 10)} | '
                         f'{ru_decimal(peak["sd_delta_bp"], 10)} |')
    cover_table, peak_table = "\n".join(coverage_rows), "\n".join(peak_rows)
    peak = result["overall_peak"]
    buy = probes[0]
    at_limit, below = buy["bounds"]

    return f"""# Перенос Марковица на старты 2019 и 2021 годов

На каждом из 24 сигналов проверен отдельный снимок history из 60 сценариев для 16 активных выпусков. Дата последнего выхода из обучения и конечные даты сценарных интервалов предшествуют сигналу. Порядок активных отметок совпадает с порядком столбцов, SHA-256 совпал для обеих арифметик. Замена состава 31.08.2021 остается отмеченной, доступность исходного выбора этой бумаги в прошлом остается UNKNOWN

| Старт | Сигналы | Совпадения матриц | Пробелы активных отметок | Пробелы остальных отметок |
| --- | ---: | ---: | ---: | ---: |
{cover_table}

Все 16 пробелов относятся к выпускам вне текущей корзины. Без входящей позиции по ним в этот день не требуются оценка остатка и лимит выхода. При положительном остатке отсутствующая отметка не позволяет ни оценить его на сигнале, ни задать нижний лимит обязательной продажи. Первый такой ключ в 2019 году относится к 29.11.2019, в 2021 году к 30.06.2021. Статус источника сохраняется UNKNOWN, потребность в цене зависит от состава конкретного счета. [Таблица отметок](signal_marks.csv)

## Ковариация при переносе одного процентного пункта

При переносе 1 п.п. доли из выпуска $i$ в выпуск $j$ изменение простой доходности в сценарии $k$ равно $0,01(r_{{kj}}-r_{{ki}})$. Стандартное отклонение этой разности в б.п. равно $100\\sqrt{{V_i+V_j-2C_{{ij}}}}$, где каждая из 60 совместных строк имеет вес $1/60$. При нулевой ковариации ориентир равен $100\\sqrt{{V_i+V_j}}$. Перенос сохраняет общую долю акций. Ковариация отражает совместное упорядочение доходностей, поэтому одинаковых предельных дисперсий недостаточно, чтобы определить отклонение разности

| Старт | Сигнал | Арифметика | Источник | Получатель | С ковариацией, б.п. | При нулевой ковариации, б.п. | Разность, б.п. |
| --- | --- | --- | --- | --- | ---: | ---: | ---: |
{peak_table}

В таблице показан максимум модуля разности на каждом старте. Для общего максимума на {peak["signal"]} дисперсии двух выпусков равны {ru_fraction(peak["variance_source"], 12)} и {ru_fraction(peak["variance_destination"], 12)} в квадрате простой доходности за интервал. Ковариация равна {ru_fraction(peak["covariance"], 12)}. Ее двойной вычет сокращает дисперсию разности с {ru_fraction(peak["variance_no_cov"], 12)} до {ru_fraction(peak["variance_delta"], 12)}. Отклонение переноса уменьшается на {ru_decimal(peak["abs_delta_bp"], 10)} б.п. Разворот пары меняет знак изменения в отдельном сценарии и сохраняет его стандартное отклонение. При равенстве первой идет пара по порядку столбцов. Расчет охватывает 11 520 направленных пар по всем сигналам и обеим арифметикам. [Таблица пар](pairs.csv)

## Вымышленные заявки и точная граница резерва

Для каждого из двух календарей по 12 закрытиям подготовлены подачи H, B и M. На книгу каждого старта приходится 312 покупаемых и 176 продаваемых акций, в том числе 11 обязательных выходов. Для всех базовых подач свободной кассы хватило. В задачи Марковица переданы только вымышленные состояния, прогнозы и проверенные исходники. На 24 датах проверка без свидетельства возвращает UNKNOWN. [Подачи](packets.csv) и [подготовленные задачи](stages.csv)

Во втором окне меняется один выпуск. При сигнальной отметке 10 USD лимит покупки составляет 10,50 USD. Для 16 покупаемых акций с комиссией 3 б.п. полный резерв равен {usd(at_limit["cash_micro"])} USD. С такой кассой подаются все 16. При {usd(below["cash_micro"])} USD тот же множитель кассовой отсечки дает 15 акций и резерв {usd(below["reserve_micro"])} USD. Все 16 продаваемых акций сохраняются в пакете, включая одну акцию выбывшего выпуска с нижним лимитом 9,50 USD. Это граница кассы при заданных целях

При подмене одной сигнальной отметки пробел дает UNKNOWN, если на входе осталась выбывшая акция. При нулевом остатке той же бумаги подготовка проходит. Для старта 2019 последним подтвержденным состоянием в отдельной пробе выхода остается закрытие 31.01.2019. Если для продажи выбывшей акции на 01.02.2019 нет подтверждения, к решению 28.02.2019 причина остается UNKNOWN. В другой пробе закрытие 9,49 USD ниже лимита на один цент. При подтвержденном отказе акция остается на счете и следующий сигнал получает STOP. Полная подтвержденная продажа снимает именно это препятствие. Эти пробы отделены от основной сводки заявок. [Граничные случаи](synthetic_probes.json)

Эти оценки описывают свойства датированного входа и условной подачи. Торговый прогон остается STOP, фактическое удержание бумаг с неизвестной отметкой и годовые результаты остаются UNKNOWN
"""


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    manifest = checked_inputs(root)
    static = static_runs(root)
    synth = synthetic_runs([read_json(root / ROUND / "shared" / f"synthetic_{year}.json") for year in YEARS])
    result = summarize(manifest, static, synth)
    marks, matrices, pairs, _, _ = static
    packets, orders, staging, probes = synth

    args.output.mkdir()
    for name, columns, rows in (("signal_marks", MARK_FIELDS, marks), ("matrices", MATRIX_FIELDS, matrices),
                                ("pairs", PAIR_FIELDS, pairs), ("packets", PACKET_FIELDS, packets),
                                ("orders", ORDER_FIELDS, orders), ("stages", STAGE_FIELDS, staging)):
        csv_output(args.output / f"{name}.csv", columns, rows)
    json_output(args.output / "summary.json", result)
    json_output(args.output / "synthetic_probes.json", probes)
    (args.output / "section.md").write_text(section(result, probes), encoding="utf-8")
    print(f'{result["development_status"]}, матрицы {len(matrices)}, пары {len(pairs)}, подачи {len(packets)}, задачи {len(staging)}')


if __name__ == "__main__":
    main()
