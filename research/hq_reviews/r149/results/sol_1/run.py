"""Один проход по сигналам и разрешенная агрегированная выдача"""

import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2])]
from api import compare
from disclosure import EPS, publishable
from r149 import feed

ZERO = Q(0)
FIELDS = ("book", "day", "end", "ready", "a", "c", "e", "plans")


def valid_limits(plan, targets):
    q, stock = plan["q"], plan["stock"]
    high = max(q, default=ZERO)
    capital = 1 - plan["cost"]
    return (
        sum(q, ZERO) == stock and high == plan["high"]
        and all(0 <= value <= target for value, target in zip(q, targets, strict=True))
        and 10 * high <= capital and 5 * stock <= 4 * capital
    )


def observe(row, pct):
    compared = compare(row, pct)
    if compared is None:
        return None
    plans, full = row["plans"][pct], row["plans"][100]["best"]
    j, k, w = plans["best"], plans["simple"], plans[plans["winner"]]
    c, e = row["c"], row["e"]
    gap, recovered = compared["gap"], compared["recovered"]
    joint_minus_w = sum((x - y for x, y in zip(j["q"], w["q"], strict=True)), ZERO)
    feed.require(gap >= 0 and gap + recovered == joint_minus_w, "Разложение номинала")
    feed.require(all(valid_limits(p, row["a"]) for p in (j, k, w)), "Лимиты после расходов")

    u, v = feed.rates(0)
    available = 1 - sum(c, e) + Q(pct, 100) * (1 - v) * full["sells"]
    bounded = full["stock"] - full["buys"] + min(full["buys"], available / (1 + u))
    feed.require(
        k["stock"] == bounded and min(*k["margins"], k["free"]) >= 0
        and all(x <= y for x, y in zip(k["q"], full["q"], strict=True))
        and (gap == 0 or compared["outside"])
        and (pct != 100 or not compared["changed"]),
        "Граница полного состава",
    )

    # При qJ сверх q* различаем добавочное удержание и покупку
    above = [(x, y, held) for x, y, held in zip(j["q"], full["q"], c, strict=True) if x > y]
    retained = any(min(x, held) > y for x, y, held in above)
    purchased = any(x > max(y, held) for x, y, held in above)
    return dict(
        **compared, retained=retained, purchased=purchased, old_gain=joint_minus_w,
        same_buys=j["buys"] == k["buys"],
        saved_sales=gap == k["sells"] - j["sells"],
    )


def counts(observations):
    common = [x for x in observations if x is not None]
    check_status = "OK" if len(common) == len(observations) and common else "UNKNOWN"
    return dict(
        active_months=len(observations),
        compared=len(common),
        stop=len(observations) - len(common),
        same_positions=sum(not x["changed"] for x in common),
        same_nominal_different_positions=sum(x["changed"] and x["gap"] == 0 for x in common),
        strict_gain=sum(x["gap"] > 0 for x in common),
        material_gain=sum(x["gap"] > EPS for x in common),
        k_below_w=sum(x["recovered"] < 0 for x in common),
        k_below_w_material=sum(x["recovered"] < -EPS for x in common),
        prior_material=sum(x["old_gain"] > EPS for x in common),
        material_residual_on_prior_gain=sum(x["old_gain"] > EPS and x["gap"] > EPS for x in common),
        outside=sum(x["outside"] for x in common),
        strict_gain_outside=sum(x["gap"] > 0 and x["outside"] for x in common),
        outside_equal_nominal=sum(x["outside"] and x["gap"] == 0 for x in common),
        outside_only_retention=sum(x["retained"] and not x["purchased"] for x in common),
        outside_only_purchases=sum(x["purchased"] and not x["retained"] for x in common),
        outside_both=sum(x["retained"] and x["purchased"] for x in common),
        same_buy_volume=sum(x["same_buys"] for x in common),
        gap_equals_sales_saved=sum(x["saved_sales"] for x in common),
        decomposition=check_status,
        limits_10_80=check_status,
        target_bound=check_status,
    )


