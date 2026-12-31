"""Сверка денежных запасов и влияния одного изменения годового порога"""

from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import scored


BOOKS = ("H", "B", "M")
ARMS = ("K", "J")
STATUSES = ("UNKNOWN", "FULL", "PARTIAL")
COUNT_FIELDS = (
    "cases", "active", "cash_fail", "due_fail", "past_fail", "current_fail", "fixed_fail",
    "current_false_accept", "current_false_reject", "annual_false_accept", "annual_false_reject",
    "overall_false_accept", "overall_false_reject", "active_false_accept", "active_false_reject",
    "overall_ok", "fixed_overall_ok", "active_ok", "fixed_active_ok",
)
STOP_REASONS = {"BALANCE", "COVERAGE", "DUPLICATE_SIGNAL", "R150_BRIDGE", "SCOPE"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unfrozen_flows(feed, row, n):
    """Касса и известные позиции при всех покупках и остатке по одной акции"""
    held = feed.mark(row, row["m"])
    target = feed.mark(row, n)
    delta = tuple(t - h for t, h in zip(target, held, strict=True))
    buys = sum((x for x in delta if x > 0), feed.ZERO)
    sales = -sum((x for x in delta if x < 0), feed.ZERO)
    missed = tuple(z if v < 0 else feed.ZERO for v, z in zip(delta, row["z"], strict=True))
    known = tuple(t + l for t, l in zip(target, missed, strict=True))
    opening = 1 - row["e"] - sum(held, row["C"])
    require(opening == row["free0"] and row["C"] == sum(row["frozen"], feed.ZERO), "BALANCE")
    free = opening - (1 + feed.F) * buys
    executed = row["e"] + sales - sum(missed, feed.ZERO)
    settled = free + (1 - feed.F) * executed
    fee = feed.F * (buys + executed)
    return free, settled, fee, known


def audit_cash(feed, row, flows, d, margins):
    free, settled, fee, known = flows
    residual = {}
    for sign in (-1, 1):
        frozen = tuple((1 + sign * d) * v for v in row["frozen"])
        positions = tuple(x + y for x, y in zip(known, frozen, strict=True))
        stock = sum(positions, feed.ZERO)
        valued = 1 - row["C"] + sum(frozen, feed.ZERO)
        require(valued == 1 + sign * d * row["C"] and settled + stock == valued - fee, "BALANCE")
        residual[sign] = stock - max(positions, default=feed.ZERO)

    expected = dict(
        free=free,
        due=settled + feed.KEEP * residual[-1] - row["due"],
        past=settled + feed.KEEP * (1 - feed.F) * residual[-1] - row["past"],
        current=settled + feed.KEEP * (1 - feed.F) * residual[1] - feed.KEEP * (1 + d * row["C"]),
        fixed=settled + feed.KEEP * (1 - feed.F) * residual[-1] - feed.KEEP,
    )
    require(all(margins[key] == v for key, v in expected.items()), "BALANCE")
    if row["C"] == 0 or d == 0:
        require(margins["current"] == margins["fixed"], "BALANCE")


def compare(slot, margins, active):
    current = margins["current"] >= 0
    fixed = margins["fixed"] >= 0
    older = min(margins["due"], margins["past"]) >= 0
    rest = min(margins["free"], margins["issuer"], margins["stocks"]) >= 0
    actual_ok = current and older and rest
    fixed_ok = fixed and older and rest
    accept = fixed and not current
    reject = current and not fixed
    slot.update(
        cases=1, active=active,
        cash_fail=margins["free"] < 0, due_fail=margins["due"] < 0, past_fail=margins["past"] < 0,
        current_fail=not current, fixed_fail=not fixed,
        current_false_accept=accept, current_false_reject=reject,
        annual_false_accept=accept and older, annual_false_reject=reject and older,
        overall_false_accept=fixed_ok and not actual_ok, overall_false_reject=actual_ok and not fixed_ok,
        active_false_accept=active and fixed_ok and not actual_ok,
        active_false_reject=active and actual_ok and not fixed_ok,
        overall_ok=actual_ok, fixed_overall_ok=fixed_ok, active_ok=active and actual_ok,
        fixed_active_ok=active and fixed_ok,
    )


def summarize(rows, feed, expected_days):
    seen = defaultdict(set)
    coverage, counts = defaultdict(Counter), defaultdict(Counter)
    r150_checks = 0

    for row in rows:
        day, book = row["day"], row["book"]
        require(book in BOOKS and book not in seen[day], "DUPLICATE_SIGNAL")
        seen[day].add(book)
        for arm in ARMS:
            plan = row["plans"][arm]
            status = plan["status"]
            require(status in STATUSES and (row["C"] > 0) == (status == "UNKNOWN"), "SCOPE")
            coverage[book, arm][status] += 1
            n = plan["n"]
            active = any(v for v in feed.signed(row, n) if v is not None)
            state = unfrozen_flows(feed, row, n)
            for d in feed.RADII:
                margins = scored(row, arm, d)
                audit_cash(feed, row, state, d, margins)
                if d == 0 and row["C"] == 0:
                    old = {key: margins[key] for key in ("free", "due", "issuer", "stocks")}
                    old["remaining"] = min(margins["past"], margins["current"])
                    require(old == feed.old.scores(row, n, short=True), "R150_BRIDGE")
                    r150_checks += 1
                compare(counts[book, arm, status, d], margins, active)

    require(set(seen) == set(expected_days) and all(books == set(BOOKS) for books in seen.values()), "COVERAGE")
    scopes, table = [], []
    for book in BOOKS:
        for arm in ARMS:
            scope = coverage[book, arm]
            require(sum(scope.values()) == len(seen), "SCOPE")
            scopes.append(dict(book=book, arm=arm, **{k: scope[k] for k in STATUSES}))
            for status in STATUSES:
                for d in feed.RADII:
                    k = counts[book, arm, status, d]
                    require(k["cases"] == scope[status] and k["active"] == counts[book, arm, status, feed.ZERO]["active"],
                            "SCOPE")
                    require(k["fixed_overall_ok"] - k["overall_ok"] == k["overall_false_accept"] - k["overall_false_reject"]
                            and k["fixed_active_ok"] - k["active_ok"] == k["active_false_accept"] - k["active_false_reject"],
                            "SCOPE")
                    table.append(dict(book=book, arm=arm, scope=status, radius_pct=int(100 * d),
                                      **{key: int(k[key]) for key in COUNT_FIELDS}))

    return dict(status="OK", actual_prices="UNKNOWN", actual_execution="UNKNOWN", annual_var="UNKNOWN",
                publication="COUNTS_ONLY", dates=len(seen), scope=scopes, protection=table,
                checks=dict(cash_invariance="OK", capital_identity="OK", time_buckets="OK", r150_bridge=r150_checks))


def section(result):
    table = result["protection"]
    base = [r for r in result["scope"] if r["arm"] == "K"]
    unknown = sum(r["UNKNOWN"] for r in base)
    full = sum(r["FULL"] for r in base)
    partial = sum(r["PARTIAL"] for r in base)
    lines = [
        "# Замороженная стоимость, свободная касса и три срока защиты",
        "",
        f"На {result['dates']} сигналах каждого счета H, B и M основная группа включает "
        f"{unknown} состояний UNKNOWN, где стоимость имеющейся позиции известна только в условном "
        f"диапазоне. Отдельно проверены {full} состояний FULL и {partial} PARTIAL",
        "",
        "| Отклонение оценки | План | Состояний UNKNOWN | Ошибка нового срока, допуск / отказ | "
        "Ошибка годовой защиты, допуск / отказ | Ошибка полного допуска, допуск / отказ | "
        "Ошибка полного допуска для ненулевой заявки, допуск / отказ |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for pct in (0, 10, 100):
        for arm in ARMS:
            sel = [r for r in table if (r["scope"], r["radius_pct"], r["arm"]) == ("UNKNOWN", pct, arm)]
            cells = []
            for prefix in ("current", "annual", "overall", "active"):
                left = sum(r[prefix + "_false_accept"] for r in sel)
                right = sum(r[prefix + "_false_reject"] for r in sel)
                cells.append(f"{left} / {right}")
            n = sum(r["cases"] for r in sel)
            lines.append(f"| {pct}% | {arm} | {n} | " + " | ".join(cells) + " |")
    primary = [r for r in table if r["scope"] == "UNKNOWN"]
    yearly = {
        pct: tuple(sum(r[key] for r in primary if r["radius_pct"] == pct)
                   for key in ("annual_false_accept", "annual_false_reject"))
        for pct in (10, 100)
    }
    overall = sum(r["overall_false_accept"] + r["overall_false_reject"] for r in primary)
    other_limits = ""
    if not overall and any(a or b for a, b in yearly.values()) and not any(r["cash_fail"] for r in primary):
        other_limits = ". Остальные лимиты портфеля уже блокировали все расхождения по годовой защите"
    lines += [
        "",
        f"При 10% фиксация порога дала {yearly[10][0]} ложных допуска и {yearly[10][1]} ложных отказов "
        f"по годовой защите. При 100% счетчики равны {yearly[100][0]} и {yearly[100][1]} соответственно. "
        f"Число изменений полного допуска равно {overall}{other_limits}",
        "",
        "Ошибочный допуск возникает, когда фиксированный порог пропускает нарушение правильного условия. "
        "Ошибочный отказ означает обратное. Для годовой защиты учитываются три срока, для полного допуска "
        "добавляются касса и оба лимита. Ненулевая заявка означает одну или несколько операций по "
        "известным позициям. Все проверки используют независимый остаток до одной акции в каждой продаже",
        "",
        "Пусть F - исходная свободная касса, P - покупки, L - продажи текущего состава, T - "
        "стоимость непроданных акций, e - подтвержденные выходы. До расчетов свободно "
        "b = F − (1 + f)P. К следующей оценке доступно A = b + (1 − f)(e + L − T). "
        "Замороженная стоимость входит только в акции X. Если ее исходная сумма C, то капитал "
        "до комиссии равен V′ = 1 − C + Σ оценок замороженных позиций. После исполненных сделок "
        "A + X = V′ − f(e + P + L − T). Касса F при переоценке остается прежней",
        "",
        "Ближайший старый срок использует A + 0,75(X₋ − H₋) до продажи. Остальные старые сроки "
        "используют A + 0,75(1 − f)(X₋ − H₋) после условного выхода. Оба старых обязательства "
        "выражены в долях прежнего капитала и фиксированы. При росте замороженной оценки на единицу "
        "условная выручка от выживших акций растет не более чем на 0,75(1 − f), а требование нового "
        "старта растет на 0,75. Поэтому худший запас нового старта берется на верхней оценке. "
        "При фиксации требования на прежнем капитале минимум берется на нижней оценке",
        "",
        "Вымышленный пример. Капитал 1000 USD, замороженная бумага оценена на 40 USD. "
        "Известные 37 позиций стоят по 20 USD, подтвержденный выход стоит 215,996 USD. "
        "Перед покупкой доступно 4,004 USD. Одна новая акция по 4 USD с комиссией 10 б.п. "
        "исчерпывает кассу, а покупка двух дала бы дефицит 4,004 USD. "
        "Включение замороженной оценки или выручки выхода в сегодняшние деньги его скрыло бы. "
        "При отклонении оценки на 100% и прежних требованиях по 700 USD верный запас нового "
        "срока равен −6,777996 USD, а ошибочно фиксированный дает +8,237004 USD. "
        "При отсутствии второй покупки остальные ограничения проходят",
        "",
        f"В группах FULL и PARTIAL замороженных позиций нет. На {result['checks']['r150_bridge']} пакетах "
        "этих двух групп при нулевом отклонении запасы совпали с R150. Исходные статусы сохранены. "
        "Фактические цены, "
        "исполнение и годовой VaR остаются UNKNOWN. Защита условна при заданных диапазонах, "
        "поступлениях к следующей оценке и возможности последующего полного выхода",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    for key in ("scope", "protection"):
        rows = result[key]
        with (out / f"{key}.csv").open("w", newline="", encoding="utf-8") as file:
            table = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            table.writeheader()
            table.writerows(rows)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r151 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            days = feed.DAYS
            require(len(days) == 106 and feed.BOOKS == BOOKS and feed.ARMS == ARMS, "COVERAGE")
            result = summarize(feed.walk(data), feed, days)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in STOP_REASONS else type(error).__name__
            stop = dict(status="STOP", reason=reason, scope=None, publication="COUNTS_ONLY",
                        actual_prices="UNKNOWN", actual_execution="UNKNOWN", annual_var="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(f"# STOP\n\nПричина остановки {reason}. Результат UNKNOWN\n", encoding="utf-8")
            raise SystemExit(1) from None
    write(out, result)


if __name__ == "__main__":
    main()
