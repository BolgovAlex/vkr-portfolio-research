"""Сводка попарных расчетов на прежних состояниях H, B и M"""

from collections import Counter, defaultdict
import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FEE, ZERO, funding, funding_margin


BOOKS = ("H", "B", "M")
CASES = ((0, True), (50, True), (100, True), (50, False), (100, False))
BANDS = ("zero", "up_to_half", "over_half", "impossible")
SIGNAL_FIELDS = ("book", "day", "ready", "c", "x", "e", "D", "raw", "guard")
EPS = Q(1, 10**10)
STOP_REASONS = {
    "BALANCE", "COVERAGE", "DUPLICATE_SIGNAL", "FUNDING_INTERSECTION", "FUNDING_STATUS",
    "FUNDING_MAXIMUM", "SCOPE", "UNEXPECTED_FULL_SHORTAGE",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def receipt_fraction(point, initial, excluded):
    gap = (1 + FEE) * point["buys"] - initial
    eligible = (1 - FEE) * (point["sells"] - excluded)
    if gap <= 0:
        return ZERO
    if gap > eligible:
        return None
    return gap / eligible


def band(needed):
    if needed is None:
        return "impossible"
    if needed == 0:
        return "zero"
    if needed <= Q(1, 2):
        return "up_to_half"
    return "over_half"


def settled_margin(plan, excluded, share):
    """Независимая сверка через остаток после полного расчета и еще не доступные деньги"""
    pending = (1 - FEE) * (plan["sells"] - share * (plan["sells"] - excluded))
    return plan["cash"] - pending


def check_reduced(feed, row, scale, cap, initial, excluded, share):
    plan = feed.point(row, scale)
    require(0 <= scale < cap, "FUNDING_MAXIMUM")
    require(min(plan["cash"] - row["D"], plan["name_slack"], plan["stock_slack"]) >= 0,
            "FUNDING_INTERSECTION")
    require(funding_margin(plan, initial, excluded, share) == 0, "FUNDING_INTERSECTION")
    # Любая точка правее корня на ближайшем участке должна быть недоступна
    right = min((cap, *(c / x for c, x in zip(row["c"], row["x"], strict=True) if x and c > scale * x)))
    probe = feed.point(row, (scale + right) / 2)
    require(settled_margin(probe, excluded, share) < 0, "FUNDING_MAXIMUM")
    return plan["stock"]


def public_average(values, admitted):
    """Один агрегат на показатель, опору считать по датам, общим для книг"""
    if not admitted:
        return dict(value=None, status="UNKNOWN", denominator=admitted)
    if not any(values.values()):
        return dict(value=0.0, status="STRUCTURAL_ZERO", denominator=admitted)
    if sum(abs(v) > EPS for v in values.values()) < 5:
        return dict(value=None, status="SUPPRESSED", denominator=admitted)
    value = sum(values.values(), ZERO) / admitted
    return dict(value=round(float(100 * value), 6), status="OK", denominator=admitted)


def summarize(rows, feed, expected_days):
    counts = defaultdict(Counter)
    tiers = defaultdict(Counter)
    ledger = defaultdict(set)
    guard_counts = Counter()
    zero_stock_cut = defaultdict(Q)
    needed_after_guard = defaultdict(Q)
    admitted = 0

    signal_rows = [{key: row[key] for key in SIGNAL_FIELDS} for row in rows]
    scope = feed.scope(signal_rows)
    for row in signal_rows:
        book, day = row["book"], row["day"]
        require(book in BOOKS and book not in ledger[day], "DUPLICATE_SIGNAL")
        ledger[day].add(book)
        guard = row["guard"]
        guard_counts[book, guard["status"]] += 1
        raw = row["raw"]
        initial = 1 - sum(row["c"], ZERO) - row["e"]
        allowed = guard["status"] != "STOP"
        admitted += allowed
        if allowed:
            guarded = guard["plan"]
            for allow_exit in (True, False):
                excluded = ZERO if allow_exit else row["e"]
                raw_need = receipt_fraction(raw, initial, excluded)
                guard_need = receipt_fraction(guarded, initial, excluded)
                tiers[book, "raw", allow_exit][band(raw_need)] += 1
                tiers[book, "guard", allow_exit][band(guard_need)] += 1
                if allow_exit:
                    require(guard_need is not None, "UNEXPECTED_FULL_SHORTAGE")
                    needed_after_guard[day] += guard_need

        for pct, allow_exit in CASES:
            slot = counts[book, pct, allow_exit]
            excluded = ZERO if allow_exit else row["e"]
            share = Q(pct, 100)
            raw_fail = settled_margin(raw, excluded, share) < 0
            result = funding(row, pct, allow_exit)
            if not allowed:
                require(result == dict(status="STOP", scale=None, margin=None), "FUNDING_STATUS")
                slot["stop"] += 1
                slot["raw_fail_on_stop"] += raw_fail
                continue

            slot["admitted"] += 1
            slot["raw_fail_admitted"] += raw_fail
            direct = settled_margin(guarded, excluded, share)
            require(result["margin"] == direct, "BALANCE")
            fail = direct < 0
            require(not fail or raw_fail, "FUNDING_MAXIMUM")
            slot["guard_fail"] += fail
            slot["cured_by_guard"] += raw_fail and not fail
            if fail:
                require(result["status"] == "REDUCE", "FUNDING_STATUS")
                remaining = check_reduced(feed, row, result["scale"], guarded["scale"], initial, excluded, share)
                slot["reduce_positive" if result["scale"] else "reduce_zero"] += 1
                if pct == 0:
                    zero_stock_cut[day] += guarded["stock"] - remaining
            else:
                require(result["status"] == "SAME" and result["scale"] == guarded["scale"], "FUNDING_STATUS")
                slot["same"] += 1
                slot["same_zero"] += result["scale"] == 0

    require(set(ledger) == set(expected_days) and all(books == set(BOOKS) for books in ledger.values()), "COVERAGE")
    require(scope == {b: {k: guard_counts[b, k] for k in ("FULL", "CUT", "STOP")} for b in BOOKS}, "SCOPE")

    table = []
    fields = ("admitted", "stop", "same", "same_zero", "reduce_positive", "reduce_zero",
              "raw_fail_admitted", "raw_fail_on_stop", "guard_fail", "cured_by_guard")
    for book in BOOKS:
        for pct, allow_exit in CASES:
            k = counts[book, pct, allow_exit]
            n = k["admitted"]
            require(n + k["stop"] == len(ledger) and n == k["same"] + k["guard_fail"], "SCOPE")
            require(k["guard_fail"] == k["reduce_positive"] + k["reduce_zero"], "SCOPE")
            require(k["raw_fail_admitted"] == k["cured_by_guard"] + k["guard_fail"], "SCOPE")
            table.append(dict(book=book, available_pct=pct, allow_exit=allow_exit, **{k0: k[k0] for k0 in fields}))

    fractions = []
    for book in BOOKS:
        n = scope[book]["FULL"] + scope[book]["CUT"]
        for stage in ("raw", "guard"):
            for allow_exit in (True, False):
                k = tiers[book, stage, allow_exit]
                require(sum(k.values()) == n, "SCOPE")
                fractions.append(dict(book=book, stage=stage, allow_exit=allow_exit, admitted=n,
                                      **{label: k[label] for label in BANDS}))

    # Публикуем по одному общему агрегату разных величин, без сумм и остатков по книгам или режимам
    min_share = public_average(needed_after_guard, admitted)
    extra_cut = public_average(zero_stock_cut, admitted)
    if min_share["status"] == extra_cut["status"] == "OK":
        contrast = {d: needed_after_guard[d] - zero_stock_cut[d] for d in ledger}
        if public_average(contrast, admitted)["status"] == "SUPPRESSED":
            extra_cut.update(value=None, status="SUPPRESSED")
    metrics = dict(zero_proceeds_extra_stock_cut_pp=extra_cut, guard_min_proceeds_pct=min_share)
    return dict(status="OK", actual_settlement="UNKNOWN", annual_var="UNKNOWN", scope=scope,
                dates=len(ledger), funding=table, receipt_thresholds=fractions, metrics=metrics)


def format_metric(row, label, suffix):
    if row["value"] is None:
        status = "скрыто по порогу публикации" if row["status"] == "SUPPRESSED" else "UNKNOWN"
        return f"{label} - {status}"
    return f"{label} - " + f"{row['value']:.4f}".replace(".", ",") + suffix


def section(result):
    by_case = {(r["book"], r["available_pct"], r["allow_exit"]): r for r in result["funding"]}
    lines = [
        "# Защита капитала при задержке выручки",
        "",
        f"На {result['dates']} датах США с декабря 1996 по июнь 2019 сравнили исходный план "
        "и защиту всех незавершенных годовых окон. "
        "Каждый счет H, B и M начинает разовую проверку со своего прежнего состояния",
        "",
        "| Счет | Доступность чистых продаж | Исходный отказ на допущенной базе | "
        "Снят защитой | Доля сохранена | Сокращение с остатком | Только полный выход из-за кассы | STOP защиты |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book in BOOKS:
        for pct, allow in CASES:
            r = by_case[book, pct, allow]
            label = f"{pct}%" if allow else f"{pct}% прочих продаж, обязательный выход ожидает расчета"
            lines.append(f"| {book} | {label} | {r['raw_fail_admitted']} | {r['cured_by_guard']} | {r['same']} | "
                         f"{r['reduce_positive']} | {r['reduce_zero']} | {r['stop']} |")

    total = max(value["denominator"] for value in result["metrics"].values())
    m0 = format_metric(result["metrics"]["zero_proceeds_extra_stock_cut_pp"],
                       "Среднее дополнительное сокращение доли акций без выручки", " процентного пункта")
    m1 = format_metric(result["metrics"]["guard_min_proceeds_pct"],
                       "Средняя минимальная доля чистой выручки для защищенного плана", "%")
    key = [by_case[b, 0, True] for b in BOOKS]
    half_same = sum(by_case[b, 50, True]["same"] for b in BOOKS)
    no_exit = [by_case[b, 100, False] for b in BOOKS]
    full = [by_case[b, 100, True] for b in BOOKS]
    raw_fails = sum(row["raw_fail_admitted"] for row in key)
    cured = sum(row["cured_by_guard"] for row in key)
    still_fail = sum(row["guard_fail"] for row in key)
    lost = sum(held["guard_fail"] - all_paid["guard_fail"] for held, all_paid in zip(no_exit, full, strict=True))
    lines += [
        "",
        f"Среди {total} допущенных пар «счет, дата» без выручки исходный план не проходил "
        f"в {raw_fails} случаях. Число снятых защитой кассовых отказов равно {cured}. "
        f"Дополнительное кассовое ограничение осталось в {still_fail} случаях. "
        f"При доступности половины всех чистых продаж защищенный масштаб сохранился в {half_same} случаях. "
        "При задержке обязательного выхода и полной доступности прочих продаж "
        f"число дополнительных сокращений равно {lost}",
        "",
        f"{m0}. {m1}. Знаменатель обеих средних равен {total} допущенным парам счет и дата, "
        "включая нулевое сокращение и нулевую потребность в выручке. "
        "Границы 0%, 50% и 100% и число невозможных пакетов приведены в таблице порогов",
        "",
        "При кассе C = 1 − Σc − e покупка на U требует (1 + f)U. "
        "Из чистой суммы продаж (1 − f)W доступна доля α от разрешенных продаж. "
        "Запас перед покупкой равен C плюс доступная сумма минус стоимость покупки. "
        "Из W исключают e только при расчете доступных сегодня денег. Комиссии входят в суммы покупок "
        "и чистых продаж один раз",
        "",
        "При увеличении масштаба λ покупки не уменьшаются, а чистые продажи не растут. Запас убывает или остается "
        "неизменным и меняет наклон только в точках cᵢ/xᵢ. Граница находится из линейного уравнения на "
        "первом участке, где правый конец дает дефицит. Это дает наибольший допустимый λ даже при "
        "нулевом запасе на нескольких соседних участках. Денежный остаток после полного расчета вогнут "
        "по λ, как и запасы до обоих потолков. Все три условия выполнены при полной продаже и на "
        "прежней защищенной границе, поэтому выполнены и между этими точками",
        "",
        "После оплаты покупок свободные деньги плюс оставшееся чистое требование равны денежному остатку "
        "после полного расчета. Если требование гарантированно погашается к следующему сигналу, "
        "даже при обнулении акций этот остаток покрывает D. Если погашение неизвестно, для гарантии "
        "учитываются только деньги и гарантированная часть требований. При полностью неизвестной "
        "выручке прежний защищенный план требует новой проверки по доступной кассе",
        "",
        "Вымышленный пример. Касса равна нулю, старые акции текущего состава составляют 80% капитала, "
        "обязательный выход составляет 20%. Покупаем пять новых бумаг по 4% капитала и продаем старые. "
        "Полный план сохраняет 79,964% капитала в деньгах после расчетов при комиссии 3 б.п. "
        "Для покупки нужно не меньше 20,012% чистой выручки, половины достаточно. "
        "Если выручка сейчас недоступна, "
        "покупка любой ненулевой доли требует денег, поэтому допустим только полный выход",
        "",
        "Проверка условная и разовая. Фактическое поступление и годовой VaR остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    for key in ("funding", "receipt_thresholds"):
        rows = result[key]
        with (out / f"{key}.csv").open("w", newline="", encoding="utf-8") as file:
            table = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            table.writeheader()
            table.writerows(rows)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r145 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            days = feed.DAYS[:-1]
            require(len(days) == 270 and feed.BOOKS == BOOKS, "COVERAGE")
            result = summarize(feed.walk(data), feed, days)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in STOP_REASONS else type(error).__name__
            stop = dict(status="STOP", reason=reason, scope=None, actual_settlement="UNKNOWN", annual_var="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(
                f"# STOP\n\nРасчет остановлен при проверке {reason}. Результат UNKNOWN\n", encoding="utf-8"
            )
            raise SystemExit(1) from None
    write(out, result)


if __name__ == "__main__":
    main()
