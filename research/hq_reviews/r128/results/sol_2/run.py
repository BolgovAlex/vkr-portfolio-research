"""Опубликовать только агрегаты переноса R128"""

import csv
import json
import sys
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from statistics import median


sys.path.insert(0, str(Path(__file__).resolve().parent))
from study import COLUMNS, calculate, feed


BASE = "09dc1f7150f4aedb99e1b3256d7b332ac2754411"
TASK = Path("research/hq_reviews/r128")


def write_csv(path, rows, fields=None):
    columns = fields if fields is not None else list(rows[0])
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def chain_stats(chains, calendar, positions):
    sizes = [size for size, _ in chains.values()]
    durations = [
        positions[calendar[end][0]] - positions[calendar[first][0]] + 1
        for _, first, end in chains
    ]
    return {
        "chains": len(chains), "joins": sum(sizes),
        "min_joins": min(sizes) if sizes else None,
        "median_joins": median(sizes) if sizes else None,
        "max_joins": max(sizes) if sizes else None,
        "max_sessions_from_entry_to_last_join": max(durations) if durations else None,
        "chains_touched_by_price_conflict": sum(flag for _, flag in chains.values()),
    }


def _decimal(value):
    return f"{Decimal(value.numerator) / Decimal(value.denominator):.6f}"


def price_deltas(values):
    rows = {
        "pairs": len(values),
        "new_higher": sum(delta > 0 for delta, _ in values),
        "new_lower": sum(delta < 0 for delta, _ in values),
        "sum_absolute_usd": "UNKNOWN",
        "mean_absolute_usd": "UNKNOWN",
        "mean_absolute_percent": "UNKNOWN",
        "mean_absolute_bps": "UNKNOWN",
    }
    if len(values) > 1:
        magnitude = sum(abs(delta) for delta, _ in values)
        relative = sum(abs(ratio) for _, ratio in values) / len(values)
        rows.update(
            sum_absolute_usd=_decimal(magnitude),
            mean_absolute_usd=_decimal(magnitude / len(values)),
            mean_absolute_percent=_decimal(100 * relative),
            mean_absolute_bps=_decimal(10_000 * relative),
        )
    return rows


def summary(data, manifest):
    table, chains = data["boundaries"], data["chains"]
    session_pos = {day: index for index, day in enumerate(feed.sessions())}
    totals = {name: sum(row[name] for row in table) for name in COLUMNS}
    raw_group = Counter()
    for (group, _, _, _), count in data["decomposition"].items():
        raw_group[group] += count
    return {
        "base": BASE, "public_manifest_sha256": manifest, "raw_control": data["raw_control"],
        "anchor_windows": len(table), "sessions_xnys": 6293,
        "boundaries_with_both_anchors": sum(row["coverage"] == "BOTH" for row in table),
        "boundaries_without_s04": sum(row["coverage"] == "NO_S04" for row in table),
        "totals": totals, "raw_difference_breakdown": dict(raw_group),
        "common_basis_differences": price_deltas(data["differences"]),
        "chains": {name: chain_stats(rows, data["chain_calendar"], session_pos) for name, rows in chains.items()},
        "overwrite": {
            "dates_with_changed_common_prices": sum(row["valuation_different"] > 0 for row in table),
            "common_prices_changed": totals["valuation_different"],
            "additional_value_chain_joins": totals["overwritten_chain_edges"],
            "original_value_chains_changed": len(chains["value"].keys() - chains["overwrite"].keys()),
            "replacement_value_chains": len(chains["overwrite"].keys() - chains["value"].keys()),
        },
        "censored_last_boundary": table[-1], "example": data["example"],
        "historical_availability": "UNKNOWN", "delivery": "UNKNOWN",
        "new_payment_available": "UNKNOWN", "market_use": "STOP",
    }


def fmt(number):
    return f"{number:,}".replace(",", " ") if isinstance(number, int) else str(number).replace(".", ",")


