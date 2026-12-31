"""Парные счетчики по готовым целым позициям"""

from collections import Counter
import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from api import feed, measure

ZERO = Q(0)
CELLS = ("both", "only_K", "only_J", "neither")
STATUSES = ("FULL", "PARTIAL", "UNKNOWN", "INACTIVE", "STOP")
REASONS = ("IDENTITY", "CONFLICT", "NO_PATH", "BASIS", "ENTRY", "MARK")


def sign(value):
    return (value > 0) - (value < 0)


def winner(gap):
    return {1: "J_higher", 0: "equal", -1: "K_higher"}[sign(gap)]


def pair_cell(k, j):
    return ("neither", "only_J", "only_K", "both")[2 * k + j]


def sign_changes(row, arm, signed):
    """Направления на полностью известных выпусках"""
    raw = (
        (goal - c, z, order)
        for goal, c, z, order in zip(row["plans"][arm]["q"], row["c"], row["z"], signed, strict=True)
        if z is not None
    )
    lost_sale = lost_buy = floor_diff = False
    for delta, price, order in raw:
        feed.require(sign(order) in (0, sign(delta)), "Направление целой заявки")
        lost_sale |= delta < 0 and order == 0
        lost_buy |= delta > 0 and order == 0
        floor_diff |= order != delta // price
    return dict(sale_disappears=lost_sale, buy_disappears=lost_buy, floor_change_differs=floor_diff)


def audit_arm(row, arm):
    initial = measure(row, arm)
    if initial is None:
        return None
    p = row["plans"][arm]
    rescued = False
    if not initial["robust"] and any(d > 0 for d in initial["signed"]):
        zero_buys = feed.scale(row, p["n"], ZERO)
        no_purchase = measure(row, arm, zero_buys)
        feed.require(
            all(a == min(0, b) for a, b in zip(no_purchase["signed"], initial["signed"], strict=True)),
            "Продажи при сокращении покупок",
        )
        rescued = no_purchase["robust"]
    result = {key: initial[key] for key in ("sales", "full", "robust", "failed")}
    result["rescued"] = rescued
    if p["status"] == "FULL":
        continuous = feed.previous.point(row, p["q"], 0)
        result["continuous_full"] = min(*continuous["margins"], continuous["free"]) >= 0
        result.update(sign_changes(row, arm, initial["signed"]))
    feed.require(not result["robust"] or result["full"], "Устойчивость включает полное исполнение")
    return result


def audit(row):
    statuses = {arm: row["plans"][arm]["status"] for arm in feed.ARMS}
    feed.require(all(s in STATUSES for s in statuses.values()), "Статус входа")
    reasons = set()
    if "UNKNOWN" in statuses.values():
        reasons = {why for m, why in zip(row["m"], row["reason"], strict=True) if m is None}
        feed.require(reasons and reasons <= set(REASONS), "Причины пропуска остатка")
    details = {arm: audit_arm(row, arm) for arm in feed.ARMS}
    signs = kept_equal_by_floor = None
    if all(s == "FULL" for s in statuses.values()):
        plans = row["plans"]
        continuous = {a: sum(plans[a]["q"], ZERO) for a in feed.ARMS}
        whole = {a: sum(feed.mark(row, plans[a]["n"]), ZERO) for a in feed.ARMS}
        signs = winner(continuous["J"] - continuous["K"]), winner(whole["J"] - whole["K"])
        kept_equal_by_floor = plans["K"]["n"] == plans["J"]["n"] and plans["K"]["q"] != plans["J"]["q"]
    return dict(book=row["book"], day=row["day"], statuses=statuses, reasons=reasons,
                details=details, signs=signs, kept_equal_by_floor=kept_equal_by_floor)


def distribution(pairs, attribute):
    cells = Counter(pair_cell(*(r["details"][a][attribute] for a in feed.ARMS)) for r in pairs)
    return {cell: cells[cell] for cell in CELLS}


def pass_rate(arms):
    n = len(arms)
    full = sum(r["full"] for r in arms)
    robust = sum(r["robust"] for r in arms)
    return dict(
        denominator=n, sales=sum(r["sales"] for r in arms),
        full_pass=full, robust_pass=robust,
        full_pct=round(100 * full / n, 2) if n else None,
        robust_pct=round(100 * robust / n, 2) if n else None,
        full_only=full - robust,
        rescued_by_buy_trim=sum(r["rescued"] for r in arms),
    )


