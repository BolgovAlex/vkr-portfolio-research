"""Публичный повтор ретроспективной диагностики R111."""

import argparse
import csv
import gzip
import hashlib
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from attrition import measure

R111 = Path("research/hq_reviews/r111")
BASE = "e4ef315845dd35e0022ed38513f1b0aadba83970"
GROUPS = ("FIRST", "LAST")
CALENDAR = tuple(range(300, 600))
COLUMNS = tuple(f"x{i}" for i in range(16))
MAIN_FIELDS = ("t", "group", "known", "kept", "dropped", "tail_all", "tail_kept")
MEAN_FIELDS = ("tail_all", "tail_kept", "delta", "numerator_effect", "denominator_effect")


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
                    except (ValueError, TypeError) as error:
                        raise ValueError(f"STOP недопустимое числовое поле {field}") from error
            yield result


def load_inputs(root):
    base = root / R111
    calendar = list(read_rows(base / "frame/calendar.csv", ("t", "overlap")))
    if tuple(row["t"] for row in calendar) != CALENDAR:
        raise ValueError("STOP нарушена шкала календаря")
    if any(row["status"] not in ("NO_PANEL", "WARMUP", "THIN", "READY") for row in calendar):
        raise ValueError("STOP неизвестный статус календаря")
    ready = {row["t"]: row for row in calendar if row["status"] == "READY"}
    expected = {(t, g) for t in ready for g in GROUPS}
    membership = defaultdict(dict)
    for row in read_rows(base / "frame/members.csv", ("t", "slot")):
        index, slot, key = (row["t"], row["group"]), row["slot"], row["key"]
        if index not in expected or slot not in range(16) or not isinstance(key, str) or not key:
            raise ValueError("STOP недопустимый ключ состава")
        if slot in membership[index] or key in membership[index].values():
            raise ValueError("STOP повтор позиции или выпуска")
        membership[index][slot] = key
    if membership.keys() != expected or any(len(slots) != 16 for slots in membership.values()):
        raise ValueError("UNKNOWN неполные составы READY")
    names = {index: [slots[slot] for slot in range(16)] for index, slots in membership.items()}
    for t, row in ready.items():
        overlap = len(set(names[t, "FIRST"]) & set(names[t, "LAST"]))
        if overlap != row["overlap"]:
            raise ValueError("STOP расхождение пересечения FIRST и LAST")

    matrices = defaultdict(list)
    for row in read_rows(base / "shared/matrix.csv.gz", ("t", "s"), COLUMNS):
        t = row["t"]
        index = t, row["group"]
        if index not in expected:
            raise ValueError("STOP матрица вне зафиксированного состава")
        previous = matrices[index]
        if len(previous) >= 60 or row["s"] != t - 61 + len(previous):
            raise ValueError("STOP неверная история s или порядок строк")
        values = [row[field] for field in COLUMNS]
        if None in values:
            raise ValueError("UNKNOWN отсутствует исходное изменение цены")
        previous.append(values)
    if matrices.keys() != expected or any(len(m) != 60 for m in matrices.values()):
        raise ValueError("UNKNOWN неполная матрица READY")

    members_by_date = {(t, key) for (t, _), keys in names.items() for key in keys}
    presence = {}
    for row in read_rows(base / "shared/presence.csv", ("t", "present_next")):
        pair = row["t"], row["key"]
        flag = row["present_next"]
        if pair not in members_by_date or pair in presence or flag not in (0, 1, None):
            raise ValueError("STOP неверный или повторный флаг следующего состава")
        if row["t"] == CALENDAR[-1] and flag is not None:
            raise ValueError("STOP известный следующий состав за правым краем")
        presence[pair] = flag
    return calendar, ready, names, matrices, presence


