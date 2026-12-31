"""Сводка вложений по архивным состояниям до получения исходов"""

import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2])]
from api import compare
from disclosure import EPS, safe
from r148 import feed

ZERO = feed.ZERO
LEVELS = (0, 50)
FIELDS = ("book", "day", "end", "ready", "a", "c", "plans")
METRICS = (
    "extra_pp", "old_shortfall_pp", "missing_pp", "winner_pct",
    "joint_pct", "full_pct", "retained_gain_pp", "buy_gain_pp",
)


def clip_lead(plans):
    return plans["clip"]["stock"] - plans["ray"]["stock"]


def observe(row, pct):
    cmp = compare(row, pct)
    if cmp["status"] == "STOP":
        return None
    p, full = row["plans"][pct], row["plans"][100]
    best, control = p["best"], p[cmp["winner"]]
    extra, missing = cmp["extra"], cmp["missing"]
    buy_gain = best["buys"] - control["buys"]
    retained_gain = sum(
        (min(c, x) - min(c, y) for c, x, y in zip(row["c"], best["q"], control["q"], strict=True)),
        ZERO,
    )
    full_lead, lead = clip_lead(full), clip_lead(p)
    reversed_order = full_lead > EPS and lead < -EPS
    feed.require(
        extra == retained_gain + buy_gain
        and leading_control(p) == cmp["winner"]
        and extra >= 0 and missing >= 0,
        "Номинал, покупки и контроль",
    )
    return dict(
        extra_pp=extra,
        missing_pp=missing,
        old_shortfall_pp=full["best"]["stock"] - control["stock"],
        winner_pct=control["stock"],
        joint_pct=best["stock"],
        full_pct=full["best"]["stock"],
        retained_gain_pp=retained_gain,
        buy_gain_pp=buy_gain,
        winner=cmp["winner"],
        clip_lead=lead,
        full_clip_material=full_lead > EPS,
        reversal=reversed_order,
    )


def leading_control(plans):
    return max(("clip", "ray"), key=lambda name: (plans[name]["stock"], -plans[name]["cost"], name == "ray"))


def counts(observations):
    common = [x for x in observations if x is not None]
    reversals = [x for x in common if x["reversal"]]
    gains = [x for x in common if x["extra_pp"] > EPS]

    def retention_only(x):
        return x["extra_pp"] > EPS and x["buy_gain_pp"] <= 0

    return dict(
        active_months=len(observations),
        compared=len(common),
        stop=len(observations) - len(common),
        strict_gain=sum(x["extra_pp"] > 0 for x in common),
        material_gain=len(gains),
        full_nominal=sum(x["missing_pp"] == 0 for x in common),
        clip_selected=sum(x["winner"] == "clip" for x in common),
        ray_selected=sum(x["winner"] == "ray" for x in common),
        old_clip_larger=sum(x["clip_lead"] > 0 for x in common),
        old_ray_larger=sum(x["clip_lead"] < 0 for x in common),
        old_equal=sum(x["clip_lead"] == 0 for x in common),
        full_clip_material=sum(x["full_clip_material"] for x in common),
        reversals=len(reversals),
        reversal_ray_selected=sum(x["winner"] == "ray" for x in reversals),
        reversal_equal_to_winner=sum(x["extra_pp"] == 0 for x in reversals),
        reversal_strict_gain=sum(x["extra_pp"] > 0 for x in reversals),
        reversal_material_gain=sum(x["extra_pp"] > EPS for x in reversals),
        gains_with_more_retained=sum(x["retained_gain_pp"] > EPS for x in gains),
        gains_without_more_buying=sum(retention_only(x) for x in gains),
        reversal_gains_without_more_buying=sum(retention_only(x) for x in reversals),
    )


def old_columns(active):
    """Опубликованные ориентиры R147, доступные в текущем потоке"""
    monthly = list(zip(*active.values(), strict=True))
    result = [(feed.ONE,) * len(monthly)]
    for rows in active.values():
        full = [row["plans"][100] for row in rows]
        result.append(tuple(sum(row["a"], ZERO) for row in rows))
        for arm in ("clip", "ray"):
            result.append(tuple(p[arm]["stock"] if p else ZERO for p in full))
        result.append(tuple(p["clip"]["cost"] - p["ray"]["cost"] if p else ZERO for p in full))
    for pct in LEVELS:
        result.append(tuple(
            sum((
                clip_lead(r["plans"][pct]) - clip_lead(r["plans"][100])
                for r in same_day if r["plans"][pct] and r["plans"][100]
            ), ZERO)
            for same_day in monthly
        ))
    return result


