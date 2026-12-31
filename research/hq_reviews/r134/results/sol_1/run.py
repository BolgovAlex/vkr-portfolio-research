"""Границы оборота на сохраненных входящих состояниях четырех книг"""

import csv
import json
import sys
from collections import Counter
from math import fsum
from pathlib import Path

from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r134 import feed
from r134.results.sol_1 import turnover as math_rule


UNKNOWN = "UNKNOWN"
WITHHELD = "WITHHELD"
MIN_PUBLIC_MONTHS = 3
ACTIVITY = ("FIRST_ENTRY", "RETURN", "READY_TO_READY", "TO_CASH", "CASH_TO_CASH", "INITIAL_CASH")
SUMS = ("turnover", "sales", "exit", "minimum", "minimum_net_exit", "excess", "saving_usd",
        "fee_usd", "exit_usd", "exit_fee_usd")
YEAR_SUMS = ("turnover", "exit", "minimum", "minimum_net_exit", "excess", "saving_usd")


def activity(prior, seen_ready, ready):
    if ready:
        if prior:
            return "READY_TO_READY"
        return "RETURN" if seen_ready else "FIRST_ENTRY"
    if prior is None:
        return "INITIAL_CASH"
    return "TO_CASH" if prior else "CASH_TO_CASH"


def lp_controls(book, kind, measured, checked, audit):
    categories = []
    if measured["q"] > 0 and not math_rule.total(measured["c"]) and not measured["e"]:
        categories.append("ENTRY")
    if kind == "READY_TO_READY" and measured["e"] > 0:
        categories.append("EXIT")
    if kind == "READY_TO_READY" and measured["q"] > 0 and math_rule.total(measured["c"]) > 0:
        categories.append("CONTINUING")
    pending = tuple(label for label in categories if (book, label) not in checked)
    if not pending:
        return
    checked.update((book, label) for label in pending)
    audit["calls"] += 1
    try:
        optimum = math_rule.independent_lp(measured["c"], measured["e"], measured["q"], eps=math_rule.TOL)
        diff = abs(optimum - float(measured["minimum"]))
        audit["max_difference"] = max(audit["max_difference"], diff)
        if diff > math_rule.LP_TOL:
            raise math_rule.Invalid("LP_CERTIFICATE_MISMATCH")
    except math_rule.Invalid:
        audit["stop"] += 1
        raise
    audit["ok"] += 1
    for label in pending:
        audit["categories"][label] += 1


def study(root, *, source=feed, through=None):
    """Проверить сигнал перед запросом следующего, без чтения его исхода"""
    through = through or source.DAYS[-1]
    expected = (*source.DAYS[1:], source.END)
    index = source.DAYS.index(through)
    stream = iter(source.signals(root, through=through))
    rows, signals, events = [], [], []
    audits = {"calls": 0, "ok": 0, "stop": 0, "max_difference": 0.0, "categories": Counter()}
    checked = set()
    seen_ready = False
    prior = None
    for day, end in zip(source.DAYS[:index + 1], expected[:index + 1], strict=True):
        try:
            signal = next(stream)
            job = signal["job"]
            if (job["day"], job["end"]) != (day, end) or type(job["ready"]) is not bool:
                raise math_rule.Invalid("CALENDAR_OR_READY")
            if set(signal["books"]) != set(source.BOOKS):
                raise math_rule.Invalid("BOOKS")
        except OSError:
            events.append({"day": day, "status": UNKNOWN, "reason": "SIGNALS_UNAVAILABLE"})
            break
        except math_rule.Invalid as exc:
            events.append({"day": day, "status": exc.status, "reason": str(exc)})
            break
        except (ValueError, KeyError, TypeError, StopIteration, EOFError):
            events.append({"day": day, "status": "STOP", "reason": "SIGNALS_INVALID"})
            break

        ready = job["ready"]
        kind = activity(prior, seen_ready, ready)
        signals.append({"day": day, "end": end, "ready": ready, "kind": kind})
        for book in source.BOOKS:
            row = {"day": day, "end": end, "book": book, "kind": kind, "ready": ready}
            try:
                order = signal["books"][book]
                if order.get("x") is not None and len(order["x"]) != len(job["keys"]):
                    raise math_rule.Invalid("TARGET_KEY_LENGTH")
                measured = math_rule.measure(order, ready)
                lp_controls(book, kind, measured, checked, audits)
                # Остаются лишь агрегируемые числа. Вектор свидетеля и прошлые позиции далее не нужны
                row.update({
                    key: float(value) if value is not None else None
                    for key, value in measured.items() if key not in ("c", "e", "q")
                })
                row["status"] = "OK"
            except math_rule.Invalid as exc:
                row["status"] = exc.status
                events.append({"day": day, "book": book, "status": exc.status, "reason": str(exc)})
            except (ValueError, KeyError, TypeError, ArithmeticError):
                row["status"] = "STOP"
                events.append({"day": day, "book": book, "status": "STOP", "reason": "ORDER_INVALID"})
            rows.append(row)
        prior = ready
        seen_ready |= ready
    return rows, signals, events, audits


