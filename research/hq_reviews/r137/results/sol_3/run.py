"""Разовые отчеты о задержке поступлений"""

import csv
from itertools import product
import json
from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r137.results.sol_3.api import BUY, SELL, TOL, funding, required


RULE_PRIORITY = ("robust", "full", "half", "history", "floor")
METHOD_PRIORITY = ("retain", "radial", "matched")
CASH_FIELDS = ("paid", "pending", "free", "total")
CAPITAL_USD = 100_000
MAIN = ("robust", "retain")


def assess(s):
    balances = {}
    loss = {}
    for (name, mode), plans in s["plans"].items():
        for method, plan in plans.items():
            z = funding(s, name, mode, method)
            if (abs(fsum((z["free"], z["pending"], -z["total"]))) > TOL
                    or abs(z["total"] - plan["cash"]) > TOL or z["free"] < -TOL):
                raise ValueError("CASH_BALANCE")
            balances[name, mode, method] = z
    for name in s["targets"]:
        for method, delayed in s["plans"][name, "delayed"].items():
            available = s["plans"][name, "available"][method]
            delta = available["F"] - delayed["F"]
            if delta < -TOL:
                raise ValueError("DELAY_BOUND")
            loss[name, method] = delta

    q = {name: required(s, name) for name in s["targets"]}
    small_gaps = set()
    for name, value in q.items():
        z = balances[name, "available", "retain"]
        if value is not None and value > 0.0 and z["paid"] - z["before"] <= TOL:
            small_gaps.add(name)

    reference = []
    for mode in ("available", "delayed"):
        plan = s["plans"]["robust", mode]["retain"]
        reference.append(plan["A"] - balances["robust", mode, "retain"]["total"])
    delayed_cash = {(n, m): z for (n, mode, m), z in balances.items() if mode == "delayed"}
    return delayed_cash, loss, q, small_gaps, reference[0] - reference[1]


def public_means(series, priority):
    """Проверка опоры величин и разностей перед выпуском средних"""
    released, result = {}, {}
    for key in priority:
        vectors = series[key]
        numeric = {field: tuple(0.0 if v is None else v for v in column)
                   for field, column in vectors.items()}
        enough = all(sum(abs(v) > TOL for v in column) >= 5 for column in numeric.values())
        safe_diff = all(
            sum(abs(a - b) > TOL for a, b in zip(column, other[field], strict=True)) not in range(1, 5)
            for other in released.values()
            for field, column in numeric.items()
        )
        if enough and safe_diff:
            released[key] = numeric
            result[key] = {field: fsum(v for v in column if v is not None) / sum(v is not None for v in column)
                           for field, column in vectors.items()}
    return result


def funding_counts(key, reports):
    name, method = key
    selected = [balances[key] for balances, _, _, _, _ in reports]
    versus_radial = [balances[key]["pending"] - balances[name, "radial"]["pending"]
                     for balances, _, _, _, _ in reports]
    versus_matched = [balances[key]["pending"] - balances[name, "matched"]["pending"]
                      for balances, _, _, _, _ in reports]
    return dict(
        name=name, method=method, dates=len(selected),
        pending_positive=sum(z["pending"] > TOL for z in selected),
        free_near_zero=sum(abs(z["free"]) <= TOL for z in selected),
        free_negative_machine=sum(z["free"] < 0.0 for z in selected),
        pending_higher_vs_radial=sum(v > TOL for v in versus_radial),
        pending_lower_vs_radial=sum(v < -TOL for v in versus_radial),
        pending_higher_vs_matched=sum(v > TOL for v in versus_matched),
        pending_lower_vs_matched=sum(v < -TOL for v in versus_matched),
    )


def delay_counts(key, values):
    return dict(
        name=key[0], method=key[1], dates=len(values),
        positive=sum(v > 0.0 for v in values), negative=sum(v < 0.0 for v in values),
        equal=sum(v == 0.0 for v in values),
        positive_outside_tol=sum(v > TOL for v in values),
        nonzero_within_tol=sum(0.0 < abs(v) <= TOL for v in values),
    )


def required_counts(name, series, reports):
    return dict(
        name=name, dates=len(series), known=sum(v is not None for v in series),
        zero=sum(v == 0.0 for v in series),
        positive=sum(v is not None and v > 0.0 for v in series),
        impossible=sum(v is None for v in series),
        positive_need_within_tol=sum(name in small for _, _, _, small, _ in reports),
    )


