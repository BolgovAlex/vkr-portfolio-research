"""Денежные проверки исходных пакетов до любых новых решений"""

from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FEE, ZERO, cash


BOOKS = ("H", "B", "M")
ARMS = ("K", "J")
STATUSES = ("FULL", "PARTIAL", "UNKNOWN", "INACTIVE", "STOP")
GROUPS = ("FULL_SALE_PAIR", "FULL_ALL", "PARTIAL")
COUNT_FIELDS = (
    "cases", "sales", "has_residue", "reserve_smaller", "reserve_equal", "reserve_larger",
    "rounding_improves_free", "rounding_same_free", "rounding_worsens_free",
    "full_pass", "robust_pass", "cash_short", "locked_cash_loss", "locked_robust_loss",
    "exit_required", "exit_required_robust_pass", "exit_credit_masks_shortage",
    "full_credit_masks_shortage", "short_credit_masks_shortage", "full_credit_false_allow",
    "short_credit_false_allow", "short_lowers_settlement",
)
STOP_REASONS = {
    "BALANCE", "COVERAGE", "DUPLICATE_SIGNAL", "MISSING_MARK", "PLAN_STATUS",
    "RESIDUE", "SCOPE", "SHARE_COUNT",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def indicators(feed, row, arm):
    """Независимая сверка через капитал после расходов и стоимость акций"""
    plan = row["plans"][arm]
    n = plan["n"]
    result = cash(row, arm)
    held = feed.mark(row, row["m"])
    target = feed.mark(row, n)
    buys = sum((max(ZERO, q - c) for c, q in zip(held, target, strict=True)), ZERO)
    sales = sum((max(ZERO, c - q) for c, q in zip(held, target, strict=True)), ZERO)
    missed = sum((z for z, m, q in zip(row["z"], row["m"], n, strict=True) if m > q), ZERO)
    stock = sum(target, ZERO)
    exit_value = row["e"]
    fees = FEE * (exit_value + buys + sales)
    after_fees = 1 - fees
    exit_net = (1 - FEE) * exit_value

    full = feed.scores(row, n, short=False)
    short = feed.scores(row, n, short=True)
    require(result["free"] == full["free"] == short["free"], "BALANCE")
    require(result["settled"] == after_fees - stock, "BALANCE")
    require(result["short_settled"] == after_fees + FEE * missed - stock - missed, "BALANCE")
    require(result["settled"] - result["short_settled"] == (1 - FEE) * missed, "BALANCE")

    # Для PARTIAL вход с той же областью цен, что у исполненного пакета
    old = row["c"]
    covered = tuple(q if z is not None else ZERO for q, z in zip(plan["q"], row["z"], strict=True))
    require(all(z is not None or c == 0 for c, z in zip(old, row["z"], strict=True)), "RESIDUE")
    residue = sum(old, ZERO) - sum(held, ZERO)
    require(residue == row["residue"] and residue >= 0, "RESIDUE")
    prior_buy = sum((max(ZERO, q - c) for c, q in zip(old, covered, strict=True)), ZERO)
    prior_free = 1 - exit_value - sum(old, ZERO) - (1 + FEE) * prior_buy
    require(result["locked"] == prior_free + (1 + FEE) * (prior_buy - buys), "BALANCE")
    require(result["free"] - prior_free == residue + (1 + FEE) * (prior_buy - buys), "BALANCE")

    current_short = result["free"] < 0
    other_limits = all(v >= 0 for k, v in short.items() if k != "free")
    robust = not current_short and other_limits
    locked_cash_loss = not current_short and result["locked"] < 0
    early_full = current_short and result["settled"] >= 0
    early_short = current_short and result["short_settled"] >= 0
    flags = dict(
        cases=1, sales=sales > 0, has_residue=residue > 0, reserve_smaller=buys < prior_buy,
        reserve_equal=buys == prior_buy, reserve_larger=buys > prior_buy,
        rounding_improves_free=result["free"] > prior_free, rounding_same_free=result["free"] == prior_free,
        rounding_worsens_free=result["free"] < prior_free,
        full_pass=min(full.values()) >= 0, robust_pass=robust, cash_short=current_short,
        locked_cash_loss=locked_cash_loss, locked_robust_loss=locked_cash_loss and robust,
        exit_required=result["exit_required"], exit_required_robust_pass=result["exit_required"] and robust,
        exit_credit_masks_shortage=current_short and result["free"] + exit_net >= 0,
        full_credit_masks_shortage=early_full, short_credit_masks_shortage=early_short,
        full_credit_false_allow=early_full and other_limits, short_credit_false_allow=early_short and other_limits,
        short_lowers_settlement=missed > 0,
    )
    return {key: int(value) for key, value in flags.items()}


def summarize(rows, feed, expected_days):
    seen = defaultdict(set)
    coverage, pair_coverage, counters = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    for row in rows:
        day, book = row["day"], row["book"]
        require(book in BOOKS and book not in seen[day], "DUPLICATE_SIGNAL")
        seen[day].add(book)
        statuses = {}
        values = {}
        for arm in ARMS:
            status = row["plans"][arm]["status"]
            require(status in STATUSES, "PLAN_STATUS")
            statuses[arm] = status
            coverage[book, arm][status] += 1
            if status in ("FULL", "PARTIAL"):
                values[arm] = indicators(feed, row, arm)
                group = "FULL_ALL" if status == "FULL" else status
                counters[book, arm, group].update(values[arm])
            else:
                require(cash(row, arm) is None, "SCOPE")

        pair_coverage[book]["cases"] += 1
        if all(status == "FULL" for status in statuses.values()):
            require(bool(row["ready"]), "SCOPE")
            pair_coverage[book]["full_pairs"] += 1
            if any(v["sales"] for v in values.values()):
                pair_coverage[book]["sale_pairs"] += 1
                for arm, v in values.items():
                    counters[book, arm, "FULL_SALE_PAIR"].update(v)

    require(set(seen) == set(expected_days) and all(books == set(BOOKS) for books in seen.values()), "COVERAGE")
    scopes, pairs, table = [], [], []
    for book in BOOKS:
        item = pair_coverage[book]
        pairs.append(dict(book=book, **{k: item[k] for k in ("cases", "full_pairs", "sale_pairs")}))
        for arm in ARMS:
            scope = coverage[book, arm]
            require(sum(scope.values()) == len(seen), "SCOPE")
            scopes.append(dict(book=book, arm=arm, **{k: scope[k] for k in STATUSES}))
            for group in GROUPS:
                v = counters[book, arm, group]
                denominator = scope["FULL"] if group == "FULL_ALL" else (
                    scope["PARTIAL"] if group == "PARTIAL" else item["sale_pairs"]
                )
                require(v["cases"] == denominator, "SCOPE")
                require(sum(v[k] for k in ("reserve_smaller", "reserve_equal", "reserve_larger"))
                        == denominator, "SCOPE")
                require(sum(v[k] for k in ("rounding_improves_free", "rounding_same_free", "rounding_worsens_free"))
                        == denominator, "SCOPE")
                require(v["sales"] == v["short_lowers_settlement"], "BALANCE")
                table.append(dict(book=book, arm=arm, scope=group, **{k: v[k] for k in COUNT_FIELDS}))

    return dict(status="OK", actual_settlement="UNKNOWN", actual_execution="UNKNOWN", annual_var="UNKNOWN",
                publication="COUNTS_ONLY", dates=len(seen), scope=scopes, pairs=pairs, cash_checks=table,
                checks=dict(full_settlement="OK", short_settlement="OK", reserve="OK", rounding="OK"))


def section(result):
    pairs = sum(r["sale_pairs"] for r in result["pairs"])
    common_full = sum(r["full_pairs"] for r in result["pairs"])
    both = result["cash_checks"]
    scopes = [r for r in result["scope"] if r["arm"] == "K"]
    partial = sum(r["PARTIAL"] for r in scopes)
    unknown = sum(r["UNKNOWN"] for r in scopes)
    primary = {arm: [r for r in both if r["scope"] == "FULL_SALE_PAIR" and r["arm"] == arm] for arm in ARMS}
    lost = {arm: sum(r["exit_required_robust_pass"] for r in rows) for arm, rows in primary.items()}
    checked = [r for r in both if r["scope"] in ("FULL_ALL", "PARTIAL")]
    checked_n = sum(r["cases"] for r in checked)
    rounded_reserve = sum(r["reserve_smaller"] for r in checked)
    lines = [
        "# Резерв покупок и деньги в расчетах по целым заявкам",
        "",
        f"На {result['dates']} датах США сверены условные целые планы K и J трех прежних счетов. "
        f"Из {common_full} общих полных пар в {pairs} хотя бы один план содержит продажу текущего "
        f"состава. Это база сравнения. На каждый способ приходятся еще {partial} частичных пакета "
        f"и {unknown} состояний UNKNOWN из-за неизвестной цены прежней позиции",
        "",
        "| База | План | Пакетов | Нехватка кассы | Задержка округления снимает допуск | "
        "Нужен подтвержденный выход | Проверка пройдена, выход требует подтверждения |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    labels = {"FULL_SALE_PAIR": "Полные пары с продажей", "PARTIAL": "Частичные"}
    fields = ("cases", "cash_short", "locked_robust_loss", "exit_required", "exit_required_robust_pass")
    for group in labels:
        for arm in ARMS:
            rows = [r for r in both if r["scope"] == group and r["arm"] == arm]
            values = [sum(r[key] for r in rows) for key in fields]
            lines.append("| " + " | ".join(map(str, (labels[group], arm, *values))) + " |")
    lines += [
        "",
        f"Без подтверждения обязательного выхода допуск при независимом недоисполнении "
        f"перешел бы в UNKNOWN у {lost['K']} полных пакетов K и {lost['J']} полных пакетов J. "
        f"Среди {checked_n} полных и частичных вариантов округление уменьшило резерв покупок "
        f"на {rounded_reserve}. Частичный пакет сверяется только по известной части и остается "
        "без разрешения на подачу",
        "",
        f"На проверяемых пакетах число случаев, где ранний зачет всей выручки скрывал бы нехватку "
        f"кассы, равно {sum(r['full_credit_masks_shortage'] for r in checked)}. "
        "Отдельные проверки раннего зачета e и выручки с неполным исполнением даны в таблице счетчиков",
        "",
        "Касса до покупки равна F = 1 − e − Σmᵢzᵢ. Резерв покупки равен (1 + f)P, "
        "поэтому свободные средства равны F − (1 + f)P. Чистые суммы подтвержденных выходов "
        "и прочих продаж равны (1 − f)e и (1 − f)L соответственно. Обе суммы поступают "
        "после покупок. Если по каждой продаже останется одна акция, при сумме их отметок T "
        "выручка текущего состава составит (1 − f)(L − T). Худший денежный остаток достигается "
        "при одновременном недоисполнении всех продаж. Сокращение исполненных покупок "
        "освобождает резерв во всех этих случаях",
        "",
        "При недоисполнении капитал после комиссии выше на fT, а стоимость акций выше на T. "
        "Сальдо после расчетов снижается на (1 − f)T. Остаток округления R = Σ(cᵢ − mᵢzᵢ) "
        "входит в F. Его задержка уменьшает сегодняшнюю свободную кассу на R. "
        "Разница с непрерывной кассой складывается из R и изменения резерва покупок. "
        "При PARTIAL непрерывная цель для этой сверки ограничена известными ценами",
        "",
        "Вымышленный пример. Капитал 1000 USD. Две старые бумаги стоят по 40 USD, "
        "в каждой по две акции. Непрерывная оценка этих остатков составляет 81 и 82 USD. "
        "Подтвержденный выход равен 819,98 USD по отметке. Подписанные заявки −1, −1 и +1, "
        "цена новой акции равна 20 USD, резерв с комиссией равен 20,02 USD. "
        "До покупки в кассе ровно 20,02 USD, поэтому запас ноль и кассовый допуск выполнен. "
        "Если задержать 3 USD округления, запас составит −3 USD. После расчетов будет "
        "899,08002 USD при полных продажах и 819,16002 USD, если обе продажи по одной акции "
        "не исполнятся. В последнем случае комиссия начислена только на подтвержденный выход "
        "и исполненную покупку. Если в этом примере купить еще одну акцию, доступная касса "
        "составит −20,02 USD. Досрочный зачет обязательного выхода ошибочно закрыл бы этот дефицит",
        "",
        "Цены и позиции условны. Вывод ограничен проверенными целыми пакетами и гарантией "
        "поступления исполненных продаж к следующей оценке. Фактическое зачисление, исполнение "
        "и годовой VaR остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    for key in ("scope", "pairs", "cash_checks"):
        rows = result[key]
        with (out / f"{key}.csv").open("w", newline="", encoding="utf-8") as file:
            table = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            table.writeheader()
            table.writerows(rows)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r150 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            days = feed.DAYS
            require(len(days) == 106 and feed.BOOKS == BOOKS and feed.ARMS == ARMS and feed.F == FEE, "COVERAGE")
            result = summarize(feed.walk(data), feed, days)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in STOP_REASONS else type(error).__name__
            stop = dict(status="STOP", reason=reason, scope=None, publication="COUNTS_ONLY",
                        actual_settlement="UNKNOWN", actual_execution="UNKNOWN", annual_var="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(f"# STOP\n\nПричина остановки {reason}. Результат UNKNOWN\n", encoding="utf-8")
            raise SystemExit(1) from None
    write(out, result)


if __name__ == "__main__":
    main()
