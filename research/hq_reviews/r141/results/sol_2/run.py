"""Публичные таблицы годовых потерь на строгом участке"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r141 import feed
from r141.results.sol_2 import report, study


REV = "5e12f90c7208d3dfd6a1514e729955c3c1d1cabb"
TASK = Path("research/hq_reviews/r141")
SCOPE_FIELDS = {"months", "excluded", "windows", "calendar", "ready"}
MARK = dict(NEGATIVE="−", ZERO="0", POSITIVE="+")
SIDE = dict(NEGATIVE="ниже", ZERO="равен", POSITIVE="выше")
WORD_SIGN = dict(NEGATIVE="отрицательный", ZERO="нулевой", POSITIVE="положительный")


def fmt(value, status="WITHHELD"):
    return f"{value:.3f}".replace(".", ",") if value is not None else status


def section(data):
    if data["status"] == "STOP":
        return (
            "# Годовые потери четырех счетов\n\n"
            f'Расчет остановлен с причиной {data["stop"]}. Зависимые выводы UNKNOWN, фактическое исполнение STOP\n'
        )
    scope = data["scope"]
    risk = []
    for r in data["risk"]:
        risk.append(f'| {r["book"]} | {r["above_25"]} / {r["windows"]} | {SIDE[r["var_vs_25"]]} | '
                    f'{fmt(r["es_percent"], r["es_status"])} | {SIDE[r["es_vs_25"]]} |')
    calendar = []
    for r in data["calendar"]:
        calendar.append(f'| {r["book"]} | {r["above_25"]} / {r["windows"]} | {SIDE[r["var_vs_25"]]} | '
                        f'{SIDE[r["es_vs_25"]]} |')
    comparisons = []
    for r in data["pairs"]:
        p = r["own_phase_signs"]
        q = r["paired_phase_signs"]
        comparisons.append(
            f'| {r["candidate"]} − {r["control"]} | {fmt(r["own_pp"], r["own_status"])} | {MARK[r["own_sign"]]} | '
            f'{fmt(r["paired_pp"], r["paired_status"])} | {MARK[r["paired_sign"]]} | '
            f'{p["negative"]} / {p["zero"]} / {p["positive"]} | {q["negative"]} / {q["zero"]} / {q["positive"]} |'
        )
    by_phase = {(r["phase"], r["book"]): r for r in data["phase_counts"]}
    by_pair_phase = {(r["phase"], r["candidate"], r["control"]): r for r in data["phase_pairs"]}
    phases = []
    for j in range(feed.YEAR):
        windows = by_phase[j, "H"]["windows"]
        exceedance = " | ".join(str(by_phase[j, k]["above_25"]) for k in feed.BOOKS)
        pair_signs = " | ".join(MARK[by_pair_phase[j, a, b]["own_sign"]] for a, b in feed.PAIRS)
        phases.append(f"| {j} | {windows} | {exceedance} | {pair_signs} |")
    edge = data["independent_zero_exceedances"]
    main = data["pairs"][0]
    paired_note = (
        f'В одних и тех же худших окнах M средняя разность потерь H − M равна {fmt(main["paired_pp"])} п.п.'
        if main["paired_pp"] is not None
        else f'В общих худших окнах M знак разности H − M {WORD_SIGN[main["paired_sign"]]}. '
             "Числовая величина скрыта по правилу защиты малых вкладов"
    )
    stability = ("Знак разности ES меняется при выборе фазы, устойчивое направление отвергается"
                 if main["own_phase_signs"]["sign_change"]
                 else "Смены знака в собственных хвостах между фазами нет")
    return f"""# Реализованные годовые потери четырех счетов

На {scope["months"]} последовательных переходах США сравниваются готовые счета H, B, M и E. В расчет входят {scope["ready"]} дат допуска выбора акций и остальные месяцы истории счета. Из исходных месячных множителей получены {scope["windows"]} перекрывающихся годовых окон. Еще {scope["excluded"]} поздних переходов исключены до получения исходов

Годовой множитель равен отношению капитала исходного счета в конце окна к капиталу перед первым пакетом окна. Это тождество сверено в {data["capital_ratio_checks"]} парах счет и окно. При входе в окно переносится состояние исходного счета вместе с прежними позициями. Комиссии уже входят в месячные множители по ставке 3 б.п. на сторону

