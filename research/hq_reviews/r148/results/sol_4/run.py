"""Сводки Sol 4 из потока R148 без поля исхода"""

import csv
import json
from collections import Counter
from fractions import Fraction as Q
from pathlib import Path
import sys


CAUSES = ("CASH", "D1", "D2", "NAME_LIMIT", "STOCK_LIMIT")
MEANS = ("price_delta", "funding_gap")
FLOW_METRICS = ("retained", "buys", "sells", "gross")
SIGNS = ("down", "flat", "up")
SUPPORT_EPS = Q(1, 10**10)
ACTIVE_MONTHS = 205


def _violations(fixed):
    return tuple(
        reason
        for reason, margin in zip(CAUSES, (fixed["free"], *fixed["margins"]), strict=True)
        if margin < 0
    )


def _sign(value):
    if value > SUPPORT_EPS:
        return "up"
    if value < -SUPPORT_EPS:
        return "down"
    return "flat"


def _flows(after, before, counts):
    buy = after["buys"] - before["buys"]
    sale = after["sells"] - before["sells"]
    retained = after["stock"] - before["stock"] - buy
    if retained != -sale:
        raise ValueError("Несовпадение удержаний и продаж на том же состоянии")
    for field, value in zip(FLOW_METRICS, (retained, buy, sale, buy + sale), strict=True):
        counts[f"{field}_{_sign(value)}"] += 1
    counts["retained_up_buys_down"] += _sign(retained) == "up" and _sign(buy) == "down"


def _references(row, moved_pair, rates_delta):
    # Ряды ранее опубликованных сумм и соседних сравнений на том же календаре
    # Коэффициенты отсутствующего плана не входят в опубликованную сумму
    zero = Q(0)

    def stock(plan):
        return zero if plan is None else plan["stock"]

    def cost(plan):
        return zero if plan is None else plan["cost"]

    clip, ray = row["clip"], row["ray"]
    after_clip, after_ray = moved_pair.get("clip"), moved_pair.get("ray")
    du, dv = rates_delta
    fixed_cost_delta = zero if clip is None else du * clip["buys"] + dv * clip["sells"]
    common = [
        sum(row["x"], zero), sum(row["a"], zero), stock(clip), stock(ray),
        cost(clip), cost(ray), stock(after_clip), stock(after_ray),
        cost(after_clip), cost(after_ray), fixed_cost_delta,
    ]
    for pct in (0, 50, 100):
        plans = row["plans"][pct]
        arms = (plans["best"], plans["clip"], plans["ray"]) if plans else (None,) * 3
        common.extend(stock(plan) for plan in arms)
        common.append(stock(plans[plans["winner"]]) if plans else zero)
    return common