def section(report):
    count = report["totals"]
    delta = report["common_basis_differences"]
    effects = report["overwrite"]
    chains = report["chains"]
    final = report["censored_last_boundary"]
    example = report["example"]
    columns = "\n".join(
        f'| {label} | {fmt(chains[key]["chains"])} | {fmt(chains[key]["joins"])} | '
        f'{fmt(chains[key]["median_joins"])} | {fmt(chains[key]["max_joins"])} |'
        for key, label in (("quantity", "Количество"), ("value", "Общая оценка"),
                           ("overwrite", "Механическая замена новым номиналом"))
    )
    case = "Общий контрольный пример имеет статус UNKNOWN"
    if example.get("prefix_check") == "OK":
        case = (
            f"В контрольном выпуске с якорями {example['old']} и {example['new']} "
            f"день {example['day']} относится к обоим путям. Назначение совпало с первой оценкой "
            "нового пути. Единица переноса подтверждена в архивной модели, поэтому сравнение возможно "
            "в базе старого якоря. Номиналы расходятся, для старого держателя на общей сессии сохранена "
            "его оценка ровно один раз. Повтор с отсеченным префиксом дал тот же ответ"
        )
    return f"""# Перенос старого остатка через общую сессию S04

Проверены {fmt(report["anchor_windows"])} окон якорей на шкале из {fmt(report["sessions_xnys"])} сессий XNYS. На {report["boundaries_with_both_anchors"]} границах есть оба соседних пути. Исходный контроль сохранил {fmt(count["shared"])} совпадающих ключей выпуска и сессии. До приведения базы равны {fmt(count["raw_equal"])}, различаются {fmt(count["raw_different"])}, неизвестны {fmt(count["raw_unknown"])}. Односторонних ключей {fmt(count["old_only"])} со старой записью и {fmt(count["new_only"])} с новой

Количество подтверждено у {fmt(count["quantity_ok"])} стыков по точному выпуску и датированным единицам. Номинал новой стороны переводится в старую базу умножением на отношение накопленных коэффициентов количества старого и нового якоря. Для держателя одной акции после входа множитель числа акций внутри старого пути равен отношению конечного коэффициента к коэффициенту на первом закрытии. На стыке сохраняется старая оценка

Все {fmt(count["raw_different"])} исходных расхождений сохранились в общей единице при доказанном переносе количества. Новый номинал выше в {delta["new_higher"]} случаях и ниже в {delta["new_lower"]}. Среднее абсолютное расхождение составляет {fmt(delta["mean_absolute_percent"])}% старой цены, или {fmt(delta["mean_absolute_bps"])} б.п. Среднее в общей денежной базе составляет {fmt(delta["mean_absolute_usd"])} USD на старую единицу. Согласие оценки проверяется точным равенством

| Условие цепочки | Цепочек | Стыков в цепочках | Медиана стыков | Максимум стыков |
| --- | ---: | ---: | ---: | ---: |
{columns}

Цепочка включает один выпуск и последовательные границы с подтвержденным переносом. Для общей оценки дополнительно нужны цена на каждой ожидаемой сессии старого пути и равенство на общей сессии. Длина в якорях на единицу больше числа стыков. Механический выбор нового номинала при подтвержденном количестве изменил бы {effects["common_prices_changed"]} оценок на {effects["dates_with_changed_common_prices"]} датах. В таком варианте {effects["original_value_chains_changed"]} прежних цепочек заменяются {effects["replacement_value_chains"]} цепочками. Количество на затронутых границах подтверждается отдельно

{case}

На правой границе {final["day"]} сохранились {final["old_only_price_known"]} условных цен старого пути и {final["old_only_quantity_known"]} известных старых количеств на единицу. Нового пути нет, последующий перенос имеет статус UNKNOWN. Историческая доступность версий, фактическая поставка и расходуемость денег остаются UNKNOWN. Применение к рыночному счету имеет статус STOP
"""


def main(repo, output, private_root):
    data = calculate(private_root)
    manifest = sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    report = summary(data, manifest)
    decomposition = [
        dict(common_value=group, basis=basis, new_vs_old=direction, reason=reason, pairs=count)
        for (group, basis, direction, reason), count in sorted(data["decomposition"].items())
    ]
    lengths = [
        dict(mode=name, joins=length, anchors=length + 1, chains=count)
        for name, rows in data["chains"].items()
        for length, count in sorted(Counter(n for n, _ in rows.values()).items())
    ]
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "boundaries.csv", data["boundaries"])
    write_csv(output / "divergences.csv", decomposition, ["common_value", "basis", "new_vs_old", "reason", "pairs"])
    write_csv(output / "chain_lengths.csv", lengths, ["mode", "joins", "anchors", "chains"])
    (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(report), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python3 -I -B run.py REPO OUTPUT R128_DATA")
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
    except OSError:
        raise SystemExit("STOP - нет доступа к подготовленным блокам или каталогу результата") from None
    except ValueError as error:
        raise SystemExit(f"STOP - {error}") from None