def prior_columns(active):
    """Ранее раскрытые величины базового режима на том же календаре"""
    monthly = list(zip(*active.values(), strict=True))
    columns = [(Q(1),) * len(monthly)]

    def value(p, arm, field):
        if p is None:
            return ZERO
        return p[p["winner"] if arm == "winner" else arm][field]

    for book, data in active.items():
        full = [row["plans"][100] for row in data]
        columns.extend((
            tuple(sum(row["a"], ZERO) for row in data),
            tuple(value(p, "best", "stock") for p in full),
            tuple(value(p, "ray", "stock") for p in full),
            tuple(value(p, "clip", "cost") - value(p, "ray", "cost") for p in full),
        ))
        for pct in (0, 50):
            plans = [row["plans"][pct] for row in data]
            if pct == 0 or book in ("H", "B"):
                for arm in ("best", "winner"):
                    columns.append(tuple(value(p, arm, "stock") for p in plans))
            else:
                columns.append(tuple(value(p, "best", "stock") - value(p, "winner", "stock") for p in plans))
            if pct == 50:
                columns.append(tuple(value(p, "best", "buys") - value(p, "winner", "buys") for p in plans))
    for pct in (0, 50):
        columns.append(tuple(
            sum((
                value(r["plans"][pct], "clip", "stock") - value(r["plans"][pct], "ray", "stock")
                - value(r["plans"][100], "clip", "stock") + value(r["plans"][100], "ray", "stock")
                for r in same_day
            ), ZERO)
            for same_day in monthly
        ))
    return columns


