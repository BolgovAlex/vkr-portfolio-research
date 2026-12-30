"""Публичный повтор R112 Sol 4 по закрепленным таблицам США."""

import argparse
import csv
import gzip
import hashlib
import json
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import METHODS, analyze

R112 = Path("research/hq_reviews/r112")
PRESENCE = Path("research/hq_reviews/r111/shared/presence.csv")
BASE = "a0c04a8bc9978f63d00a3e11e673275a54c4836a"
CSV_NAMES = ("frequency", "calibration", "calibration_summary", "multiplicity", "presence_by_date", "presence_summary")


def read_rows(path, integers=(), floats=()):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as file:
        for record in csv.DictReader(file):
            result = {}
            for field, cell in record.items():
                if cell in ("", None):
                    result[field] = None
                else:
                    try:
                        result[field] = int(cell) if field in integers else float(cell) if field in floats else cell
                    except (TypeError, ValueError) as error:
                        raise ValueError(f"STOP недопустимое числовое поле {field}") from error
            yield result


def _scalar(value):
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else float(value)
    return value


def _machine(value):
    if isinstance(value, dict):
        return {key: _machine(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_machine(item) for item in value]
    return _scalar(value)


def write_csv(out, name, rows, *, exact=False):
    fractions = {field for row in rows for field, value in row.items() if isinstance(value, Fraction)} if exact else set()
    fields = (*rows[0], *(f"{field}_exact" for field in rows[0] if field in fractions))
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            vals = {field: _scalar(value) for field, value in row.items()}
            if exact:
                vals.update({f"{field}_exact": str(row[field]) if row[field] is not None else None
                             for field in row if field in fractions})
            writer.writerow(vals)


def build(root):
    base = root / R112
    return analyze(
        read_rows(base / "frame/thresholds.csv.gz", ("t", "slot", "k", "hits"), ("threshold",)),
        read_rows(base / "frame/pairs.csv.gz", ("t", "k", "i", "j", *METHODS)),
        read_rows(base / "shared/outcomes.csv", ("t",), ("value",)),
        read_rows(root / PRESENCE, ("t", "present_next")),
    )


def summarize(tables, root):
    manifest = R112 / "sol_4.sha256"
    return {
        "base_sha": BASE, "source_manifest": manifest.as_posix(),
        "source_manifest_sha256": hashlib.sha256((root / manifest).read_bytes()).hexdigest(),
        "python": "CPython 3.13", "evidence": "US_DEVELOPMENT_ARCHIVE",
        "frequency_rows": len(tables["frequency"]), "unique_outcome_states": tables["states"],
        "calibration": tables["calibration_summary"], "multiplicity_k6": tables["at_least_four"],
        "presence": tables["presence_summary"], "next_presence_right_edge": "UNKNOWN",
        "right_edge": tables["right_edge"], "example": tables["example"],
        "reason_for_absence": "UNKNOWN", "real_execution": "UNKNOWN",
        "market_run": "STOP", "training_run": "STOP", "market_years_completed": 0,
    }


def _int(n):
    return f"{n:,}".replace(",", " ")


def _fmt(value, *, digits=4, percentage=True, signed=False):
    if value is None:
        return "UNKNOWN"
    f = Fraction(value) * (100 if percentage else 1)
    decimal = Decimal(f.numerator) / Decimal(f.denominator)
    pattern = f"{'+' if signed else ''},.{digits}f"
    return format(decimal, pattern).replace(",", " ").replace(".", ",")


def _range(low, high, *, signed=False):
    return f"{_fmt(low, signed=signed)} до {_fmt(high, signed=signed)}"


def _row(*values):
    return "| " + " | ".join(str(value) for value in values) + " |"


def render_section(summary):
    cal = [row for row in summary["calibration"] if row["k"] == 6]
    presence = [row for row in summary["presence"] if row["k"] == 6]
    joint_table, preds_table = [], []
    for row in cal:
        joint_table.append(_row(row["group"], f"{_int(row['hit'])}/{_int(row['known_slots'])}",
                                _fmt(row["single_observed"]), _range(row["single_full_lower"], row["single_full_upper"]),
                                f"{_int(row['joint'])}/{_int(row['known_pairs'])}", _fmt(row["joint_observed"]),
                                _range(row["joint_full_lower"], row["joint_full_upper"])))
        for method in METHODS:
            preds_table.append(_row(row["group"], method, _fmt(row[f"{method}_forecast_full"]),
                                    _fmt(row[f"{method}_forecast_observed"]), _fmt(row[f"{method}_gap_observed"], signed=True),
                                    _range(row[f"{method}_gap_full_lower"], row[f"{method}_gap_full_upper"], signed=True)))

    mult_table = [_row(r["group"], r["fully_observed_dates"], r["min_dates_with_at_least_4"],
                       r["max_dates_with_at_least_4"], f"{r['max_hit_lower']} до {r['max_hit_upper']}")
                  for r in summary["multiplicity_k6"]]
    presence_table = [
        _row(r["group"], r["dates_compared"], _int(r["excluded_observed_price_pairs"]), _int(r["excluded_missing_price_pairs"]),
             _int(r["kept_missing_price_pairs"]),
             _range(r["missing_price_change_lower"], r["missing_price_change_upper"], signed=True),
             _fmt(r["selection_change_observed"], signed=True),
             _range(r["selection_change_full_equal_lower"], r["selection_change_full_equal_upper"], signed=True))
        for r in presence
    ]
    example = summary["example"]
    left, right = example["members"]
    at_edge = [row for row in summary["right_edge"] if row["k"] == 6]
    edge_text = ", ".join(f"{r['group']} {r['all_joint']}/{r['all_observed_pairs']}" for r in at_edge)
    raw = "\n".join(joint_table)
    predicted = "\n".join(preds_table)
    multi = "\n".join(mult_table)
    selection = "\n".join(presence_table)
    return f"""# Калибровка совместного ценового хвоста на данных разработки США

Из 300 календарных сигналов готовы 175, с мая 2007 по ноябрь 2021. Составы FIRST и LAST содержат по 16 выпусков, пороги и четыре прогноза закреплены заранее по 60 прошлым наблюдениям. При k = 6 событие у выпуска происходит, если следующее изменение скорректированной цены не выше шестого прошлого значения. Равенство входит в событие. Используются также k = 3 и 12

На {_int(sum(summary['unique_outcome_states'].values()))} разных парах «сигнал и выпуск» наблюдаются {_int(summary['unique_outcome_states']['KNOWN'])} ценовых исходов. Остальные 16 ценовых исходов остаются UNKNOWN. В силу общего состава на первой дате знаменатели внутри групп показаны отдельно

## Одиночные и совместные попадания

При a известных индикаторах из d, h попаданиях и u = d − a неизвестных число известных пар равно C(a, 2). Число совместных попаданий в них равно C(h, 2). Для полного списка минимум равен C(h, 2), максимум C(h + u, 2). Присвоение всем неизвестным нулей достигает минимума, единиц достигает максимума. Индикатор каждого выпуска общий для всех его пар. Допустимые количества между краями имеют вид C(h + j, 2) для 0 ≤ j ≤ u. Суммарное число одиночных попаданий по полному составу лежит от h до h + u

Для полных средних знаменатель равен 2 800 выпусков или 21 000 пар на группу из 175 дат, с равным весом каждой даты. На наблюдаемой части знаменатель равен сумме известных выпусков либо пар с двумя известными исходами. Для каждого прогноза по паре сохраненный целый числитель делится на 3 600. Прогнозы на наблюдаемой части усредняются по тем же ключам, что и исходы. В таблице доли в процентах

| Группа | Одиночных попаданий / известно | Одиночная доля | Полная одиночная доля | Совместных попаданий / известно | Совместная доля | Полная совместная доля |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{raw}

Для k = 6 номинальная маргинальная частота k/60 равна 10%. Средний hits/60 в полном составе и на наблюдаемой части также равен 10% в обеих группах. На всех трех k в доступной таблице hits = k. Поэтому совпадения на историческом пороге ни разу не увеличили наблюдаемый хвост. Равные значения, которые целиком входят в k позиций, по счетчику hits отдельно не определяются. Совпадений известного исхода с порогом в этих срезах нет

| Группа | Метод | Полный прогноз, % | Прогноз на наблюдаемых парах, % | Частота минус прогноз на наблюдаемых, п.п. | Полный разрыв, п.п. |
| --- | --- | ---: | ---: | ---: | ---: |
{predicted}

SYNC дает ближайшую к наблюдаемой среднюю совместную частоту среди четырех закрепленных прогнозов при k = 6. Полные границы выше прогнозов SYNC, IND и SHIFT и ниже SORT для обеих групп. Это сравнение средней частоты. [Подробности по датам и всем порогам](calibration.csv), [сводка](calibration_summary.csv)

Пример {left['signal']}, FIRST, k = 6. У выпусков {left['key']} и {right['key']} пороги {_fmt(left['threshold'])}% и {_fmt(right['threshold'])}%, исходы {_fmt(left['value'])}% и {_fmt(right['value'])}%. Индикаторы равны {left['bit']} и {right['bit']}. SYNC дает {_fmt(example['probabilities']['SYNC'])}% для совместного события, IND дает {_fmt(example['probabilities']['IND'])}%

## Сколько выпусков попали одновременно

| Группа | Дат со всеми известными исходами | Минимум дат с 4 и более | Максимум дат с 4 и более | Максимум числа попаданий за дату |
| --- | ---: | ---: | ---: | ---: |
{multi}

Для каждой даты возможны все целые значения от h до h + u. Нижняя граница числа дат с четырьмя попаданиями считает даты с h ≥ 4, верхняя считает даты с h + u ≥ 4. В [гистограмме](multiplicity.csv) границы даны по каждому столбцу отдельно. Один месяц учитывается ровно в одном столбце, поэтому верхние границы по столбцам совместно складывать нельзя

## Ретроспективный отбор по следующей панели

Сравнение ограничено общими 174 датами в каждой группе. После отбора остаются только пары с двумя флагами present_next = 1. Сначала отделяем неустановленные ценовые исходы при исходном составе. Затем сравниваем исходные и оставшиеся пары с двумя известными ценами. Для полного сдвига неизвестный индикатор каждого выпуска один и тот же в обоих наборах. При заданном числе неизвестных попаданий среди оставшихся минимум сдвига достигается при всех пропущенных попаданиях среди исключенных, максимум при их отсутствии. Проверка всех допустимых целых чисел среди оставшихся дает точные границы, которые усредняются по датам

| Группа | Общих дат | Исключено с известными ценами | Исключено с пропуском цены | Осталось с пропуском цены | Наблюдаемая минус полная доля до отбора, п.п. | Сдвиг отбора на наблюдаемых, п.п. | Полный сдвиг отбора по датам, п.п. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{selection}

Полные интервалы сдвига охватывают ноль в обеих группах. На наблюдаемой части для SYNC сдвиг калибровочного разрыва равен {_fmt(presence[0]['SYNC_gap_shift_observed'], signed=True)} п.п. в FIRST и {_fmt(presence[1]['SYNC_gap_shift_observed'], signed=True)} п.п. в LAST. Он учитывает изменение средней прогнозной вероятности на том же поднаборе. Результаты для остальных методов, k и альтернативного взвешивания пропорционально числу пар сведены в [presence_summary.csv](presence_summary.csv). На {at_edge[0]['signal']} следующий состав UNKNOWN, но пары с исходами участвуют в общей калибровке. Числа совместных попаданий и известных пар на этой дате равны {edge_text}. [Сверка по датам](presence_by_date.csv)

Это описательная проверка на перекрывающихся окнах разработки. Дата доступности прежних рыночных версий, причина отсутствия выпуска и исполнение остаются UNKNOWN. Пройденных программой рыночных лет здесь 0, обучение и рыночный расчет STOP
"""


def run(root, out):
    tables = build(root)
    summary = summarize(tables, root)
    out.mkdir(parents=True, exist_ok=False)
    for name in CSV_NAMES:
        write_csv(out, name, tables[name], exact=name in ("calibration_summary", "presence_summary"))
    (out / "summary.json").write_text(json.dumps(_machine(summary), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(render_section(summary), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