def rollup(records, group, scope):
    group_rows = [row for row in records if row["group"] == group]
    chosen = [row for row in group_rows if scope == "ALL_KNOWN" or row["dropped"]]
    compared = [row for row in chosen if row["delta"] is not None]
    means = {f"mean_{field}": sum((r[field] for r in compared), Fraction()) / len(compared) if compared else None
             for field in MEAN_FIELDS}
    return {
        "group": group, "scope": scope, "matrix_dates": len(group_rows),
        "unknown_next_dates": sum(not row["known"] for row in group_rows),
        "affected_dates": sum(bool(row["dropped"]) for row in group_rows),
        "known_uncomparable_dates": sum(row["known"] and row["delta"] is None for row in chosen),
        "compared_dates": len(compared), "dropped_in_compared": sum(row["dropped"] for row in compared),
        "increase_dates": sum(row["delta"] > 0 for row in compared),
        "decrease_dates": sum(row["delta"] < 0 for row in compared),
        "unchanged_dates": sum(row["delta"] == 0 for row in compared),
        "fractional_boundary_columns": sum(row["fractional_boundary_cols_all"] for row in compared),
        **means,
    }


def analyze(root):
    calendar, ready, names, matrices, presence = load_inputs(root)
    records, single, exits = [], [], defaultdict(list)
    for t, group in sorted(matrices):
        keys = names[t, group]
        flags = [presence.get((t, key)) for key in keys]
        comparison = measure(matrices[t, group], flags)
        missing = [key for key, flag in zip(keys, flags, strict=True) if flag == 0]
        for key in missing:
            exits[t, key].append(group)
        scenario = comparison.pop("single_tail")
        signal = ready[t]["signal"]
        reason = ""
        if not comparison["known"]:
            reason = "RIGHT_EDGE" if t == CALENDAR[-1] else "UNKNOWN_NEXT"
        elif comparison["tail_kept"] is None:
            reason = "FEWER_THAN_TWO"
        record = {"t": t, "group": group, "signal": signal, "reason": reason,
                  "dropped_keys_confirmed": " ".join(missing), **comparison}
        records.append(record)
        if scenario is not None:
            lower, upper = min(scenario), max(scenario)
            minimum_slot, maximum_slot = scenario.index(lower), scenario.index(upper)
            base = comparison["tail_all"]
            single.append({
                "t": t, "group": group, "signal": signal, "observed_key": missing[0],
                "actual_tail": comparison["tail_kept"], "mean_uniform_tail": comparison["uniform_tail"],
                "min_tail": lower, "max_tail": upper, "min_delta": lower - base, "max_delta": upper - base,
                "min_slot": minimum_slot, "max_slot": maximum_slot,
                "min_tail_key": keys[minimum_slot], "max_tail_key": keys[maximum_slot],
                "ties_at_minimum": scenario.count(lower), "ties_at_maximum": scenario.count(upper),
                "observed_at_minimum": int(comparison["tail_kept"] == lower),
                "observed_at_maximum": int(comparison["tail_kept"] == upper),
            })

    cohort_stats = [rollup(records, group, scope) for group in GROUPS for scope in ("ALL_KNOWN", "AFFECTED")]
    extreme = {}
    for group in GROUPS:
        evaluated = [row for row in records if row["group"] == group and row["delta"] is not None and row["dropped"]]
        extreme[group] = min(evaluated, key=lambda row: (-abs(row["delta"]), row["t"]), default=None)
    unique_exits = [{"t": t, "signal": ready[t]["signal"], "key": key, "groups": " ".join(groups)}
                    for (t, key), groups in sorted(exits.items())]

    return {
        "attrition": [{name: row[name] for name in MAIN_FIELDS} for row in records],
        "effects": records, "single_deletion": single, "exits": unique_exits, "group_effects": cohort_stats,
        "calendar_counts": dict(sorted(Counter(row["status"] for row in calendar).items())),
        "first_signal": ready[min(ready)]["signal"], "last_signal": ready[max(ready)]["signal"],
        "extremes": extreme,
    }


def _numeric(value):
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else float(value)
    return value


def _csv_rows(rows, *, exact=False):
    fractions = {name for row in rows for name, value in row.items() if isinstance(value, Fraction)}
    for row in rows:
        result = {field: _numeric(v) for field, v in row.items()}
        if exact:
            result.update({f"{name}_exact": str(row[name]) if row[name] is not None else None
                           for name in row if name in fractions})
        yield result