def summarize(rows):
    calendar = list(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
    active = {}
    for book in feed.BOOKS:
        records = [row for row in rows if row["book"] == book]
        feed.require([(r["day"], r["end"]) for r in records] == calendar, "Календарь")
        active[book] = [row for row in records if row["ready"]]
        feed.require(len(active[book]) == 205, "Активные сигналы")
    dates = [[row["day"] for row in records] for records in active.values()]
    feed.require(all(days == dates[0] for days in dates), "Общие активные даты")

    references = prior_columns(active)
    results = []
    for pct in feed.LEVELS:
        for book, data in active.items():
            obs = [observe(row, pct) for row in data]
            result = dict(book=book, pct=pct, **counts(obs))
            result.update(mean_gap_pp=None, mean_status="COUNTS_ONLY")
            if pct == 0:
                result["mean_status"] = "UNKNOWN"
                if result["compared"] == result["active_months"]:
                    gap = tuple(x["gap"] for x in obs)
                    recovered = tuple(x["recovered"] for x in obs)
                    if publishable(gap, recovered, references):
                        result["mean_gap_pp"] = round(float(100 * sum(gap, ZERO) / len(obs)), 8)
                        result["mean_status"] = "OK"
                        references.extend((gap, recovered))
            results.append(result)
    return dict(
        scope=feed.scope(rows), fee_bp=10, material_threshold_share=str(EPS), results=results
    )


def section(summary):
    def display(value):
        if value is None:
            return "UNKNOWN"
        return f"{value:.3f}".replace(".", ",") if isinstance(value, float) else str(value)

    def table(results, fields):
        return [
            "| Показатель | H | B | M |", "| --- | ---: | ---: | ---: |",
            *(
                f"| {title} | " + " | ".join(display(r[k]) for r in results) + " |"
                for title, k in fields
            ),
        ]

    records = {pct: [r for r in summary["results"] if r["pct"] == pct] for pct in feed.LEVELS}
    without = records[0]
    strict = sum(r["strict_gain"] for r in without)
    previous = sum(r["prior_material"] for r in without)
    remains = sum(r["material_residual_on_prior_gain"] for r in without)
    held_only = sum(r["outside_only_retention"] for r in without)
    held_and_bought = sum(r["outside_both"] for r in without)
    same_purchases = sum(r["same_buy_volume"] for r in without)
    equal_different = sum(r["same_nominal_different_positions"] for r in without)
    half_gains = sum(r["material_gain"] for r in records[50])
    means = [r["mean_gap_pp"] for r in without]
    primary_finding = [
        f"Совместный выбор добавил в среднем от {display(min(means))} до {display(max(means))} п.п. входящего капитала на активный месяц в зависимости от счета",
        "",
    ] if all(value is not None for value in means) else []
    common = (
        ("Сопоставлено активных месяцев", "compared"),
        ("Отказы", "stop"),
        ("Одинаковые позиции, месяцев", "same_positions"),
        ("Одинаковый номинал при разном составе, месяцев", "same_nominal_different_positions"),
        ("Строгая прибавка J к K, месяцев", "strict_gain"),
        ("Прибавка J к K больше 10⁻¹⁰ капитала, месяцев", "material_gain"),
        ("Выход J за хотя бы одну полную цель, месяцев", "outside"),
        ("Строгая прибавка с выходом за полные цели, месяцев", "strict_gain_outside"),
    )
    primary = (
        ("Средняя прибавка J к K, п.п. входящего капитала", "mean_gap_pp"),
        ("K уступает W по номиналу, месяцев", "k_below_w"),
        ("Сверх полной цели только удержанием, месяцев", "outside_only_retention"),
        ("Сверх полной цели только покупками, месяцев", "outside_only_purchases"),
        ("Сверх полной цели удержанием и покупками, месяцев", "outside_both"),
        ("Сверх полной цели при равном номинале, месяцев", "outside_equal_nominal"),
        ("Одинаковый номинал покупок J и K, месяцев", "same_buy_volume"),
        ("Разложение номинала относительно W", "decomposition"),
        ("Лимиты 10/80 после комиссии", "limits_10_80"),
    )
    return "\n".join([
        "# Что остается после сокращения только покупок",
        "",
        "Сравнение проведено на прежних состояниях трех счетов США. J учитывает кассу при выборе позиций. K сохраняет все продажи полного решения q* и пропорционально сокращает только покупки. W выбирает больший по вложениям из двух прежних планов при той же доступности выручки. На каждом сигнале действует комиссия 10 б.п. на сторону, месячный стресс с полной потерей одной позиции, снижением остальных на 25% и возможностью последующей ликвидации",
        "",
        "У каждого счета 270 месячных переходов, включая 205 с выбором бумаг. Для номинала знаменатель составляет 205 активных месяцев на счет. Строгий выигрыш определен по точным долям, содержательный - по порогу 10⁻¹⁰ входящего капитала. UNKNOWN отмечает величину с недостаточной опорой. При половине и полной доступности выручки выводятся счетчики",
        "",
        "## До зачисления выручки",
        "",
        *primary_finding,
        f"Из {previous} состояний, где прежняя прибавка J к W превышала порог, в {remains} сохраняется прибавка J к K выше того же порога. Все {strict} строгих прибавок J к K потребовали превысить хотя бы одну полную цель",
        "",
        *table(without, (*common, *primary)),
        "",
        "## Доступна половина чистой выручки",
        "",
        f"При половинном зачислении прибавка выше порога сохраняется в {half_gains} состояниях трех счетов",
        "",
        *table(records[50], common),
        "",
        "## Доступна вся чистая выручка",
        "",
        *table(records[100], common),
        "",
        "## Когда необходим выход за полный состав",
        "",
        "Для любого плана q в пределах q* обозначим удержанный номинал через R, а номинал покупок через P. Тогда вложения равны R + P, продажи равны U − R, где U включает исходные позиции и обязательные выходы. При q ≤ q* удержания и покупки ограничены соответствующими объемами полного плана R* и P*. Пусть F = 1 − U, u и v - ставки покупки и продажи, r = ρ(1 − v), где ρ - доступная доля поступлений. Касса ограничивает P величиной (F + r(U − R))/(1 + u)",
        "",
        "Верхняя граница вложений равна меньшей из величин R + P* и [F + rU]/(1 + u) + [1 − r/(1 + u)]R. Обе растут по R в рассматриваемом режиме. Поэтому верхняя граница достигается при R = R*. Именно столько удерживает K, а покупки урезаются до кассового предела. Допустимость K проверена на каждом сопоставленном сигнале. Следовательно, превысить его номинал можно только за счет выхода хотя бы за одну координату q*. Выход считается относительно полного защищенного плана, позиции остаются в пределах обычных целей и лимитов",
        "",
        f"До зачисления общий номинал покупок совпал у J и K в {same_purchases} активных состояниях. Сверх q* в {held_only} случаях увеличилось только удержание, а в {held_and_bought} одновременно появлялись удержания и покупки сверх отдельных целей. При неизменной сумме покупок это означает их перераспределение между бумагами. Еще в {equal_different} случаях составы J и K различались при равном номинале",
        "",
        "В вымышленном счете на 100 USD уже есть первая позиция на 9 USD, обязательные выходы составляют 91 USD, касса равна нулю. Обычные цели равны 9 и 2 USD, после будущей ликвидации требуется сохранить 94 USD. При полном зачислении первая цель после защиты равна примерно 5,40 USD. K оставляет ее на этом уровне и отменяет новые покупки. J удерживает примерно 5,91 USD первой бумаги при тех же нулевых покупках. Вся прибавка в этом примере получена сохранением части назначенной продажи",
        "",
        "Проверка относится к непрерывным номиналам отдельных сигналов, к заданным срокам получения денег и условию последующей ликвидации. Годовой VaR, независимый результат и фактическое исполнение остаются UNKNOWN",
    ]) + "\n"


def write(output, summary):
    output.mkdir()
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    data = summary["results"]
    with (output / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(data[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({
            k: row["mean_status"] if k == "mean_gap_pp" and v is None else v for k, v in row.items()
        } for row in data)
    (output / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    feed.require(root.resolve() == HERE.parents[4], "Корень копии")
    rows = tuple({key: row[key] for key in FIELDS} for row in feed.walk(data))
    write(output, summarize(rows))
