"""Сводка S01 на строгой панели R141"""

import csv
from decimal import Decimal
import json
from math import fsum, isclose
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from r141 import feed
from api import CELLS, YEAR, limits
from publication import nonzero, sparse, visible_turnover


DD_ALLOWANCE = 0.05
TURNOVER_ALLOWANCE = 0.25
REV = "5e12f90c7208d3dfd6a1514e729955c3c1d1cabb"
LINK = f"https://github.com/BolgovAlex/vkr-portfolio-research/blob/{REV}/research"
PUBLIC_MDD = dict(H="28.90", B="40.12", M="28.17", E="35.24")


class StudyStop(ValueError):
    """Причина остановки, пригодная для открытой сводки"""


def verify(ok, reason):
    if not ok:
        raise StudyStop(reason)


def verdict(gap, allowance):
    return "BREACH" if gap > allowance else "PASS"


def tables(panel):
    scope = panel["scope"]
    verify(scope["months"] == 270 and scope["windows"] == 259 and scope["ready"] == 205
           and scope["excluded"] == 30, "Нарушена общая календарная поддержка")
    metrics = {b: limits(panel["books"][b]) for b in feed.BOOKS}
    vectors = {b: panel["books"][b]["turnover"] for b in ("M", "H", "B", "E")}
    visible = visible_turnover(vectors, panel["ready"])
    comparison, windows = [], []
    for book in feed.BOOKS:
        current, base = metrics[book], metrics["M"]
        row = tuple(x - y for x, y in zip(vectors[book], vectors["M"], strict=True))
        annual_gap = current["turnover"] - base["turnover"]
        mdd_gap = current["mdd"] - base["mdd"]
        verify(isclose(annual_gap, YEAR * fsum(row) / len(row), rel_tol=0.0, abs_tol=1e-12),
               "Разность оборота расходится с парной нормировкой")
        verify(f"{100 * current['mdd']:.2f}" == PUBLIC_MDD[book], "Просадка расходится с итогом R133")
        verify(sum(current[k] for k in CELLS) == scope["windows"] and not current["loss_only"],
               "Нарушена таблица совместных превышений")
        joint_visibility = {book, "M"} <= visible and not sparse(row, panel["ready"])
        comparison.append(dict(
            book=book, months=scope["months"],
            turnover_nonzero=nonzero(vectors[book]), turnover_gap_nonzero=nonzero(row),
            year_turnover_pct=f"{100 * current['turnover']:.6f}" if book in visible else "WITHHELD",
            turnover_vs_m_pp=f"{100 * annual_gap:.6f}" if joint_visibility else "WITHHELD",
            turnover_test=verdict(annual_gap, TURNOVER_ALLOWANCE),
            public_r133_mdd_pct=PUBLIC_MDD[book],
            public_r133_mdd_vs_m_pp=f"{Decimal(PUBLIC_MDD[book]) - Decimal(PUBLIC_MDD['M']):.2f}",
            drawdown_test=verdict(mdd_gap, DD_ALLOWANCE),
        ))
        windows.append(dict(book=book, windows=scope["windows"], **{k: current[k] for k in CELLS}))
    return comparison, windows


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def section(scope, comparison, windows):
    def ru(value):
        return "ограничено" if value == "WITHHELD" else value.replace(".", ",")

    def result(value):
        return "превышен" if value == "BREACH" else "в пределах"

    controls, counts = [], []
    for r in comparison:
        cells = (r["book"], ru(r["year_turnover_pct"]), ru(r["turnover_vs_m_pp"]),
                 result(r["turnover_test"]), ru(r["public_r133_mdd_pct"]),
                 ru(r["public_r133_mdd_vs_m_pp"]), result(r["drawdown_test"]))
        controls.append("| " + " | ".join(cells) + " |")
    for r in windows:
        counts.append("| " + " | ".join(str(r[k]) for k in ("book", *CELLS)) + " |")

    rows = {r["book"]: r for r in comparison}
    conclusions = []
    for b in ("H", "B"):
        row = rows[b]
        breached = [label for field, label in (("drawdown_test", "просадке"), ("turnover_test", "обороту"))
                    if row[field] == "BREACH"]
        if breached:
            conclusions.append(f"Для {b} превышен порог по {' и '.join(breached)}")
        else:
            conclusions.append(f"{b} укладывается в оба порога")
    by_book = {r["book"]: r for r in windows}
    counterpoint = ""
    if all(by_book[b]["neither"] == scope["windows"] for b in ("H", "B", "M")):
        e = by_book["E"]
        counterpoint = (
            f"У H, B и M оба годовых показателя остаются в пределах 25% во всех "
            f"{scope['windows']} окнах. У E число окон с превышением обоих порогов равно "
            f"{e['both']}, число окон только с превышением просадки - {e['drawdown_only']}"
        )
    horizon_note = ""
    if by_book["B"]["neither"] == scope["windows"] and Decimal(rows["B"]["public_r133_mdd_pct"]) > 25:
        horizon_note = (
            f"При полной просадке B в {ru(rows['B']['public_r133_mdd_pct'])}% от пика до "
            f"минимума прошло больше 12 месячных переходов. Любую пару закрытий на расстоянии "
            f"до 12 переходов можно включить в одно годовое окно. Его просадка была бы не меньше "
            f"снижения между этими закрытиями"
        )
    return f"""# Оборот, просадка и годовая потеря на фиксированных счетах США

{'. '.join(conclusions)}. Допуск S01 остается UNKNOWN

Основа сравнения - {scope['months']} месячных переходов по 28 июня 2019 года, включая {scope['months'] - scope['ready']} месяцев без выбора акций. H - исторический Келли, B - Келли с бустингом, M - календарный Марковиц, E - равные веса. Комиссия на этих счетах составляет 3 б.п. на сторону. Паспорт S01 задает 10 б.п. в основном опыте и отдельную проверку годового VaR адаптивной политики

## Относительные ограничения S01

Для каждой партии складываются номиналы покупок и продаж и делятся на капитал перед партией. Годовой оборот равен 12 × сумма месячных долей / {scope['months']}. Допустимое превышение оборота кандидата над M - до 25 процентных пунктов включительно. Для максимальной просадки за полный период допустимое превышение над M - до 5 процентных пунктов включительно

| Счет | Годовой оборот, % | Сверх M, п.п. | Порог оборота | Просадка R133, % | Сверх M по R133, п.п. | Порог просадки |
|---|---:|---:|---|---:|---:|---|
{chr(10).join(controls)}

При расчете просадки капитал на старте включен в ряд пиков. Для публикации взяты ранее открытые значения R133 и разности по ним с точностью 0,01 п.п. Сравнение с порогами выполнено до округления. Абсолютный порог 25% годовой потери имеет другой знаменатель и смысл

[Паспорт S01]({LINK}/stage_close/s01/README.md?plain=1#L12), [итоговая просадка R133]({LINK}/hq_reviews/r133/acceptance/CHAPTER.md?plain=1#L26-L33)

## Два порога по 25% внутри одного года

Берем {scope['windows']} перекрывающихся окон по 12 месяцев со сдвигом на месяц. Для потери сравниваем конец окна с капиталом на его входе. Для просадки начинаем поиск пика на входе и обновляем его по месячным закрытиям. Начало окна сохраняет действующий счет и его затраты

| Счет | Превышены оба порога | Только годовая потеря | Только просадка | Ни один порог |
|---|---:|---:|---:|---:|
{chr(10).join(counts)}

{counterpoint}

{horizon_note}

Пусть капитал на входе равен V₀, на выходе V₁₂, а пик к выходу P₁₂. Так как P₁₂ ≥ V₀ > 0, просадка в конце 1 − V₁₂/P₁₂ не меньше потери 1 − V₁₂/V₀. Максимальная просадка окна не меньше просадки в конце. Поэтому ячейка «только годовая потеря» невозможна при одном и том же строгом пороге

В двух вымышленных сериях годовых сценариев начальный капитал равен 100, в середине он падает до 50. Первая серия возвращается к 100, вторая завершает год на 50. Во всех сценариях максимальная просадка одинакова и равна 50%. Годовая потеря в первой серии составляет 0%, во второй 50%. Поэтому VaR95 годовой потери в первой серии ниже 25%, а во второй выше 25%

Смежные окна могут включать одно падение. Счетчики описательны. Для вывода о будущих потерях и приемки S01 требуются отдельные проверки риска адаптивной политики, тарифа и независимого периода

[Оборот и пороги](limits.csv), [совместные превышения](windows.csv)
"""