def aggregate(rows):
    complete = [row for row in rows if row["status"] == "OK"]
    counts = {
        "signals": len(rows), "evaluated": len(complete),
        "ready_to_ready": sum(row["kind"] == "READY_TO_READY" for row in rows),
        "stop": sum(row["status"] == "STOP" for row in rows),
        "unknown": sum(row["status"] == UNKNOWN for row in rows),
    }
    active = [row for row in complete if row["kind"] == "READY_TO_READY"]
    sales, exits = fsum(row["sales"] for row in active), fsum(row["exit"] for row in active)
    ready_known = len(active) == counts["ready_to_ready"]
    comparison = {
        "ready_sales": sales if ready_known else UNKNOWN,
        "ready_exit": exits if ready_known else UNKNOWN,
        "ready_exit_fraction": exits / sales if ready_known and sales else UNKNOWN,
    }
    if len(complete) != len(rows):
        return {**counts, **dict.fromkeys((*SUMS, "minimum_fraction"), UNKNOWN), **comparison}
    sums = {field: fsum(row[field] for row in complete) for field in SUMS}
    turnover = sums["turnover"]
    return {**counts, **sums, "minimum_fraction": sums["minimum"] / turnover if turnover else UNKNOWN, **comparison}


def broad_enough(rows, *, annual=False):
    """Публикация аддитивных сумм только при широком ненулевом вкладе"""
    good = [row for row in rows if row["status"] == "OK"]

    def visible(values, material):
        count = sum(abs(value) > material for value in values)
        return count == 0 or count >= MIN_PUBLIC_MONTHS

    for key in YEAR_SUMS if annual else SUMS:
        if not visible((row[key] for row in good), 1e-6 if key.endswith("_usd") else 1e-10):
            return False
    if annual:
        return True

    for active in (True, False):
        group = [r for r in good if (r["kind"] == "READY_TO_READY") == active]
        # Эти компоненты восстанавливаются также разностями публикуемых сумм
        derived = (
            [r["sales"] for r in group], [r["exit"] for r in group],
            [r["sales"] - r["exit"] for r in group], [r["turnover"] - r["sales"] for r in group],
        )
        if any(not visible(values, 1e-10) for values in derived):
            return False
    return True


def hide_financial(rollup):
    fields = (*SUMS, "minimum_fraction", "ready_sales", "ready_exit", "ready_exit_fraction")
    return {key: WITHHELD if key in fields and value != UNKNOWN else value for key, value in rollup.items()}


def annual_rollup(rows):
    amounts = aggregate(rows)
    columns = ("signals", "evaluated", "ready_to_ready", "stop", "unknown", *YEAR_SUMS, "minimum_fraction")
    return {key: amounts[key] for key in columns}


def annual_partition(rows):
    """Широкие группы из целых календарных частей внутри каждого горизонта"""
    by_year = {}
    for row in rows:
        by_year.setdefault(row["end"][:4], []).append(row)
    result, pending = [], []
    for group in by_year.values():
        pending.extend(group)
        if broad_enough(pending, annual=True):
            result.append(pending)
            pending = []
    if pending:
        while result and not broad_enough(pending, annual=True):
            pending = result.pop() + pending
        result.append(pending)
    return result