def _book(rows, feed, scenario, slip_bp):
    counts = Counter(
        months=len(rows),
        active=sum(row["ready"] for row in rows),
        baseline_stop=0,
        fixed_checked=0,
        fixed_pass=0,
        fixed_above_new_targets=0,
        fixed_pass_including_targets=0,
        fixed_repaired=0,
        repriced_stop=0,
        active_pairs=0,
        active_price_reductions=0,
        active_funding_gaps=0,
        active_ordinary_reductions=0,
    )
    failures = Counter()
    overlaps = Counter()
    flow_keys = [f"{key}_{sign}" for key in FLOW_METRICS for sign in SIGNS]
    price_flow = Counter(dict.fromkeys([*flow_keys, "retained_up_buys_down"], 0))
    funding_flow = price_flow.copy()
    references = []
    means = {metric: [] for metric in MEANS}
    rates_delta = tuple(
        moved - base for moved, base in zip(feed.rates(slip_bp), feed.rates(0), strict=True)
    )

    for row in rows:
        active = row["ready"]
        result = scenario(row)
        moved_pair = {}
        price_delta = funding_gap = None
        if result is None:
            counts["baseline_stop"] += 1
        else:
            signal, moved_pair, fixed, repriced = result
            counts["fixed_checked"] += 1
            reasons = _violations(fixed)
            failures.update(reasons)
            overlaps[reasons] += 1
            above = any(q > a for q, a in zip(fixed["q"], moved_pair["a"], strict=True))
            counts["fixed_above_new_targets"] += above
            counts["fixed_pass"] += not reasons
            counts["fixed_pass_including_targets"] += not reasons and not above

            if repriced is None:
                counts["repriced_stop"] += 1
                feed.require(moved_pair["clip"] is None and (reasons or above), "Отказ")
            else:
                full = feed.solve(signal, moved_pair["a"], 100, slip_bp)
                before = row["plans"][0]["best"]
                y = repriced["stock"]
                feed.require(
                    full is not None
                    and full["stock"] == moved_pair["clip"]["stock"]
                    and y <= min(before["stock"], full["stock"])
                    and (bool(reasons or above) or y == before["stock"]),
                    "Границы вложений",
                )
                counts["fixed_repaired"] += bool(reasons)
                if active:
                    price_delta = y - before["stock"]
                    funding_gap = full["stock"] - y
                    counts["active_pairs"] += 1
                    counts["active_price_reductions"] += price_delta < -SUPPORT_EPS
                    counts["active_funding_gaps"] += funding_gap > SUPPORT_EPS
                    counts["active_ordinary_reductions"] += (
                        sum(row["a"]) - sum(moved_pair["a"]) > SUPPORT_EPS
                    )
                    _flows(repriced, before, price_flow)
                    _flows(repriced, full, funding_flow)

        if active:
            references.append(_references(row, moved_pair, rates_delta))
            means["price_delta"].append(price_delta)
            means["funding_gap"].append(funding_gap)

    feed.require(
        sum(overlaps.values()) == counts["fixed_checked"]
        and counts["fixed_checked"] + counts["baseline_stop"] == counts["months"]
        and counts["fixed_pass"] == overlaps[()]
        and all(
            sum(flow[f"{field}_{key}"] for key in SIGNS) == counts["active_pairs"]
            for flow in (price_flow, funding_flow)
            for field in FLOW_METRICS
        ),
        "Знаменатели",
    )
    return (
        dict(
            counts=dict(counts),
            violations={reason: failures[reason] for reason in CAUSES},
            multiple_causes=sum(count for reasons, count in overlaps.items() if len(reasons) > 1),
            turnover={"repriced_minus_base": dict(price_flow), "unfunded_minus_full": dict(funding_flow)},
        ),
        overlaps,
        references,
        means,
    )


def analyze(rows, feed, scenario, slip_bp, protect):
    expected = tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
    grouped = {book: [] for book in feed.BOOKS}
    for row in rows:
        feed.require("r" not in row, "Поле исхода в потоке сигнала")
        grouped[row["book"]].append(row)

    books = {}
    masks = {}
    references = []
    candidates = {}
    active_days = None
    for book, panel in grouped.items():
        feed.require(tuple((r["day"], r["end"]) for r in panel) == expected, "Календарь")
        active = tuple(r["day"] for r in panel if r["ready"])
        if active_days is None:
            active_days = active
        feed.require(len(active) == ACTIVE_MONTHS and active == active_days, "Активная сетка")
        stats, masks[book], book_references, means = _book(panel, feed, scenario, slip_bp)
        books[book] = stats
        references.extend(zip(*book_references, strict=True))
        candidates.update({(book, name): values for name, values in means.items()})

    approved = protect(references, candidates, ACTIVE_MONTHS)
    for book, result in books.items():
        result["mean_pp"] = {name: approved[book, name] for name in MEANS}

    return dict(
        status="OK",
        scope=feed.scope(rows),
        actual_execution="UNKNOWN",
        annual_risk_new_path="UNKNOWN",
        fees_bp_per_side=10,
        adverse_price_shift_bp_per_side=slip_bp,
        funding_before_proceeds_pct=0,
        funding_full_pct=100,
        denominators=dict(
            transitions_per_book=len(expected),
            active_months_per_book=ACTIVE_MONTHS,
            fixed="fixed_checked",
            changes="active_pairs",
            common_calendar="общие даты H, B и M",
        ),
        books=books,
    ), masks


