"""Одна сводка кассового допуска без использования последующего закрытия"""

from collections import Counter, defaultdict
import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FEE, FEE_BP, ZERO, funding, funding_for


BOOKS = ("H", "B", "M")
STRESSES = ("guard", "wipe")
CASES = ((0, True), (50, True), (100, True), (50, False), (100, False))
SIGNAL_FIELDS = ("book", "day", "status", "c", "x", "e", "due", "remaining", "guard", "wipe")
BANDS = ("zero", "up_to_half", "over_half", "impossible")
EPS = Q(1, 10**10)
STOP_REASONS = {
    "BALANCE", "COVERAGE", "DUPLICATE_SIGNAL", "FUNDING_INTERSECTION",
    "FUNDING_MAXIMUM", "SCOPE", "WIPE_ORDER", "PROTECTION",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def receipt_band(plan, initial, excluded):
    gap = (1 + FEE) * plan["buys"] - initial
    eligible = (1 - FEE) * (plan["sells"] - excluded)
    if gap <= 0:
        return "zero"
    if gap > eligible:
        return "impossible"
    return "up_to_half" if gap <= eligible / 2 else "over_half"


def settled_margin(plan, excluded, share):
    pending = (1 - FEE) * (plan["sells"] - share * (plan["sells"] - excluded))
    return plan["cash"] - pending


def check_plan(feed, row, plan, answer, model, excluded, share, sale_fee):
    if plan is None:
        require(answer == dict(status="STOP", scale=None, margin=None), "BALANCE")
        return None

    margin = settled_margin(plan, excluded, share)
    require(answer["margin"] == margin, "BALANCE")
    scale = answer["scale"]
    if margin >= 0:
        require(answer["status"] == "SAME" and scale == plan["scale"], "FUNDING_MAXIMUM")
        result = plan
    else:
        require(answer["status"] == "REDUCE" and 0 <= scale < plan["scale"], "FUNDING_MAXIMUM")
        result = feed.point(row, scale, FEE_BP, 0)
        require(settled_margin(result, excluded, share) == 0, "FUNDING_INTERSECTION")
        # На том же линейном участке справа от корня денег уже не хватает
        right = min((plan["scale"], *(c / x for c, x in zip(row["c"], row["x"], strict=True) if x and c > scale * x)))
        above = feed.point(row, (scale + right) / 2, FEE_BP, 0)
        require(settled_margin(above, excluded, share) < 0, "FUNDING_MAXIMUM")

    shock = feed.SHOCK if model == "guard" else feed.ONE
    require(min(feed.slacks(row, result, 1, shock, sale_fee)) >= 0, "PROTECTION")
    return result


def funding_counts(counter, prior, point, had_stock, cut):
    if point is None:
        counter["stop"] += 1
        return
    counter["admitted"] += 1
    if cut:
        counter["reduce_keep" if point["stock"] else "reduce_to_cash"] += 1
    else:
        counter["same"] += 1

    if point["buys"]:
        counter["buy"] += 1
    elif point["stock"]:
        counter["hold_no_buy"] += 1
    else:
        counter["full_exit" if had_stock else "cash_idle"] += 1
    counter["purchase_removed"] += prior["buys"] > 0 and point["buys"] == 0


def paired_counts(counter, guarded, wiped):
    if guarded is None or wiped is None:
        counter["outside_common"] += 1
        return ZERO
    require(guarded["scale"] >= wiped["scale"] and guarded["buys"] >= wiped["buys"], "WIPE_ORDER")
    counter["common"] += 1
    counter["buy_both"] += wiped["buys"] > 0
    counter["buy_only_guard"] += guarded["buys"] > 0 and wiped["buys"] == 0
    counter["buy_neither"] += guarded["buys"] == 0
    extra_buy = guarded["buys"] - wiped["buys"]
    counter["purchase_larger"] += extra_buy > 0
    counter["stock_larger_without_more_buy"] += guarded["stock"] > wiped["stock"] and extra_buy == 0
    return extra_buy


def publish_metric(contributions, common):
    if not common:
        return dict(value=None, status="UNKNOWN", denominator=common)
    if not any(contributions.values()):
        return dict(value=0.0, status="STRUCTURAL_ZERO", denominator=common)
    if sum(abs(v) > EPS for v in contributions.values()) < 5:
        return dict(value=None, status="SUPPRESSED", denominator=common)
    value = sum(contributions.values(), ZERO) / common
    return dict(value=round(float(100 * value), 6), status="OK", denominator=common)


def purchase_metrics(premium, common):
    zero = publish_metric(premium[0], common)
    full = publish_metric(premium[100], common)
    if zero["status"] == full["status"] == "OK":
        contrast = {d: premium[100].get(d, ZERO) - premium[0].get(d, ZERO)
                    for d in premium[0].keys() | premium[100].keys()}
        if publish_metric(contrast, common)["status"] == "SUPPRESSED":
            full.update(value=None, status="SUPPRESSED")
    return dict(zero_proceeds_extra_purchases_pp=zero, full_proceeds_extra_purchases_pp=full)


def summarize(rows, feed, expected_days):
    signals = [{key: row[key] for key in SIGNAL_FIELDS} for row in rows]
    scope = feed.scope(signals)
    days = defaultdict(set)
    counts, matched, need = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    premium = {0: defaultdict(Q), 100: defaultdict(Q)}
    sale_fee = feed.sale_cost(FEE_BP, 0)

    for row in signals:
        book, day = row["book"], row["day"]
        require(book in BOOKS and book not in days[day], "DUPLICATE_SIGNAL")
        days[day].add(book)
        opening = 1 - sum(row["c"], ZERO) - row["e"]
        require((row["status"] == "STOP") == (row["guard"] is None), "SCOPE")
        for model in STRESSES:
            plan = row[model]
            if plan is not None:
                for allow in (True, False):
                    excluded = ZERO if allow else row["e"]
                    need[book, model, allow][receipt_band(plan, opening, excluded)] += 1

        for pct, allow in CASES:
            excluded = ZERO if allow else row["e"]
            share = Q(pct, 100)
            answers = {
                "guard": funding(row, pct, allow),
                "wipe": funding_for(row, row["wipe"], pct, allow),
            }
            plans = {
                model: check_plan(feed, row, row[model], answers[model], model, excluded, share, sale_fee)
                for model in STRESSES
            }
            for model, point in plans.items():
                slot = counts[book, model, pct, allow]
                funding_counts(slot, row[model], point, opening < 1, answers[model]["status"] == "REDUCE")
            delta = paired_counts(matched[book, pct, allow], plans["guard"], plans["wipe"])
            if allow and pct in premium:
                premium[pct][day] += delta

    require(set(days) == set(expected_days) and all(books == set(BOOKS) for books in days.values()), "COVERAGE")
    funding_table, comparison, thresholds = [], [], []
    counts_fields = ("admitted", "stop", "same", "reduce_keep", "reduce_to_cash",
                     "buy", "hold_no_buy", "full_exit", "cash_idle", "purchase_removed")
    pair_fields = ("common", "outside_common", "buy_both", "buy_only_guard", "buy_neither",
                   "purchase_larger", "stock_larger_without_more_buy")
    for book in BOOKS:
        for model in STRESSES:
            for pct, allow in CASES:
                k = counts[book, model, pct, allow]
                require(k["admitted"] + k["stop"] == len(days), "SCOPE")
                require(sum(k[v] for v in ("buy", "hold_no_buy", "full_exit", "cash_idle")) == k["admitted"], "SCOPE")
                require(k["same"] + k["reduce_keep"] + k["reduce_to_cash"] == k["admitted"], "SCOPE")
                funding_table.append(dict(book=book, model=model, available_pct=pct, allow_exit=allow,
                                          **{key: k[key] for key in counts_fields}))
            for allow in (True, False):
                k = need[book, model, allow]
                n = counts[book, model, 100, allow]["admitted"]
                require(sum(k.values()) == n, "SCOPE")
                thresholds.append(dict(book=book, model=model, allow_exit=allow, admitted=n,
                                       **{label: k[label] for label in BANDS}))
        for pct, allow in CASES:
            k = matched[book, pct, allow]
            require(k["common"] + k["outside_common"] == len(days), "SCOPE")
            require(sum(k[v] for v in ("buy_both", "buy_only_guard", "buy_neither")) == k["common"], "SCOPE")
            comparison.append(dict(book=book, available_pct=pct, allow_exit=allow,
                                   **{key: k[key] for key in pair_fields}))

    common = sum(matched[book, 0, True]["common"] for book in BOOKS)
    metrics = purchase_metrics(premium, common)
    return dict(status="OK", settlement="UNKNOWN", annual_var="UNKNOWN", scope=scope,
                dates=len(days), funding=funding_table, comparison=comparison,
                receipt_thresholds=thresholds, metrics=metrics)


def show(metric, label):
    if metric["value"] is None:
        status = "скрыто по порогу публикации" if metric["status"] == "SUPPRESSED" else "UNKNOWN"
        return f"{label} - {status}"
    return label + " - " + f"{metric['value']:.4f}".replace(".", ",") + " процентного пункта"


def section(result):
    matched = result["comparison"]
    funding_rows = result["funding"]
    lines = [
        "# Сколько можно купить при защите на двух сроках",
        "",
        f"На {result['dates']} датах США с декабря 1996 по июнь 2019 сравнили защиту от потери одной "
        "позиции и падения остальных на 25% с защитой от полного обнуления. Для обоих планов "
        "применили комиссию 10 б.п. на сторону и прежнее состояние каждого счета H, B и M",
        "",
        "| Доступность чистых продаж | Общая база | Обе защиты разрешают покупку | "
        "Покупку разрешает только сценарий одной потери | Ни одна | "
        "Сценарий одной потери дает больший объем покупок |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for pct, allow in CASES:
        rows = [r for r in matched if (r["available_pct"], r["allow_exit"]) == (pct, allow)]
        label = f"{pct}%" if allow else f"{pct}% прочих продаж, обязательный выход ожидает расчета"
        values = [sum(r[key] for r in rows) for key in
                  ("common", "buy_both", "buy_only_guard", "buy_neither", "purchase_larger")]
        lines.append("| " + " | ".join(map(str, (label, *values))) + " |")

    zero = result["metrics"]["zero_proceeds_extra_purchases_pp"]
    full = result["metrics"]["full_proceeds_extra_purchases_pp"]
    guards = [r for r in funding_rows if r["model"] == "guard"]
    no_receipts = [r for r in guards if r["available_pct"] == 0]
    no_exit = [r for r in guards if r["available_pct"] == 100 and not r["allow_exit"]]
    all_paid = [r for r in guards if r["available_pct"] == 100 and r["allow_exit"]]
    cut = sum(r["reduce_keep"] + r["reduce_to_cash"] for r in no_receipts)
    keep = sum(r["reduce_keep"] for r in no_receipts)
    exit_ = sum(r["reduce_to_cash"] for r in no_receipts)
    stop = sum(r["stop"] for r in no_receipts)
    delayed = sum(r["same"] for r in all_paid) - sum(r["same"] for r in no_exit)
    half_cut = sum(r["reduce_keep"] + r["reduce_to_cash"] for r in guards
                   if r["available_pct"] == 50 and r["allow_exit"])
    removed = sum(r["purchase_removed"] for r in no_receipts)
    lines += [
        "",
        f"Средний прирост номинала покупок измерен в процентных пунктах входящего капитала "
        f"на общей базе из {zero['denominator']} пар «счет, дата», включая пары без покупок. "
        f"{show(zero, 'Без выручки')}, {show(full, 'при полной доступности выручки')}. "
        "Таблица порогов показывает, какая доля выручки нужна для сохранения исходного "
        "защищенного масштаба при доступности обязательных выходов и при их задержке",
        "",
        f"Без выручки объем потребовалось снизить в {cut} планах основного сценария. "
        f"При доступности половины выручки сокращение требовалось в {half_cut} планах. "
        f"Только задержка обязательного выхода, при доступности всех прочих продаж, "
        f"вызвала {delayed} дополнительных сокращений. Без выручки число сокращений с сохранением акций "
        f"равно {keep}, число устраненных покупок равно {removed}, число дополнительных полных выходов "
        f"равно {exit_}, число STOP по защите равно {stop}",
        "",
        "На текущем сигнале пусть C = 1 − Σc − e, U - покупки, W - продажи, f = 0,001. "
        "Оплата равна (1 + f)U. Доступная чистая выручка равна α(1 − f)W с разрешенным выходом "
        "и α(1 − f)(W − e) при его задержке. При увеличении масштаба λ покупки могут расти, "
        "а поступления могут сокращаться. Поэтому точный денежный предел находится на первом "
        "линейном участке со сменой знака запаса при росте λ. При нулевом запасе на интервале "
        "выбираем его правый край, пока условие выполняется",
        "",
        "При погашении к следующей оценке свободные деньги после покупки и гарантированное чистое "
        "требование вместе дают b. Нижняя оценка стоимости выживших акций R равна 75% их номинала "
        "после исключения крупнейшей позиции. "
        "К ближайшему сроку проверяется b + R ≥ D₁ до расходов следующей продажи. "
        "Для остальных сроков проверяется b + (1 − z)R ≥ D₂ после возможного выхода. "
        "Текущая комиссия уже учтена в покупках и чистой выручке. Затраты выпуклы по масштабу "
        "из-за модулей изменения позиций, а R зависит от масштаба линейно. Поэтому оба запаса "
        "защиты и запасы до обоих лимитов вогнуты. Все четыре условия выполняются на всем отрезке "
        "от полной продажи до защищенного плана. "
        "Касса может только укоротить этот отрезок",
        "",
        "Вымышленный пример. Касса нулевая, в текущем составе остаются позиции на 4% и 76%, "
        "обязательный выход составляет 20%. Цели составляют по 8% на две бумаги. "
        "Без выручки денежный предел равен λ = 0,5. На нем покупки равны нулю, в двух бумагах "
        "остается 8% капитала, а денежный остаток после погашения продаж составляет 91,908%. "
        "При D₁ = 94% и D₂ = 94,5% выжившая в стрессовом месяце позиция добавляет 3% до расходов "
        "и 2,997% после них. Обе границы выполняются. При полном обнулении понадобился бы "
        "масштаб около 0,338 с тем же тарифом",
        "",
        "Если поступление может сорваться, негарантированная часть требования выпадает из b. "
        "Тогда под угрозой оказываются и ближайшая оценка, и защита после следующего выхода. "
        "Вывод относится к разовым пакетам с гарантированным погашением до оценки. "
        "Фактическое зачисление и годовой VaR остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    for key in ("funding", "comparison", "receipt_thresholds"):
        rows = result[key]
        with (out / f"{key}.csv").open("w", newline="", encoding="utf-8") as file:
            table = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            table.writeheader()
            table.writerows(rows)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r146 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            days = feed.DAYS[:-1]
            require(len(days) == 270 and feed.BOOKS == BOOKS, "COVERAGE")
            result = summarize(feed.walk(data), feed, days)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in STOP_REASONS else type(error).__name__
            stop = dict(status="STOP", reason=reason, scope=None, settlement="UNKNOWN", annual_var="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(f"# STOP\n\nПричина остановки {reason}. Результат UNKNOWN\n", encoding="utf-8")
            raise SystemExit(1) from None
    write(out, result)


if __name__ == "__main__":
    main()