def checked_active(rows):
    by_book = {book: [row for row in rows if row["book"] == book] for book in feed.BOOKS}
    calendar = list(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
    active = {}
    for book, data in by_book.items():
        feed.require([(r["day"], r["end"]) for r in data] == calendar, "Календарь")
        active[book] = [row for row in data if row["ready"]]
        feed.require(len(active[book]) == 205, "Активные сигналы")
    dates = [[row["day"] for row in data] for data in active.values()]
    feed.require(all(days == dates[0] for days in dates), "Общие активные даты")
    return active


def summarize(rows):
    active = checked_active(rows)
    references = old_columns(active)
    observations = {
        (pct, book): [observe(row, pct) for row in data]
        for pct in LEVELS for book, data in active.items()
    }
    results = {
        (pct, book): dict(pct=pct, book=book, **counts(records))
        for (pct, book), records in observations.items()
    }
    for field in METRICS:
        for key, records in observations.items():
            column = tuple(r[field] if r else ZERO for r in records)
            result = results[key]
            if safe(column, references):
                result[field] = round(float(100 * sum(column, ZERO) / result["compared"]), 8)
                references.append(column)
            else:
                result[field] = None
    for key, result in results.items():
        comparable = [x for x in observations[key] if x is not None]
        denominator = sum((x["old_shortfall_pp"] for x in comparable), ZERO)
        complete = all(result[name] is not None for name in ("extra_pp", "old_shortfall_pp", "missing_pp"))
        nothing_missing = all(x["missing_pp"] == 0 for x in comparable)
        numerator_public = result["extra_pp"] is not None and result["old_shortfall_pp"] is not None
        result["recovered_shortfall_pct"] = (
            round(float(100 * sum((x["extra_pp"] for x in comparable), ZERO) / denominator), 8)
            if denominator and (complete or (nothing_missing and numerator_public)) else None
        )
    return dict(scope=feed.scope(rows), fee_bp=10, material_threshold_share=str(EPS), results=list(results.values()))


def write(output, summary):
    output.mkdir()
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    table = summary["results"]
    with (output / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(table[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: "UNKNOWN" if v is None else v for k, v in row.items()} for row in table)
    (output / "section.md").write_text(section(summary), encoding="utf-8")


def section(summary):
    first, half = ([r for r in summary["results"] if r["pct"] == pct] for pct in LEVELS)

    def display(value):
        if value is None:
            return "UNKNOWN"
        return f"{value:.3f}".replace(".", ",") if isinstance(value, float) else str(value)

    def table(records, fields):
        return [
            "| Показатель | H | B | M |", "| --- | ---: | ---: | ---: |",
            *(
                f"| {title} | " + " | ".join(display(r[key]) for r in records) + " |"
                for title, key in fields
            ),
        ]

    def bounds(records, key):
        values = [r[key] for r in records]
        if any(value is None for value in values):
            return "UNKNOWN"
        return f"от {display(min(values))} до {display(max(values))}"

    common = (
        ("Сопоставлено активных месяцев", "compared"),
        ("Отказы", "stop"),
        ("Лучшая прежняя схема, %", "winner_pct"),
        ("Совместный выбор, %", "joint_pct"),
        ("При полном зачислении, %", "full_pct"),
        ("Прибавка совместного решения, п.п.", "extra_pp"),
        ("Сохранившийся разрыв к полному зачислению, п.п.", "missing_pp"),
        ("Возвращенная часть разрыва, %", "recovered_shortfall_pct"),
        ("Строгий выигрыш, месяцев", "strict_gain"),
        ("Прибавка больше 10⁻¹⁰ капитала, месяцев", "material_gain"),
        ("Полный номинал достижим, месяцев", "full_nominal"),
    )
    both = sum(r["reversal_material_gain"] for r in first)
    total = sum(r["reversals"] for r in first)
    reversal_held = sum(r["reversal_gains_without_more_buying"] for r in first)
    gain = sum(r["material_gain"] for r in first)
    no_buy_gain = sum(r["gains_without_more_buying"] for r in first)
    old_clip, old_ray, old_equal = (
        sum(r[key] for r in first) for key in ("old_clip_larger", "old_ray_larger", "old_equal")
    )
    gain_half = sum(r["material_gain"] for r in half)
    return "\n".join([
        "# Как сохранить вложения до зачисления выручки",
        "",
        "Сравниваем совместный выбор номиналов с более крупным из двух прежних планов R147 при одинаковой доступности чистых поступлений. Равный номинал разрешается по меньшим расходам, затем в пользу пропорционального сокращения. Комиссия составляет 10 б.п. на сторону. Условия защиты допускают потерю одной позиции и снижение остальных до 25% за первый месяц с возможностью полной продажи на следующем сигнале",
        "",
        "На каждый счет приходится 270 сигналов, из них 205 с выбором бумаг. Средние относятся к общим допустимым активным месяцам, проценты и процентные пункты - к капиталу перед сделкой. Доля возвращенного разрыва равна суммарной прибавке над прежним контролем, деленной на суммарный разрыв между ним и решением при полном зачислении на тех же месяцах. UNKNOWN отмечает величину с недостаточной опорой для публикации",
        "",
        "## До зачисления выручки",
        "",
        f"Совместный выбор добавил в среднем {bounds(first, 'extra_pp')} п.п. входящего капитала в зависимости от счета. Это вернуло {bounds(first, 'recovered_shortfall_pct')}% прежнего разрыва к полному зачислению. Сохранившийся разрыв составил в среднем {bounds(first, 'missing_pp')} п.п.",
        "",
        *table(first, common),
        "",
        "## При доступности половины выручки",
        "",
        f"При половинном зачислении прибавка составила {bounds(half, 'extra_pp')} п.п. на активный месяц. Выигрыш по вложениям превысил порог в {gain_half} случаях на трех счетах",
        "",
        *table(half, common),
        "",
        "## Смена лидера и удержание позиций",
        "",
        f"Без выручки среди прежних схем потолок дает строго больший номинал в {old_clip} случаях, пропорция - в {old_ray}, еще в {old_equal} случаях номиналы равны. При двустороннем пороге 10⁻¹⁰ капитала в {total} случаях преимущество потолка при полном зачислении сменилось преимуществом пропорции без выручки. В {both} из этих случаев совместный выбор добавил больше порога сверх лучшей прежней схемы, в {reversal_held} из них при прежнем или меньшем номинале покупок",
        "",
        *table(first, (
            ("Выбран прежний план с потолком, месяцев", "clip_selected"),
            ("Выбран прежний пропорциональный план, месяцев", "ray_selected"),
            ("Равные номиналы прежних планов, месяцев", "old_equal"),
            ("Смена знака с учетом порога, месяцев", "reversals"),
            ("В том числе точное равенство с лучшим прежним, месяцев", "reversal_equal_to_winner"),
            ("В том числе строгий выигрыш, месяцев", "reversal_strict_gain"),
            ("В том числе выигрыш свыше порога, месяцев", "reversal_material_gain"),
            ("Выигрыш свыше порога и больше удержано, месяцев", "gains_with_more_retained"),
            ("Выигрыш свыше порога без роста покупок, месяцев", "gains_without_more_buying"),
            ("Прирост удержанного номинала, п.п.", "retained_gain_pp"),
            ("Прирост покупок, п.п.", "buy_gain_pp"),
        )),
        "",
        f"Вложения состоят из удержанной части прежних позиций и покупок. В {no_buy_gain} из {gain} случаев с прибавкой свыше порога совместный план увеличивает вложения за счет удержанных бумаг при прежнем или меньшем номинале покупок. Удержание в пределах целей позволяет сохранить часть номинала без расхода доступной кассы",
        "",
        "Например, на вымышленном счете с нулевой кассой четыре бумаги уже имеются и четыре предстоит купить, а обычная цель равна 7% капитала на бумагу. Для обеих прежних схем положительный размер пакета требует покупок, поэтому вложения равны нулю. Совместный план оставляет по 7% на каждой из четырех уже имеющихся позиций и сохраняет 28% капитала в акциях",
        "",
        "Каждый опыт относится к одному сигналу из прежнего состояния счета. Вывод касается достижимого непрерывного номинала при заданных издержках и сроках, с гарантией зачисления остатка выручки к следующей оценке. Годовой VaR, фактическое исполнение и результат самостоятельной траектории находятся за пределами сравнения",
    ]) + "\n"


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    feed.require(root.resolve() == HERE.parents[4], "Корень копии")
    rows = tuple({key: row[key] for key in FIELDS} for row in feed.walk(data))
    write(output, summarize(rows))