def window(reports, rules, methods, publish_amounts):
    keys = tuple(product(rules, methods))
    losses = {key: [loss[key] for _, loss, _, _, _ in reports] for key in keys}
    shares = {name: [q[name] for _, _, q, _, _ in reports] for name in rules}
    result = dict(
        dates=len(reports),
        funding=[funding_counts(key, reports) for key in keys],
        delay_cost=[delay_counts(key, losses[key]) for key in keys],
        required=[required_counts(name, shares[name], reports) for name in rules],
    )
    if not publish_amounts:
        return result

    # Независимая сверка основного среднего по тождеству F = A − total
    main = losses["robust", "retain"]
    alternative = [check for _, _, _, _, check in reports]
    if (abs(fsum(main) - fsum(alternative)) > TOL
            or sum(v > TOL for v in main) != sum(v > TOL for v in alternative)):
        raise ValueError("ROBUST_DELAY_CHECK")

    priority = tuple(product(RULE_PRIORITY, METHOD_PRIORITY))
    funding_vectors = {
        key: {field: [z[key][field] for z, _, _, _, _ in reports] for field in CASH_FIELDS}
        for key in keys
    }
    cash = public_means(funding_vectors, priority)
    delay = public_means({key: {"loss": losses[key]} for key in keys}, priority)
    thresholds = public_means({name: {"q": shares[name]} for name in rules}, RULE_PRIORITY)
    opening = [z["robust", "retain"]["before"] for z, _, _, _, _ in reports]
    result["mean_before_fraction"] = (
        round(fsum(opening) / len(opening), 8) if sum(v > TOL for v in opening) >= 5 else None
    )
    for row in result["funding"]:
        key = row["name"], row["method"]
        approved = cash.get(key, {})
        for field in CASH_FIELDS:
            shown = field in approved and (key == MAIN or field == "pending")
            row[f"mean_{field}_fraction"] = round(approved[field], 8) if shown else None
    for row in result["delay_cost"]:
        average = delay.get((row["name"], row["method"]), {}).get("loss")
        row["mean_delay_fraction"] = round(average, 8) if average is not None else None
        row["mean_delay_usd_per_100k"] = round(CAPITAL_USD * average, 2) if average is not None else None
    for row in result["required"]:
        average = thresholds.get(row["name"], {}).get("q")
        row["mean_required_fraction"] = round(average, 6) if average is not None else None
    return result


def summarize(rows, strict_end, rules, methods, scope):
    splits = {"strict": [], "later": []}
    for s, prepared, _ in rows:
        strict = s["end"] <= strict_end
        scope["signals"] += 1
        scope["ready"] += int(s["ready"])
        scope["strict_signals"] += int(strict)
        scope["strict_ready"] += int(strict and s["ready"])
        splits["strict" if strict else "later"].append(prepared)
    return dict(
        status="OK", actual_settlement="UNKNOWN", scope=scope,
        strict=window(splits["strict"], rules, methods, True),
        later=window(splits["later"], rules, methods, False),
    )


def number(value, scale=1, digits=2):
    if value is None:
        return "-"
    return f"{scale * value:,.{digits}f}".replace(",", " ").replace(".", ",")