def write_csv(out, name, rows, *, exact=False):
    output = list(_csv_rows(rows, exact=exact))
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(output[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(output)


def summarize(tables, root):
    manifest = R111 / "sol_4.sha256"
    exits = tables["exits"]
    return {
        "base_sha": BASE, "source_manifest": manifest.as_posix(),
        "source_manifest_sha256": hashlib.sha256((root / manifest).read_bytes()).hexdigest(),
        "python": "CPython 3.13", "window_rows": 60, "tail_mass_per_column": 6, "original_columns": 16,
        "signal_calendar_counts": tables["calendar_counts"], "first_signal": tables["first_signal"],
        "last_signal": tables["last_signal"], "matrices": len(tables["attrition"]),
        "single_deletion_matrices": len(tables["single_deletion"]),
        "distinct_exit_signal_key_pairs": len(exits), "distinct_exit_keys": len({row["key"] for row in exits}),
        "exit_signal_dates": len({row["t"] for row in exits}),
        "groups": list(_csv_rows(tables["group_effects"], exact=True)),
        "extremes": {
            group: next(_csv_rows([row], exact=True)) if row is not None else None
            for group, row in tables["extremes"].items()
        },
        "next_at_last_signal": "UNKNOWN", "exit_reason": "UNKNOWN", "real_price_availability": "UNKNOWN",
        "execution_slippage": "UNKNOWN", "market_years_completed": 0, "market_run": "STOP", "training_run": "STOP",
    }


def _format(value, digits=4, *, scale=1, signed=False):
    if value is None:
        return "UNKNOWN"
    f = Fraction(value) * scale
    v = Decimal(f.numerator) / Decimal(f.denominator)
    pattern = f"{'+' if signed else ''},.{digits}f"
    return format(v, pattern).replace(",", " ").replace(".", ",")


def _row(*values):
    return "| " + " | ".join(str(value) for value in values) + " |"


def render_section(summary, tables):
    rows = []
    for row in summary["groups"]:
        scope = "Все сравнимые" if row["scope"] == "ALL_KNOWN" else "С выбытием"
        rows.append(_row(row["group"], scope, row["compared_dates"], row["increase_dates"], row["decrease_dates"],
                         row["unchanged_dates"],
                         *(_format(row[f"mean_{field}_exact"], 6, scale=100, signed=True)
                           for field in ("numerator_effect", "denominator_effect", "delta"))))
    tab = "\n".join(rows)
    last = summary["extremes"]["LAST"]
    first = summary["extremes"]["FIRST"]
    one = next(row for row in tables["single_deletion"] if row["t"] == first["t"] and row["group"] == "FIRST")
    first_a = next(row for row in summary["groups"] if row["group"] == "FIRST" and row["scope"] == "AFFECTED")
    last_a = next(row for row in summary["groups"] if row["group"] == "LAST" and row["scope"] == "AFFECTED")
    return f"""# Влияние будущего состава на оценку зависимости цен в США

Две фиксированные группы FIRST и LAST содержат по 16 выпусков и 60 предшествующих месячных изменений архивной скорректированной цены. Для 175 сигналов с мая 2007 по ноябрь 2021 имеются обе матрицы. Это 14 полных календарных лет входов по месяцу управления. Для 125 остальных дат из 300 требуемых матриц нет. Выбытие здесь означает отсутствие в следующем опубликованном наборе S03. Признак использован после фиксации матриц для ретроспективной диагностики. На последнем сигнале следующий срез UNKNOWN. Исходная доля остается известной для обеих групп

## Числитель и знаменатель

Для каждого столбца помечаем шесть худших изменений. Значения строго ниже границы получают вес 1. Если на границе совпадают значения, остаток массы делится между ними поровну. Для двух столбцов считаем сумму произведений весов в одних и тех же 60 строках. Сумма таких парных масс S делится на D = 60 × d(d−1)/2. Доля описывает совместный хвост прошлых изменений цены

После удаления d − m столбцов S становится S′, знаменатель D′ = 60 × m(m−1)/2. При m ≥ 2 разность S′/D′ − S/D раскладываем в следующем порядке. Сначала меняем числитель при старом знаменателе, получая (S′ − S)/D. Затем меняем знаменатель при новом числителе, получая S′/D′ − S′/D. Первый вклад неположителен, второй неотрицателен. Знак результата определяется их суммой. Когда m < 2, парная доля и ее изменение UNKNOWN. При полном выбытии количества и парная масса равны нулю

| Группа | Даты | Сравнений | Рост | Снижение | Без изменения | Числитель, п.п. | Знаменатель, п.п. | Изменение, п.п. |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{tab}

Средние по датам имеют равный вес внутри каждой группы. В FIRST затронуто {first_a['affected_dates']} дат и удалено {first_a['dropped_in_compared']} столбца, в LAST {last_a['affected_dates']} дат и {last_a['dropped_in_compared']} столбцов. Всего подтверждено {summary['distinct_exit_signal_key_pairs']} разных пар «сигнал и выпуск» на {summary['exit_signal_dates']} датах после объединения двух групп. Это {summary['distinct_exit_keys']} разных выпусков. [Пары без повторов](exits.csv), [числители и знаменатели](effects.csv)

Наибольшее по модулю изменение в LAST произошло {last['signal']}. Выпуски {last['dropped_keys_confirmed'].replace(' ', ' и ')} отсутствовали в следующем составе. Числитель снизился с {_format(last['mass_all_exact'], 3)} до {_format(last['mass_kept_exact'], 3)}, знаменатель с {_format(last['den_all'], 0)} до {_format(last['den_kept'], 0)}. Итоговая доля выросла с {_format(last['tail_all_exact'], 4, scale=100)}% до {_format(last['tail_kept_exact'], 4, scale=100)}%, изменение {_format(last['delta_exact'], 6, scale=100, signed=True)} п.п. Вклад числителя составил {_format(last['numerator_effect_exact'], 6, scale=100, signed=True)} п.п., вклад знаменателя {_format(last['denominator_effect_exact'], 6, scale=100, signed=True)} п.п.

## Контроль того же размера

Если m оставшихся столбцов выбираются равномерно среди всех подмножеств размера m, каждая исходная пара сохраняется с вероятностью m(m−1)/(d(d−1)). Поэтому средний числитель равен S × D′/D, а средняя доля при m ≥ 2 точно равна исходной S/D. В примере LAST средняя масса равна {_format(last['uniform_mass_exact'], 3)}, наблюдаемая масса {_format(last['mass_kept_exact'], 3)}. Это условное сравнение при фиксированном числе удалений и заданных прошлых значениях

При одном удалении из S вычитается сумма масс пар, содержащих удаленный столбец. Перебрать все 16 вариантов можно прямым вычитанием. В FIRST наибольшее по модулю изменение приходится на {first['signal']}, ключ {one['observed_key']}. Возможные изменения при одном удалении лежат от {_format(one['min_delta'], 6, scale=100, signed=True)} до {_format(one['max_delta'], 6, scale=100, signed=True)} п.п. Отбор по следующему списку дал {_format(first['delta_exact'], 6, scale=100, signed=True)} п.п., верхнюю границу. [Все сравнения одиночного удаления](single_deletion.csv)

Совпадения проверяются точным равенством прочитанных float. Если все значения каждого столбца совпадают, вес в каждой строке равен 6/60 и парная доля равна 1% для двух и более столбцов. В текущих матрицах граница не потребовала дробного распределения. При неизвестном следующем списке число исключений и эффект UNKNOWN. Перекрывающиеся окна и технические группы характеризуют один архивный контур. Причины выхода, доступность рыночных цен и проскальзывание остаются UNKNOWN. Пройденных программой рыночных лет здесь 0, обучение и рыночный расчет STOP
"""


def run(root, out):
    tables = analyze(root)
    summary = summarize(tables, root)
    out.mkdir(parents=True, exist_ok=False)
    for name in ("attrition", "effects", "single_deletion", "exits", "group_effects"):
        write_csv(out, name, tables[name], exact=name not in ("attrition", "exits"))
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
