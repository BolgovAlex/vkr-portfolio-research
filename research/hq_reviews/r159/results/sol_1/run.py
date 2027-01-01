"""Открытые результаты R159 Sol 1"""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from api import CONTROLS, feed, timing


MIN_SUPPORT = 5
MEASURES = ("mean", "low", "high")


def public_result(rows, result):
    """Убрать слабую опору, включая контраст с fixed по равному бюджету"""
    delta = [row["turn"]["fixed"] - row["turn"]["past"] for row in rows]
    has_contrast = any(delta)
    sparse_contrast = has_contrast and sum(abs(v) > feed.EPS for v in delta) < MIN_SUPPORT

    effects = {}
    for block, effect in result["past_effect"].items():
        permitted = min(effect["support"]) >= MIN_SUPPORT and not sparse_contrast
        if permitted and has_contrast:
            permitted = min(feed.interval(delta, int(block))["support"]) >= MIN_SUPPORT
        effects[block] = {key: effect[key] for key in MEASURES} if permitted else None
    return dict(result, past_effect=effects)


def pp(value):
    return f"{100 * value:+.3f}".replace(".", ",")


def section(result):
    stages = [
        "| Контроль | Joint больше | Joint меньше | Разность в допуске |",
        "|---|---:|---:|---:|",
    ]
    for control in CONTROLS:
        more, less = result["more"][control], result["less"][control]
        stages.append(f"| {control} | {more} | {less} | {270 - more - less} |")
    stages = "\n".join(stages)

    intervals = [
        "| Блок, мес. | Среднее, п.п. | Нижняя, п.п. | Верхняя, п.п. |",
        "|---|---:|---:|---:|",
    ]
    for block, effect in result["past_effect"].items():
        if effect is None:
            intervals.append(f"| {block} | UNKNOWN | | |")
        else:
            mean, low, high = (pp(effect[key]) for key in MEASURES)
            intervals.append(f"| {block} | {mean} | {low} | {high} |")
    intervals = "\n".join(intervals)
    main = result["past_effect"]["6"]
    if main is None:
        finding = "Размер разности с past имеет статус UNKNOWN по правилам опоры"
    elif main["high"] < 0:
        finding = f"Joint расходует в среднем меньше оборота, чем past. Разность {pp(main['mean'])} п.п., основной интервал целиком ниже нуля"
    elif main["low"] > 0:
        finding = f"Joint расходует в среднем больше оборота, чем past. Разность {pp(main['mean'])} п.п., основной интервал целиком выше нуля"
    else:
        finding = f"Средняя разность joint минус past равна {pp(main['mean'])} п.п. Основной интервал включает ноль"
    violations = result["violations"]

    return f"""# Что сравнивает постоянная доля при равном обороте

У joint и fixed совпали суммарные нормированные оборот, покупки, продажи и комиссия. В {result['active']} из 270 месячных проб была положительная переменная часть оборота. В этих пробах fixed перераспределяет объем между датами при том же календарном бюджете. {finding}

Все три правила используют одно и то же состояние исторического счета H на каждой дате, одинаковую стоимость акций после перехода и обязательные выходы. В календарь входят 205 проб с доступной корзиной и 65 с общим выходом. Ставка текущей сделки 10 б.п. на сторону. Состояние между пробами не меняется вследствие этих решений

## Равенство оборота, покупок и продаж

Пусть Dₜ = 2 min(Pₜ,Nₜ) - необязательная часть оборота в пробе t, αₜ - доля перехода joint. Оборот при доле λ равен Tₜ(y) + Dₜλ. Из равенства сумм следует ΣDₜλ* = ΣDₜαₜ. При ΣDₜ > 0 единственная постоянная доля имеет вид λ* = ΣDₜαₜ / ΣDₜ. Это среднее с весами Dₜ, поэтому лежит в [0, 1]. Доля fixed рассчитана по сигналам всего календаря и служит ретроспективным контролем. Past на каждой дате использует ту же формулу по строго более ранним сигналам, с начальной долей 1/2. При Dₜ = 0 пакет сохраняется. Если ΣDₜ = 0, равенство оборота выполняется при любой постоянной доле и пакеты тождественны на всем календаре

На каждой дате обозначим покупки Bₜ и продажи Sₜ с учетом обязательного выхода eₜ. Оборот равен Bₜ + Sₜ. Чистая покупка Bₜ − Sₜ = Σwᵢ − Σcᵢ − eₜ одинакова для трех правил, поскольку стоимость акций после перехода Σwᵢ фиксирована. Поэтому разность оборота на дате поровну делится между разностями покупок и продаж. При равном календарном обороте у joint и fixed по отдельности совпадают суммы покупок и суммы продаж. При одной ставке совпадает и комиссия. Суммы выражены в долях входящей стоимости каждой пробы. Для вывода о суммах в долларах нужны денежные базы

В расчете проверены сохранение стоимости акций, обязательные выходы и тождества по покупкам и продажам. Во всех трех правилах выполнены пределы 80% на акции и 10% на выпуск от стоимости счета после комиссии при зачете всей чистой выручки

## Распределение сделок по датам

Все столбцы используют знаменатель 270. За изменение считаем разность оборота joint минус контроль по модулю больше 10⁻¹⁰ входящего счета

{stages}

95% интервалы для joint минус past получены в 10 000 парных круговых повторах по линейным квантилям 2,5% и 97,5%. Основной блок - 6 месяцев, блоки 3 и 12 проверяют чувствительность. UNKNOWN означает подавление при недостаточной опоре

{intervals}

После снятия двух прогнозных ограничений хотя бы одно из них нарушается у fixed в {violations['fixed']} пробах, у past - в {violations['past']}, у joint - в {violations['joint']}. Нарушения контролей возникают только при доле ниже доли joint. Для каждой модели допустимые доли образуют интервал до единицы, поскольку прогнозный лог-рост вогнут по доле и полная цель удовлетворяет порогу. Если сохранить оба требования и строго равный суммарный оборот, все доли на датах с Dₜ > 0 должны совпасть с нижней границей совместного допуска. Это утверждение относится к точной границе при заданных прогнозах, расчет проверяет нарушения с допуском 10⁻¹⁴ в логарифмах

## Искусственный пример и область вывода

Пусть D₁ = 0,08 и D₂ = 0,16, доли joint равны 1/4 и 3/4. Переменный бюджет равен 0,14. Простое среднее 1/2 дало бы 0,12. Взвешенная доля 7/12 восстанавливает бюджет 0,14, распределяя его иначе. Если на каждой дате остается только изолированный обязательный выход, то Dₜ = 0, и ни одна доля не меняет его размер, покупки или комиссию

Это проверка оборота и прогнозных ограничений на отдельных пробах разработки США. Для ответа о пользе выбора момента сделки нужен парный результат по последующему чистому росту. Реальное исполнение, доступность выручки до покупки и годовой риск требуют отдельных проверок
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
        result = public_result(rows, timing(rows))
    except FileNotFoundError:
        raise SystemExit("UNKNOWN - отсутствует обязательный файл входа") from None
    except (ValueError, KeyError, TypeError, ArithmeticError):
        raise SystemExit("STOP - нарушен контракт входа или бюджета сделки") from None

    out.mkdir(parents=True)
    (out / "summary.json").write_text(
        json.dumps({"result": result}, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(result), encoding="utf-8")


if __name__ == "__main__":
    main()