| Счет | Потерь строго выше 25% / окон | VaR95 относительно 25% | ES95, % | ES95 относительно 25% |
| --- | ---: | --- | ---: | --- |
{chr(10).join(risk)}

Эмпирическая граница по VaR считается пройденной при значении не выше 25%. Столбец превышений показывает отдельные окна выше порога, даже когда квантиль проходит границу. ES представляет среднюю потерю худших ровно 5% массы. При совпадении потерь на границе вес делится поровну

## Календарные годы и фазы

Январская фаза охватывает {scope["calendar"]} календарных года с 1997 по 2018. Семь фаз содержат по 22 неперекрывающихся окна, пять - по 21. Окна разных фаз частично совпадают

| Счет | Потерь строго выше 25% / календарных лет | VaR95 относительно 25% | ES95 относительно 25% |
| --- | ---: | --- | --- |
{chr(10).join(calendar)}

| Фаза | Окон | Превышения H | B | M | E | Знак ES H − M | B − H | B − M |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(phases)}

Фазы нумеруются от января с шагом один месяц. Знаки в фазовых столбцах относятся к собственным хвостам счетов. Масса каждого фазового хвоста равна 1,05 или 1,10 наблюдения

## Свой и общий хвост

Основная разность ES95(H) − ES95(M) равна {fmt(main["own_pp"], main["own_status"])} п.п. {paired_note}. Собственные хвосты сравнивают глубину потерь каждого счета, общий хвост M измеряет разность на одинаковых неблагоприятных для M датах. {stability}

| Пара | Свой хвост, п.п. | Знак | Хвост контроля, п.п. | Знак | Свой по фазам − / 0 / + | Общий по фазам − / 0 / + |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(comparisons)}

## Граница точности

В идеализированном случае независимых одинаковых лет без единого превышения односторонняя точная верхняя 95%-я граница вероятности равна 1 − 0,05^(1/n). При {edge["calendar_years"]} таких годах граница составила бы {fmt(edge["calendar_upper_percent"])}%. Для границы не выше 5% понадобилось бы минимум {edge["required_years"]} лет, на {edge["additional_years"]} больше календарных лет этой истории

Перекрывающиеся окна повторно используют месяцы. Даже неперекрывающиеся годы связаны рынком и состоянием счета. Биномиальная граница приведена только для мысленного примера. Реализованные потери описывают данные разработки. Условный риск будущей адаптивной политики и независимое подтверждение UNKNOWN, фактическое исполнение STOP
"""


def flat(row):
    """Развернуть счетчики знаков в отдельные колонки CSV"""
    out = {}
    for k, v in row.items():
        if isinstance(v, dict):
            out.update({f"{k}_{label}": number for label, number in v.items()})
        else:
            out[k] = "UNKNOWN" if v is None else v
    return out


def write_report(output, data):
    output.mkdir(parents=True, exist_ok=False)
    for name in report.TABLES:
        rows = [flat(r) for r in data[name]]
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=tuple(rows[0]) if rows else ("status",), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows if rows else [{"status": "UNKNOWN"}])
    (output / "summary.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                        encoding="utf-8")
    (output / "section.md").write_text(section(data), encoding="utf-8")


def main(repo, output, root):
    observed_scope = None
    try:
        panel = feed.panel(root)
        scope = panel["scope"]
        if set(scope) != SCOPE_FIELDS or any(type(v) is not int or v < 0 for v in scope.values()):
            raise study.Invalid("SCOPE_SCHEMA")
        observed_scope = scope
        data = report.build(panel)
    except study.Invalid as error:
        data = report.stopped(error.args[0], observed_scope)
    except (ValueError, KeyError, TypeError, ArithmeticError, RuntimeError, OSError) as error:
        data = report.stopped("INPUT_" + type(error).__name__.upper(), observed_scope)
    data["base"] = REV
    data["input_manifest_sha256"] = sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    write_report(output, data)
    print(data["status"], (data["scope"] or {}).get("windows", "UNKNOWN"))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python -I -B run.py REPO OUTPUT R141_DATA")
    main(*map(Path, sys.argv[1:]))