def failure_patterns(pairs):
    patterns = Counter(
        (pair_cell(r["details"]["K"]["robust"], r["details"]["J"]["robust"]),
         r["details"]["K"]["failed"], r["details"]["J"]["failed"])
        for r in pairs
    )
    return [
        dict(cell=cell, K_failed=k, J_failed=j, states=number)
        for (cell, k, j), number in sorted(patterns.items())
    ]


def paired(pairs):
    return dict(
        denominator=len(pairs),
        months=len({r["day"] for r in pairs}),
        status="OK" if pairs else "UNKNOWN",
        sales=distribution(pairs, "sales"),
        full=distribution(pairs, "full"), robust=distribution(pairs, "robust"),
        arms={arm: pass_rate([r["details"][arm] for r in pairs]) for arm in feed.ARMS},
    )


def rounding(pairs):
    signs = Counter(r["signs"] for r in pairs)
    details = {}
    for arm in feed.ARMS:
        rec = [r["details"][arm] for r in pairs]
        details[arm] = dict(
            full_lost=sum(r["continuous_full"] and not r["full"] for r in rec),
            full_gained=sum(not r["continuous_full"] and r["full"] for r in rec),
            sale_disappears=sum(r["sale_disappears"] for r in rec),
            buy_disappears=sum(r["buy_disappears"] for r in rec),
            floor_change_differs=sum(r["floor_change_differs"] for r in rec),
        )
    return dict(
        equal_targets_after_floor=sum(r["kept_equal_by_floor"] for r in pairs),
        sign_transitions=[
            dict(continuous=a, whole=b, states=n) for (a, b), n in sorted(signs.items())
        ],
        arms=details,
    )


def report(records):
    full_pairs = [r for r in records if all(s == "FULL" for s in r["statuses"].values())]
    main = [r for r in full_pairs if any(p["sales"] for p in r["details"].values())]
    partial_pairs = [r for r in records if all(s == "PARTIAL" for s in r["statuses"].values())]
    status_pairs = Counter(tuple(r["statuses"][arm] for arm in feed.ARMS) for r in records)
    unmatched = sum(n for (a, b), n in status_pairs.items() if (a == "FULL") != (b == "FULL"))
    covered = {arm: Counter(r["statuses"][arm] for r in records) for arm in feed.ARMS}
    unknown_reasons = {}
    for why in REASONS:
        impacted = [r for r in records if why in r["reasons"]]
        if impacted:
            unknown_reasons[why] = dict(states=len(impacted), months=len({r["day"] for r in impacted}))
    primary = paired(main)
    primary["failure_patterns"] = failure_patterns(main)
    primary["failed_checks"] = {
        arm: {key: sum(key in r["details"][arm]["failed"] for r in main) for key in feed.CHECKS}
        for arm in feed.ARMS
    }
    return dict(
        states=len(records),
        coverage={
            arm: {status: covered[arm][status] for status in STATUSES} for arm in feed.ARMS
        },
        status_pairs=[dict(K=a, J=b, states=n) for (a, b), n in sorted(status_pairs.items())],
        one_full=unmatched,
        neither_full=len(records) - len(full_pairs) - unmatched,
        unknown_reasons=unknown_reasons,
        primary=primary,
        all_full=paired(full_pairs),
        all_full_rounding=rounding(full_pairs),
        primary_rounding=rounding(main),
        both_partial=paired(partial_pairs),
        own_full_with_sales={
            arm: pass_rate([r["details"][arm] for r in records
                            if r["statuses"][arm] == "FULL" and r["details"][arm]["sales"]])
            for arm in feed.ARMS
        },
        partial_by_arm={
            arm: pass_rate([r["details"][arm] for r in records if r["statuses"][arm] == "PARTIAL"])
            for arm in feed.ARMS
        },
    )


def summarize(rows):
    by_book = {book: [r for r in rows if r["book"] == book] for book in feed.BOOKS}
    feed.require(all([r["day"] for r in data] == list(feed.DAYS) for data in by_book.values()), "Календарь")
    feed.require(len(rows) == sum(map(len, by_book.values())), "Состав счетов")
    return dict(
        scope=dict(months=len(feed.DAYS), states=len(rows)),
        books={"ALL": report(rows), **{book: report(data) for book, data in by_book.items()}},
    )


