"""Публичные результаты R158 Sol 1"""

import argparse
from itertools import combinations
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from api import BLOCKS, feed, turnover


MIN_SUPPORT = 5
MEASURES = ("mean", "low", "high")


def public_result(rows, report):
    """Скрыть слабую опору интервалов и восстановимых разностей"""
    hidden = set()
    for first, second in combinations(feed.CONTROLS, 2):
        delta = [row["turn"][second] - row["turn"][first] for row in rows]
        if not any(delta):
            continue
        if sum(abs(value) > feed.EPS for value in delta) < MIN_SUPPORT:
            hidden.update((name, str(block)) for name in (first, second) for block in BLOCKS)
            continue
        for block in BLOCKS:
            if min(feed.interval(delta, block)["support"]) < MIN_SUPPORT:
                hidden.update((name, str(block)) for name in (first, second))

    effects = {}
    for control, intervals in report["effects"].items():
        effects[control] = {}
        for block, effect in intervals.items():
            open_effect = (
                not report["limits_failed"]
                and min(effect["support"]) >= MIN_SUPPORT
                and (control, block) not in hidden
            )
            effects[control][block] = {key: effect[key] for key in MEASURES} if open_effect else None
    return dict(report, effects=effects)


def pp(value):
    return f"{100 * value:+.3f}".replace(".", ",")