def _csv(path, fields, records):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def _mean(values):
    if values["status"] == "OK":
        return values["pp"].replace(".", ",").replace("-", "−")
    return "UNKNOWN"


def section(summary):
    books = summary["books"]
    checked = sum(r["counts"]["fixed_checked"] for r in books.values())
    rejected = checked - sum(r["counts"]["fixed_pass"] for r in books.values())
    repaired = sum(r["counts"]["fixed_repaired"] for r in books.values())
    cash = sum(r["violations"]["CASH"] for r in books.values())
    lines = [
        "# Сдвиг цены до зачисления выручки",
        "",
        f"При сдвиге цены на 1% хотя бы одно ограничение нарушено у {rejected} из "
        f"{checked} проверенных планов. Пересчет вернул допустимый план в "
        f"{repaired} из этих случаев. Чаще всего не хватало доступной кассы "
        f"({cash} планов)",
        "",
        "Ухудшение цены на 1% (100 б.п.) применено к покупкам и продажам на сигнале и к "
        "продаже уцелевших акций на следующей оценке. При комиссии 0,1% от цены исполнения "
        "покупка требует 101,101% цены сравнения, чистая продажа приносит 98,901%. "
        "Затраты относительно отметки равны 110,1 б.п. для покупок и 109,9 б.п. для продаж",
        "",
        "Старый совместный план проверен при тех же номиналах. До зачисления выручки "
        "покупки оплачиваются только прежними деньгами. D₁ проверяет капитал до "
        "ликвидации уцелевших позиций, D₂ учитывает расходы этой ликвидации. Лимиты "
        "одной бумаги (10%) и всех акций (80%) сравниваются с капиталом после текущих расходов. "
        "Чистая выручка от текущих продаж поступает к следующей оценке. "
        "Отрицательный запас означает отказ, нулевой допускается",
        "",
        "| Счет | Проверено | Отказы | Касса | D₁ | D₂ | Лимит бумаги | Лимит акций | Несколько причин |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, result in books.items():
        c = result["counts"]
        n = c["fixed_checked"] - c["fixed_pass"]
        counts = " | ".join(str(result["violations"][key]) for key in CAUSES)
        lines.append(f"| {book} | {c['fixed_checked']} | {n} | {counts} | {result['multiple_causes']} |")

    lines += [
        "",
        "У каждого счета 270 переходов с конца декабря 1996 года до конца июня 2019 года, "
        "включая 65 без выбора бумаг. Один план может нарушить несколько ограничений. "
        "Пересечения причин приведены в [limits.csv](limits.csv)",
        "",
        "Дополнительная проверка новых потолков целей по каждой бумаге учтена отдельно "
        "в [summary.json](summary.json)",
        "",
        "| Счет | Сопоставимые активные месяцы | Вложения снизились | Среднее изменение, п.п. | "
        "Вложения ниже полного зачисления | Средний разрыв, п.п. |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, result in books.items():
        c, means = result["counts"], result["mean_pp"]
        lines.append(
            f"| {book} | {c['active_pairs']} из {c['active']} | {c['active_price_reductions']} | "
            f"{_mean(means['price_delta'])} | {c['active_funding_gaps']} | {_mean(means['funding_gap'])} |"
        )

    ordinary = [r["counts"]["active_ordinary_reductions"] for r in books.values()]
    lines += [
        "",
        "После сдвига заново рассчитаны обычные допустимые цели и максимум с двумя сроками "
        f"защиты. Обычная сумма целей снизилась в {ordinary[0]}, {ordinary[1]} и "
        f"{ordinary[2]} активных месяцах H, B и M соответственно. Изменение вложений - "
        "новый максимум до зачисления минус прежний максимум "
        "в том же режиме. Разрыв - максимум при полной выручке минус максимум до "
        "зачисления, оба при сдвиге 1%. Сокращения и разрывы посчитаны при модуле "
        "больше 10⁻¹⁰ входящего капитала. Средние относятся ко всем 205 активным "
        "месяцам данного счета. UNKNOWN сохраняется при неполной паре или недостаточной "
        "опоре раскрытия",
        "",
        "Оставленная часть старых позиций равна вложениям за вычетом покупок. "
        "При том же исходном счете ее увеличение на единицу сокращает продажи "
        "на единицу. Валовой оборот равен покупкам плюс продажам, включая "
        "обязательные выходы. Сравнение ниже показывает переход от полного к "
        "нулевому зачислению при одинаковом смещении цены",
        "",
        "| Счет | Больше удержано и меньше куплено | Меньше продаж | Меньше валовой оборот |",
        "| --- | ---: | ---: | ---: |",
    ]
    for book, result in books.items():
        f = result["turnover"]["unfunded_minus_full"]
        lines.append(f"| {book} | {f['retained_up_buys_down']} | {f['sells_down']} | {f['gross_down']} |")

    stops = ", ".join(
        f"{b} - {r['counts']['baseline_stop']}/{r['counts']['repriced_stop']}"
        for b, r in books.items()
    )
    lines += [
        "",
        "Знаменатель оборота - сопоставимые активные месяцы из предыдущей таблицы. "
        f"Число отказов в исходном и пересчитанном планах по счетам {stops}",
        "",
        "Например, при 4 000 USD свободных денег покупка подорожавших бумаг на прежний "
        "предельный номинал потребует ровно на 40 USD больше. Без зачисления продаж "
        "номинал покупок снижается с 4 000 / 1,001 до 4 000 / 1,01101 USD. "
        "Номинал оставленных бумаг может войти в портфель без этой покупки",
        "",
        "Вывод касается выполнимости разового плана на прежнем состоянии США при "
        "потере одной позиции, снижении стоимости остальных не более чем на 25% и заданных расходах. "
        "Счета H, B и M используют общие даты. Данные о глубине стакана, фактическое "
        "исполнение и годовой VaR на собственной траектории измененного решения "
        "остаются UNKNOWN",
        "",
    ]
    return "\n".join(lines)


def write(out, summary, masks):
    out.mkdir(parents=True, exist_ok=False)
    limit_rows = []
    plan_rows = []
    for book, mask in masks.items():
        result = summary["books"][book]
        for reasons, count in sorted(mask.items()):
            limit_rows.append(dict(book=book, reasons="+".join(reasons) or "NONE", plans=count))
        row = dict(book=book, **result["counts"])
        for name, values in result["mean_pp"].items():
            row.update({f"{name}_{field}": value for field, value in values.items()})
        for name, counts in result["turnover"].items():
            row.update({f"{name}_{field}": value for field, value in counts.items()})
        plan_rows.append(row)

    _csv(out / "limits.csv", ("book", "reasons", "plans"), limit_rows)
    _csv(out / "plans.csv", tuple(plan_rows[0]), plan_rows)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(argv):
    repo, out, data = (Path(arg).resolve() for arg in argv)
    if out.exists() or out.is_relative_to(repo):
        raise ValueError("Нужен новый выход вне репозитория")
    sys.path.insert(0, str(repo / "research" / "hq_reviews"))
    from r148 import feed
    from r148.results.sol_4 import api, publication

    rows = tuple(feed.walk(data))
    summary, masks = analyze(rows, feed, api._scenario, api.SLIP_BP, publication.supported_means)
    write(out, summary, masks)


if __name__ == "__main__":
    main(sys.argv[1:])