def section(summary):
    groups = summary["books"]
    overall = groups["ALL"]
    base = overall["primary"]
    robust = base["robust"]
    direction = sign(robust["only_K"] - robust["only_J"])
    conclusion = (
        "В наблюдаемой полной парной выборке K проходит чаще"
        if direction > 0 else
        "В наблюдаемой полной парной выборке J проходит чаще"
        if direction < 0 else "На этой выборке число допусков K и J совпало"
    )
    if not base["denominator"]:
        conclusion = "Основное сравнение имеет статус UNKNOWN"
        support = ""
    else:
        support = (
            f"При недоисполнении K проходит в {base['arms']['K']['robust_pass']} из {base['denominator']} пар, "
            f"J - в {base['arms']['J']['robust_pass']} из {base['denominator']}. "
            f"Только K проходит в {robust['only_K']} парах, только J - в {robust['only_J']}"
        )

    def pair_line(label, lookup):
        return f"| {label} | " + " | ".join(str(lookup(g)) for g in groups.values()) + " |"

    header = ["| Показатель | Все счета | H | B | M |", "| --- | ---: | ---: | ---: | ---: |"]
    cell_names = dict(both="Оба проходят", only_K="Только K", only_J="Только J", neither="Ни один")
    coverage = [
        pair_line("Общие FULL", lambda g: g["all_full"]["denominator"]),
        pair_line("FULL только у одного", lambda g: g["one_full"]),
        pair_line("Общие PARTIAL", lambda g: g["both_partial"]["denominator"]),
        pair_line("Общие UNKNOWN", lambda g: sum(
            r["states"] for r in g["status_pairs"] if r["K"] == r["J"] == "UNKNOWN"
        )),
    ]
    reasons = [
        f"| {why} | {r['states']} | {r['months']} |" for why, r in overall["unknown_reasons"].items()
    ]
    if not reasons:
        reasons = ["| Пропусков | 0 | 0 |"]
    checks = dict(free="Касса", due="Ближайший срок", remaining="Сроки после продажи",
                  issuer="Лимит выпуска", stocks="Лимит акций")

    def failed_label(keys):
        return ", ".join(checks[key] for key in keys) if keys else "Допуск"

    mechanisms = [
        f"| {cell_names[p['cell']]} | {failed_label(p['K_failed'])} | {failed_label(p['J_failed'])} | {p['states']} |"
        for p in base["failure_patterns"]
    ]
    sign_cases = [
        pair_line(label, lambda g: sum(
            r["states"] for r in g["all_full_rounding"]["sign_transitions"] if predicate(r)
        ))
        for label, predicate in (
            ("J выше после округления", lambda r: r["whole"] == "J_higher"),
            ("Поровну после округления", lambda r: r["whole"] == "equal"),
            ("K выше после округления", lambda r: r["whole"] == "K_higher"),
            ("Сохранилось превосходство J из непрерывного плана",
             lambda r: r["continuous"] == r["whole"] == "J_higher"),
        )
    ]
    effect = [
        pair_line("Целые цели совпали при разных непрерывных", lambda g: g["all_full_rounding"]["equal_targets_after_floor"]),
        *(
            pair_line(f"{arm}, {label}", lambda g: g["all_full_rounding"]["arms"][arm][key])
            for arm in feed.ARMS for key, label in (
                ("full_lost", "после округления утрачен допуск при полном исполнении"),
                ("full_gained", "после округления появился допуск при полном исполнении"),
                ("sale_disappears", "исчезла хотя бы одна продажа"),
                ("buy_disappears", "исчезла хотя бы одна покупка"),
                ("floor_change_differs", "округление изменения дало бы другой пакет"),
            )
        ),
    ]
    rate_lines = []
    for label, scope in (
        ("Все общие FULL", overall["all_full"]["arms"]),
        ("Собственные FULL с продажей", overall["own_full_with_sales"]),
        ("Собственные PARTIAL, диагностика", overall["partial_by_arm"]),
    ):
        for arm in feed.ARMS:
            r = scope[arm]
            fraction = "UNKNOWN" if r["robust_pct"] is None else f"{r['robust_pct']:.2f}%".replace(".", ",")
            rate_lines.append(f"| {label} | {arm} | {r['robust_pass']} из {r['denominator']} | {fraction} |")
    return "\n".join([
        "# Целые заявки при риске недоисполнения продажи",
        "",
        "K сокращает только покупки, J совместно выбирает позиции. Сравнение использует условные отметки на сигнале и комиссию 10 б.п. Покупки финансируются прежней кассой. Отдельно подтвержденные выходы входят в оценку после расчетов, а доступные на покупку деньги определяются до зачисления выручки",
        "",
        f"В исходной панели {summary['scope']['states']} состояний на {summary['scope']['months']} месячных сигналах. Основной знаменатель - {base['denominator']} полных пар с продажей хотя бы в одном плане на {base['months']} разных месяцах. Счета на одном месяце зависимы",
        "",
        f"{conclusion}. {support}" if support else conclusion,
        "",
        *header,
        pair_line("Основные пары", lambda g: g["primary"]["denominator"]),
        pair_line("Разных месяцев в основных парах", lambda g: g["primary"]["months"]),
        *(pair_line(f"Продажа - {label}", lambda g: g["primary"]["sales"][cell])
          for cell, label in (("both", "у обоих"), ("only_K", "только у K"), ("only_J", "только у J"))),
        *(pair_line(f"Полное исполнение - {label}", lambda g: g["primary"]["full"][cell])
          for cell, label in cell_names.items()),
        *(pair_line(f"Одна непроданная акция - {label}", lambda g: g["primary"]["robust"][cell])
          for cell, label in cell_names.items()),
        pair_line("K, сокращение покупок может восстановить допуск", lambda g: g["primary"]["arms"]["K"]["rescued_by_buy_trim"]),
        pair_line("J, сокращение покупок может восстановить допуск", lambda g: g["primary"]["arms"]["J"]["rescued_by_buy_trim"]),
        "",
        "Сокращение исполненных покупок освобождает кассу, уменьшает позицию и повышает капитал после комиссии. Устойчивость можно восстановить с сохранением продаж ровно в тех исходно недопустимых случаях, где допускается пакет с нулем покупок",
        "",
        "| Основание | План | Выдержали недоисполнение | Доля |",
        "| --- | --- | ---: | ---: |",
        *rate_lines,
        "",
        "PARTIAL означает диагностический пакет с пропущенными покупками. В основной знаменатель входят только общие FULL с продажей",
        "",
        "## Причины отказов и охват",
        "",
        "| Допуск при недоисполнении | Причина у K | Причина у J | Пар |",
        "| --- | --- | --- | ---: |",
        *mechanisms,
        "",
        "Таблица показывает совместные причины по обоим срокам, кассе, лимиту 10% на выпуск и лимиту 80% на акции после комиссии. Для каждого срока и общего лимита проверяется одновременный остаток одной акции во всех продажах. Для лимита отдельного выпуска худший случай допускает остаток одной акции именно в этом выпуске при полных остальных продажах",
        "",
        *header,
        *coverage,
        "",
        "| Причина UNKNOWN у входящего остатка | Состояний | Разных месяцев |",
        "| --- | ---: | ---: |",
        *reasons,
        "",
        "Причины в пределах одного состояния могут пересекаться. Каждая причина учитывается один раз на пару «счет, месяц». IDENTITY означает неоднозначное сопоставление выпуска, CONFLICT - противоречие ключей, NO_PATH - отсутствие пути цены, BASIS - неподтвержденную неизменность единицы. ENTRY и MARK относятся к отсутствию начальной и конечной оценки",
        "",
        "## Что изменяет округление",
        "",
        "Сравнение ниже относится ко всем общим FULL. Объем вложений сопоставлен на одной отметке для пары, показаны только знаки",
        "",
        *header,
        *effect,
        *sign_cases,
        "",
        "Заявка равна разности округленных остатков. На вымышленном счете при цене 10 USD переход от 19 к 21 USD означает покупку одной акции, а округление изменения 2 USD дает ноль. Переход от 18 к 12 USD оставляет одну акцию, тогда как округление изменения вниз дает продажу одной. При общей цене независимое округление остатков сохраняет направление либо устраняет заявку",
        "",
        "В другом вымышленном примере капитал равен 1 000 000 USD, имеются 100 акций по 999,97 USD и две по 20 000 USD. Заявки на продажу одной и двух акций проходят при полном исполнении. Если остается одна акция первого выпуска, а вторая продажа исполняется полностью, лимит первого выпуска равен 99 996 USD при остатке 99 997 USD. Если по одной акции остается в обеих продажах, экономия комиссии повышает лимит до 99 998 USD. Поэтому проверка отдельного выпуска требует собственного худшего сочетания",
        "",
        "Результат относится к отдельным условным срезам разработки и заданной модели продажи. Фактические остатки, доступность котировок, исполнение, годовая доходность и VaR остаются UNKNOWN",
    ]) + "\n"


def output_files(out, summary):
    out.mkdir()
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")
    records = []
    for book, group in summary["books"].items():
        for cohort in ("primary", "all_full", "both_partial"):
            result = group[cohort]
            record = {"book": book, "cohort": cohort, **{k: result[k] for k in ("denominator", "months", "status")}}
            for key in ("sales", "full", "robust"):
                record.update({f"{key}_{cell}": result[key][cell] for cell in CELLS})
            records.append(record)
    with (out / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    feed.require(root.resolve() == HERE.parents[4], "Корень копии")
    output_files(output, summarize([audit(row) for row in feed.walk(data)]))