def section(result):
    effects = result["effects"]
    rows = [
        "| Контроль | Блок, мес. | Среднее, п.п. | Нижняя, п.п. | Верхняя, п.п. | Верхняя < 0 |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for control, intervals in effects.items():
        for block, effect in intervals.items():
            if effect is None:
                rows.append(f"| {control} | {block} | | | | UNKNOWN |")
                continue
            mean, low, high = (pp(effect[key]) for key in MEASURES)
            verdict = "да" if effect["high"] < 0 else "нет"
            rows.append(f"| {control} | {block} | {mean} | {low} | {high} | {verdict} |")
    table = "\n".join(rows)

    main = ("robust", "half", "full")
    accepted = [c for c in main if effects[c]["6"] is not None and effects[c]["6"]["high"] < 0]
    rejected = [c for c in main if effects[c]["6"] is not None and effects[c]["6"]["high"] >= 0]
    unknown = [c for c in main if effects[c]["6"] is None]
    outcome = []
    if result["limits_failed"]:
        outcome.append("STOP - обнаружено превышение лимита joint после комиссии")
    else:
        if accepted:
            outcome.append(f"Верхняя граница основного интервала ниже нуля для {', '.join(accepted)}")
        if rejected:
            outcome.append(f"Условие экономии по верхней границе не выполнено для {', '.join(rejected)}")
        if unknown:
            outcome.append(f"UNKNOWN для {', '.join(unknown)}")
    verdict = ". ".join(outcome)

    return f"""# Оборот при двух ограничениях прогнозного лог-роста

{verdict}

На 270 месячных пробах правило joint сравнивается с прежним robust, половиной перехода half, полной целью full и порогом только по историческому прогнозу hist. Каждый пакет начинается с одного и того же сохраненного состояния исторического Келли в данном месяце. Оборот - сумма покупок и продаж, включая обязательные выходы, в долях входящего счета. Текущая комиссия составляет 10 б.п. на сторону. В знаменателе остаются 205 активных проб и 65 без допуска, где действия правил совпадают, в том числе при общем выходе

## Парные изменения оборота

Разность в каждой строке таблицы - joint минус соответствующий контроль. Интервалы получены в 10 000 парных круговых повторах с линейными квантилями 2,5% и 97,5%. Основной блок - 6 месяцев, блоки 3 и 12 проверяют чувствительность. Знак проверен по неокругленной верхней границе. UNKNOWN означает, что численный интервал нельзя раскрыть при заданной опоре либо расчет остановлен

{table}

Необязательная часть оборота положительна на {result['optional']} из 270 дат. Оба прогноза допускают полный отказ от этой части на {result['floor']} из таких дат. Число дат с ростом оборота при добавлении B к порогу H - {result['boosted']} при пороге разности 10⁻¹⁰ входящего счета. Совместное требование дороже половины перехода на {result['above_half']} датах. Превышений хотя бы одного из двух лимитов после комиссии у joint - {result['limits_failed']}

## Почему доля перехода и экономия различаются

Пусть c - исходные доли остающихся бумаг, e - стоимость обязательных выходов. Для общей границы одного выпуска u, заданной после комиссии полного перехода, положим bᵢ = min(cᵢ, u). Суммы P = Σ(zᵢ − bᵢ)₊ и N = Σ(bᵢ − zᵢ)₊ измеряют покупки и продажи от b до полной цели z. Экономный конец y меняет сумму вложений от b на P − N, совершая только покупки при P > N, только продажи при P < N и сохраняя b при равенстве. Поэтому Σyᵢ = Σzᵢ, и любая точка w = (1 − λ)y + λz сохраняет эту стоимость акций

Если исходный вес выше u, его сокращение до bᵢ следует в ту же сторону, что и переход к zᵢ ≤ u. В остальных координатах bᵢ = cᵢ. Поэтому оборот можно разложить на e, продажи Σ(cᵢ − bᵢ) до общего потолка и оборот от b. От b все координаты y лежат между b и z. Оборот от b растет линейно от |P − N| до P + N. Отсюда T(w) = T(y) + 2λ min(P, N). Минимальная допустимая λ дает минимум оборота на отрезке, при min(P, N) = 0 оборот постоянен. Продажи выбывающих на сумму e включены при любом λ, включая λ = 0

От полной цели экономится (1 − λ) × 2 min(P, N). При положительном T(z) относительная экономия всего оборота равна этой величине, деленной на T(z). Половина перехода отменяет половину необязательной части. Доля отмененного общего оборота зависит также от обязательных выходов, сокращений до потолка и чистого изменения объема акций. Допуск δ = ln(1,005)/12 задан в месячном прогнозном лог-росте, поэтому требуемая λ зависит от сценариев и комиссии. Логарифм применяется к каждому сценарию отдельно. Второй прогноз может поднять минимально допустимую λ, что объясняет направление сравнения с hist

После комиссии капитал для проверки лимитов равен 1 − 0,001T(w). Суммарная стоимость акций одинакова по отрезку, покоординатный максимум ограничен общим потолком u, а комиссия не превышает комиссию полного перехода. Поэтому границы 80% на акции и 10% на выпуск, соблюденные в полном переходе, выполняются также на всем отрезке. В расчете обе границы проверены на пакетах напрямую

На вымышленном счете с c = (0,12, 0,02, 0,08), отдельным обязательным выходом e = 0,04 и z = (0,09, 0,08, 0,06) полный оборот равен 0,15. Первая исходная доля выше u = 0,099985. Сокращение до u входит в экономный пакет, его оборот равен 0,09003. В середине отрезка оборот равен 0,120015, а стоимость акций по всему отрезку составляет 0,23. При общем выходе с пустой целью оборот равен e у всех правил, поэтому вклад пробы в каждую разность равен нулю

## Область вывода

Это сравнение оборота внутри заданного отрезка на данных разработки США. Изменения между месяцами не переносятся. Интервалы описывают четыре парных сравнения по одному набору проб. Для вывода о сохранении практической эффективности нужен также критерий последующего чистого лог-роста. Рыночное исполнение, доступность выручки к моменту покупки и годовой риск определяются отдельно
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    out = args.out.resolve()
    if root != HERE.parents[4] or out.is_relative_to(root) or out.exists():
        raise SystemExit("STOP - укажите корень копии и новый каталог выхода вне копии")

    try:
        rows = feed.panel(args.data)
        result = public_result(rows, turnover(rows))
    except FileNotFoundError:
        raise SystemExit("UNKNOWN - отсутствует обязательный файл входа") from None
    except (ValueError, KeyError, TypeError, ArithmeticError):
        raise SystemExit("STOP - не выполнен контракт входа или пакета") from None

    out.mkdir(parents=True)
    (out / "summary.json").write_text(
        json.dumps({"result": result}, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(result), encoding="utf-8")
    if result["limits_failed"]:
        raise SystemExit("STOP - нарушен лимит joint после комиссии")


if __name__ == "__main__":
    main()