def annual_tables(rows, strict_end):
    years, groups = [], []
    for book in feed.BOOKS:
        owned = [r for r in rows if r["book"] == book]
        by_year = {}
        for row in owned:
            by_year.setdefault(row["end"][:4], []).append(row)
        group_ids = {}
        yearly_groups = {}
        for kind, subset in (
            ("STRICT", [r for r in owned if r["end"] <= strict_end]),
            ("LATE", [r for r in owned if r["end"] > strict_end]),
        ):
            for part in annual_partition(subset):
                start, end = part[0]["end"], part[-1]["end"]
                label = f"{kind}_{start[:4]}_{end[:4]}"
                group_rollup = annual_rollup(part)
                safe = broad_enough(part, annual=True)
                if not safe:
                    group_rollup = hide_financial(group_rollup)
                groups.append({"book": book, "group": label, "first_end": start, "last_end": end, **group_rollup})
                for row in part:
                    group_ids[row["end"]] = label
                    yearly_groups[row["end"]] = start[:4] == end[:4] and safe
        for year, part in by_year.items():
            rollup = annual_rollup(part)
            if not all(yearly_groups[r["end"]] for r in part) or not broad_enough(part, annual=True):
                rollup = hide_financial(rollup)
            labels = sorted({group_ids[r["end"]] for r in part})
            years.append({"book": book, "year": year, "financial_groups": " | ".join(labels), **rollup})
    return years, groups


def reports(rows, signals, events, audits, strict_end=feed.STRICT_END):
    strict = [r for r in signals if r["end"] <= strict_end]
    completed_h_days = {r["day"] for r in rows if r["book"] == "H" and r["status"] == "OK"}
    scope = {
        "signals": len(signals), "ready": sum(r["ready"] for r in signals),
        "strict_signals": len(strict), "strict_ready": sum(r["ready"] for r in strict),
        "evaluated": sum(r["kind"] == "READY_TO_READY" and r["day"] in completed_h_days for r in strict),
    }
    periods = {
        "STRICT": [r for r in rows if r["end"] <= strict_end],
        "LATE": [r for r in rows if r["end"] > strict_end],
        "FULL": rows,
    }
    horizons, transitions = [], []
    for horizon, part in periods.items():
        for book in feed.BOOKS:
            selected = [r for r in part if r["book"] == book]
            full = aggregate(selected)
            if not broad_enough(selected):
                full = hide_financial(full)
            horizons.append({"horizon": horizon, "book": book, **full})
            by_kind = {kind: [r for r in selected if r["kind"] == kind] for kind in ACTIVITY}
            starting = [r for r in selected if r["kind"] in ("FIRST_ENTRY", "RETURN")]
            by_kind["FIRST_OR_RETURN"] = starting
            broad = {key: broad_enough(value) for key, value in by_kind.items()
                     if key not in ("FIRST_ENTRY", "RETURN", "READY_TO_READY")}
            for kind, subset in by_kind.items():
                amounts = aggregate(subset)
                if (kind in ("FIRST_ENTRY", "RETURN") or not broad_enough(subset)
                    or (kind != "READY_TO_READY" and not all(broad.values()))):
                    amounts = hide_financial(amounts)
                transitions.append({"horizon": horizon, "book": book, "transition": kind, **amounts})

    main_h = next(r for r in horizons if r["horizon"] == "STRICT" and r["book"] == "H")
    share = main_h["ready_exit_fraction"]
    selector = ("RISK" if share == UNKNOWN else UNKNOWN if share == WITHHELD
                else "STABLE_COMPOSITION" if share >= 0.5 else "PARTIAL_TRANSITION")
    if any(event["day"] <= strict_end and "book" not in event for event in events):
        selector = UNKNOWN
        share = UNKNOWN
    diagnostics = [r for r in rows if r["status"] == "OK"]
    years, groups = annual_tables(rows, strict_end)
    overall = "STOP" if any(r["status"] == "STOP" for r in events) else UNKNOWN if events else "OK"
    summary = {
        "status": overall, "scope": scope, "horizon": horizons,
        "plan_point_2_h": {
            "strict_transitions": main_h["ready_to_ready"], "evaluated": scope["evaluated"],
            "exit": main_h["ready_exit"], "sales": main_h["ready_sales"], "fraction": share,
            "threshold": 0.5, "next_diagnostic": selector,
        },
        "method_checks": {
            "preserved_q_over_nominal_cap_count": sum(r["q_excess"] > 0 for r in diagnostics),
            "max_q_excess": max((r["q_excess"] for r in diagnostics), default=None),
            "max_saved_limit_error": max((r["cap_error"] for r in diagnostics), default=None),
            "max_saved_turnover_error": max((r["turnover_error"] for r in diagnostics), default=None),
            "max_saved_fee_error": max((r["fee_error"] for r in diagnostics), default=None),
            "max_hard_minus_numeric_min": max((r["hard_difference"] for r in diagnostics if r["hard_difference"] is not None), default=None),
            "negative_excess_roundoff_count": sum(r["excess"] < 0 for r in diagnostics),
            "max_negative_excess_abs": max((-r["excess"] for r in diagnostics if r["excess"] < 0), default=0.0),
            "lp": audits,
        },
        "events": events,
        "new_portfolio_targets": 0,
        "realized_gain_at_minimum": UNKNOWN,
    }
    return {"summary": summary, "horizons": horizons, "transitions": transitions, "years": years, "annual_groups": groups}