def run(data, output):
    output.mkdir()
    scope, reason = {}, None
    status = "OK"
    try:
        panel = feed.panel(data)
        scope = panel["scope"]
        comparison, windows = tables(panel)
    except StudyStop as error:
        status, reason = "STOP", str(error)
    except (FileNotFoundError, KeyError):
        status, reason = "UNKNOWN", "Отсутствует обязательный файл или поле разрешенной панели"
    except (ValueError, StopIteration, ArithmeticError, RuntimeError, OSError):
        status, reason = "STOP", "Ошибка структуры, календаря или численная ошибка разрешенной панели"
    summary = dict(scope=scope, status=status, s01_admission="UNKNOWN")
    if status == "OK":
        write_csv(output / "limits.csv", comparison)
        write_csv(output / "windows.csv", windows)
        summary.update(limits=comparison, windows=windows)
        chapter = section(scope, comparison, windows)
    else:
        summary["reason"] = reason
        chapter = f"# Оборот, просадка и годовая потеря\n\n{status} - {reason}\n"
    (output / "section.md").write_text(chapter, encoding="utf-8")
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    return status


if __name__ == "__main__":
    repo, destination, data = map(Path, sys.argv[1:])
    if not (repo / "research/hq_reviews/r141/CONTRACT.md").is_file():
        raise SystemExit("Нужен корень копии R141")
    print(run(data, destination))