def section(result):
    strict = result["strict"]
    n = strict["dates"]
    costs = {(row["name"], row["method"]): row for row in strict["delay_cost"]}
    q = {row["name"]: row for row in strict["required"]}
    main = costs["robust", "retain"]
    balances = {(row["name"], row["method"]): row for row in strict["funding"]}
    cash = balances[MAIN]
    matched = balances["robust", "matched"]
    lines = [
        "# Цена задержки выручки и минимальное зачисление",
        "",
        f"На {n} строгих месяцах до 28.06.2019 задержка выручки сокращала максимальное вложение "
        f"robust retain в среднем на {number(main['mean_delay_fraction'], 100, 4)} процентного пункта "
        f"входящего капитала, или {number(main['mean_delay_usd_per_100k'])} USD на условные 100 000 USD. "
        f"Уменьшение сверх численного допуска отмечено на {main['positive_outside_tol']} датах. "
        f"У radial цена задержки составила {number(costs['robust', 'radial']['mean_delay_usd_per_100k'])} USD "
        "на ту же сумму, экспозиция matched равна radial в каждом режиме. "
        f"Строгое окно включает {result['scope']['strict_ready']} сигналов с допуском и выходы при общем отказе",
        "",
        "Деньги до покупки равны исходной кассе. Из нее уходит (1 + a)B с комиссией на цену исполнения. "
        "В режиме delayed чистая выручка (1 − b)S остается требованием до условного расчета. "
        "После расчета доступная сумма увеличивается ровно на это требование. "
        "При полной доступности все чистые поступления входят в кассу сразу",
        "",
        "| Средний баланс robust retain в delayed | % входящего капитала |",
        "| --- | ---: |",
        f"| До покупки | {number(strict['mean_before_fraction'], 100, 4)} |",
        f"| Покупки с расходами | {number(cash['mean_paid_fraction'], 100, 4)} |",
        f"| Доступно после покупки | {number(cash['mean_free_fraction'], 100, 4)} |",
        f"| Требование к зачислению | {number(cash['mean_pending_fraction'], 100, 4)} |",
        f"| После условного зачисления | {number(cash['mean_total_fraction'], 100, 4)} |",
        "",
        f"Число дат, когда при задержке у robust retain требование к зачислению выросло относительно "
        f"radial, равно {cash['pending_higher_vs_radial']}. Оно снизилось на {cash['pending_lower_vs_radial']} "
        f"из {n} дат. По отношению к matched требование выросло на {cash['pending_higher_vs_matched']} датах "
        f"и снизилось на {cash['pending_lower_vs_matched']}. Средняя сумма к зачислению у retain составила "
        f"{number(cash['mean_pending_fraction'], 100, 4)}% входящего капитала, у matched - "
        f"{number(matched['mean_pending_fraction'], 100, 4)}%. "
        "При одном входе H рост требования означает меньшую стоимость удержанной части. "
        "Валовые продажи равны стоимости прежних акций за вычетом удержания",
        "",
        "При заданном вложении F покупки равны F − R, продажи равны Q − R, где R - удержание "
        "и Q - прежние акции. При доступной доле q чистой выручки каждый дополнительный доллар "
        "удержания повышает доступный остаток на (1 + a) − q(1 − b) доллара. "
        "Поэтому минимальный порог достигается максимальным удержанием при том же F. Даже с "
        "пересчетом потолка доли после затрат большее удержание невозможно, поскольку его верхний предел "
        "растет медленнее самого удержания. "
        "Берем F доступного retain и делим недостающее до покупки на чистую выручку этого пакета. "
        "Нулевая потребность дает 0, недостаточная чистая выручка оставляет порог неопределенным. "
        "[Доказательство и численный допуск](../README.md)",
        "",
        "| Исходная цель | Порог 0 | Положительный порог | Невозможно | Средняя доля чистой выручки, % |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in strict["required"]:
        lines.append(
            f"| {row['name']} | {row['zero']} | {row['positive']} | {row['impossible']} | "
            f"{number(row['mean_required_fraction'], 100)} |"
        )
    lines += [
        "",
        f"Средняя доля считается на датах с определенным порогом, включая нули. Для robust "
        f"это {q['robust']['known']} дат, на {q['robust']['positive']} из них нужно часть выручки "
        "получить до покупки, чтобы сохранить максимум вложений. Цена задержки усредняется по всем датам. "
        "Таблицы содержат все три метода и пять целей, в позднем окне приведены счетчики",
        "",
        "Это условный баланс одной покупки из сохраненного состояния H при фиксированной цене и тарифе. "
        "Фактическое зачисление, расходуемость денег, права на выплаты и результат последовательного счета UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8",
    )
    for name in ("funding", "delay_cost", "required"):
        rows = [dict(window=key, **row) for key in ("strict", "later") for row in result[key][name]]
        with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            csv_writer = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            csv_writer.writeheader()
            csv_writer.writerows(rows)
    (out / "section.md").write_text(section(result), encoding="utf-8")


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r137 import feed
    from threadpoolctl import threadpool_limits

    scope = dict.fromkeys(("signals", "ready", "strict_signals", "strict_ready"), 0)
    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            if ((feed.BUY, feed.SELL, feed.TOL) != (BUY, SELL, TOL)
                    or set(feed.RULES) != set(RULE_PRIORITY) or set(feed.METHODS) != set(METHOD_PRIORITY)):
                raise ValueError("FEED_CONTRACT")
            result = summarize(feed.walk(data, assess), feed.STRICT_END, feed.RULES, feed.METHODS, scope)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in {
                "CASH_INPUT", "CASH_BALANCE", "DELAY_BOUND", "ROBUST_DELAY_CHECK", "FEED_CONTRACT",
            } else type(error).__name__
            stop = dict(status="STOP", scope_status="PREFIX_ONLY", scope=scope,
                        reason=reason, actual_settlement="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(
                "# STOP\n\nРасчет остановлен на проверке входа или баланса. Результат UNKNOWN\n",
                encoding="utf-8",
            )
            raise
    write(out, result)


if __name__ == "__main__":
    main()