def display(value, scale=1, digits=2):
    if value in (None, UNKNOWN, WITHHELD):
        return UNKNOWN if value is None else value
    return f"{scale * value:,.{digits}f}".replace(",", " ").replace(".", ",")


def proof(value):
    return f"{value:.2e}" if value is not None else UNKNOWN


def section(report):
    summary = report["summary"]
    scope = summary["scope"]
    rule = summary["plan_point_2_h"]
    controls = summary["method_checks"]
    horizon = summary["horizon"]
    h = next(row for row in horizon if row["horizon"] == "STRICT" and row["book"] == "H")
    selection_text = {
        "STABLE_COMPOSITION": "По пункту 2 плана первым проверяется устойчивость состава",
        "PARTIAL_TRANSITION": "По пункту 2 плана первым проверяется неполный переход к цели внутри допущенного набора",
        "RISK": "При нулевом или неизвестном знаменателе первым проверяется риск",
        UNKNOWN: "Приоритет по пункту 2 остается UNKNOWN из-за разрыва входа",
    }[rule["next_diagnostic"]]
    strict_h = {row["transition"]: row for row in report["transitions"]
                if row["horizon"] == "STRICT" and row["book"] == "H"}
    starts = strict_h["FIRST_OR_RETURN"]
    cash = strict_h["TO_CASH"]
    h_excess_fraction = (
        h["excess"] / h["turnover"] if h["turnover"] not in (0, UNKNOWN, WITHHELD) else UNKNOWN
    )
    lines = [
        "# Неизбежный оборот при сохранении общей доли акций",
        "",
        f"У H на строгом участке продажи без датированной связи составляют "
        f"{display(rule['fraction'], 100)}% всех продаж на {rule['evaluated']} переходах между "
        f"допущенными наборами. Числитель {display(rule['exit'])}, знаменатель {display(rule['sales'])}, "
        f"оба измерены суммой долей входящего капитала. {selection_text}",
        "",
        f"Весь поток содержит {scope['signals']} сигналов, из них {scope['ready']} с допуском. "
        f"До 28.06.2019 доступны {scope['strict_signals']} сигналов и {scope['strict_ready']} допусков. "
        "Счетчик evaluated относится к строгим переходам H между двумя допущенными наборами "
        "с проверенной границей оборота. Первый сигнал предыдущего набора не имеет. "
        "Оставшиеся 30 месяцев относятся к условному продолжению FLAT",
        "",
        "На каждом входящем состоянии сохранена суммарная доля акций после комиссии. Полный оборот "
        "разложен на продажи без связи, остальную часть минимума и превышение над минимумом. "
        "Суммы оборотов складывают месячные доли со своим знаменателем NAV. Потолок возможной "
        "экономии комиссии рассчитан как 0,03% от превышения в долях, умноженного на входящий NAV "
        "каждого месяца. Денежная оценка измеряет отдельные состояния на сохраненном пути",
        "",
        "| Период | Книга | Оборот | Выход без связи | Остальной минимум | Сверх минимума | Минимум, % | Потолок экономии, USD |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in horizon:
        lines.append(
            f"| {row['horizon']} | {row['book']} | {display(row['turnover'])} | {display(row['exit'])} | "
            f"{display(row['minimum_net_exit'])} | {display(row['excess'])} | "
            f"{display(row['minimum_fraction'], 100)} | {display(row['saving_usd'])} |"
        )
    lines.extend([
        "",
        f"У H на строгом участке сверх минимума остается {display(h_excess_fraction, 100)}% оборота. "
        "Даже при полном использовании этого запаса помимо продаж без связи придется исполнить "
        f"{display(h['minimum_net_exit'])} единиц оборота. В эту часть входят изменение общей "
        "экспозиции и приведение к лимитам. Поэтому объемы выхода без связи и обязательный "
        "минимум отвечают на разные вопросы",
        "",
        f"У H на строгом участке было {strict_h['FIRST_ENTRY']['signals']} первое вхождение в акции, "
        f"{strict_h['RETURN']['signals']} возврата и {cash['signals']} перехода в деньги. "
        f"Первый вход и возвраты вместе дали {display(starts['turnover'])} единицы оборота, "
        f"а выходы в деньги дали {display(cash['turnover'])}. Финансовые итоги входа и возвратов "
        "объединены для защиты малой группы. Годовые итоги рассчитаны по окончанию месяца. Разреженные годы "
        "вынесены в соседние агрегированные группы внутри строгого и позднего участков. "
        "[Переходы](transitions.csv), [календарные годы](years.csv), [группы лет](annual_groups.csv)",
        "",
        f"Независимая линейная проверка приняла {controls['lp']['ok']} из {controls['lp']['calls']} "
        f"контрольных точек с максимальным расхождением {proof(controls['lp']['max_difference'])}. "
        f"Сохраненная доля превышала точный номинальный потолок на "
        f"{controls['preserved_q_over_nominal_cap_count']} решениях, максимум "
        f"{proof(controls['max_q_excess'])}. Во всех расчетах сохранена исходная доля, "
        "лимиты проверены с тем же абсолютным допуском 10⁻¹⁰, что и при приемке. "
        f"Максимальная разница с точной границей на строго допустимых долях "
        f"{proof(controls['max_hard_minus_numeric_min'])}. [Доказательство](../METHOD.md)",
        "",
        "Связь состава, приведение к лимитам и изменение общей доли формируют механический минимум. "
        "Сокращение оборота сверх него может сменить конкретные бумаги и последующий счет. "
        "Доходность, риск и исполнение при таком переходе остаются UNKNOWN",
        "",
    ])
    return "\n".join(lines)


def write(destination, report):
    destination.mkdir(parents=True, exist_ok=False)
    for name in ("horizons", "transitions", "years", "annual_groups"):
        rows = report[name]
        if not rows:
            rows = [{"status": UNKNOWN}]
        with (destination / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            table = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
            table.writeheader()
            table.writerows(rows)
    (destination / "section.md").write_text(section(report), encoding="utf-8")
    (destination / "summary.json").write_text(
        json.dumps(report["summary"], ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )


def main(repo, destination, root):
    if destination.exists():
        raise FileExistsError("Каталог результатов уже существует")
    with threadpool_limits(limits=1):
        output = reports(*study(root))
    write(destination, output)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO NEW_OUTPUT R134_DATA")
    main(*(Path(value).resolve() for value in sys.argv[1:]))
