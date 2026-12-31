"""Таблицы R132 для расчета издержек на сохраненных целях"""

import csv
import json
import sys
from math import fsum, log
from pathlib import Path

from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r132 import feed
from r132.results.sol_1 import api

UNKNOWN = "UNKNOWN"
PATH_FIELDS = (
    "nav", "cagr", "drawdown", "substitutions", "first_flat", "cash_months", "entries", "cash_exits",
    "buys_usd", "sells_usd", "turnover_usd", "turnover_nav", "commission_usd", "slippage_usd",
    "cost_usd", "entry_cost_usd", "cash_exit_cost_usd", "carried_cost_usd", "carrying_effect_usd",
    *api.CHECK_FIELDS,
)


def reference(repo):
    root = repo / "research" / "hq_reviews" / "r131" / "acceptance" / "output"
    with (root / "calendar.csv").open(newline="", encoding="utf-8") as tab:
        rows = list(csv.DictReader(tab))
    witness = {(r["book"], r["day"], r["end"]): r for r in rows}
    keys = {(book, day, end) for book in feed.BOOKS for day, end in zip(feed.DAYS, feed.CALENDAR[1:], strict=True)}
    api.required(len(witness) == len(rows) and witness.keys() == keys, "BASELINE_CALENDAR")
    return witness, json.loads((root / "summary.json").read_text(encoding="utf-8"))


def check_control(result, baseline):
    events = []
    errors = {}
    failed_books = set()
    for end, (name, months) in api.HORIZONS.items():
        for book in feed.BOOKS:
            row = result[end][api.CONTROL, book]
            if row["status"] != "OK":
                continue
            if book in failed_books:
                result[end][api.CONTROL, book] = {
                    "status": "STOP", "reason": "AFTER_CONTROL_ENDPOINT", "months": api.HORIZONS["2019-06-28"][1],
                }
                continue
            accepted = baseline[name]["books"][book]
            nav_error = api.relative_error(row["nav"], accepted["nav"])
            errors[f"{end}/{book}"] = nav_error
            if (
                nav_error <= api.NAV_TOL
                and row["months"] == accepted["months"] == months == baseline[name]["months"]
                and end == accepted["last"]
                and row["substitutions"] == accepted["substitutions"]
                and row["cash_months"] == accepted["cash_rule"]
                and abs(row["cagr"] - accepted["cagr"]) <= api.WEIGHT_TOL
                and abs(row["drawdown"] - accepted["drawdown"]) <= api.WEIGHT_TOL
                and abs(row["turnover_nav"] - accepted["turnover"]) <= api.WEIGHT_TOL
                and abs(row["commission_usd"] - accepted["fees"]) <= api.NAV_TOL * max(1.0, accepted["fees"])
                and abs(row["cash_exit_cost_usd"] + accepted["cash_effect"]) <= api.NAV_TOL * max(1.0, -accepted["cash_effect"])
                and (name != "strict" or row["substitutions"] == 0)
            ):
                continue
            reason = "CONTROL_ENDPOINT"
            failed_books.add(book)
            result[end][api.CONTROL, book] = {"status": "STOP", "reason": reason, "months": row["months"]}
            events.append({"case": api.CONTROL.key, "book": book, "end": end, "status": "STOP", "reason": reason})
    return events, errors


def run_cases(root, witness, baseline):
    original, events = api.replay(root, (api.CONTROL,), witness=witness)
    control_events, errors = check_control(original, baseline)
    events.extend(control_events)
    passed = all(row["status"] == "OK" for group in original.values() for row in group.values())
    if not passed:
        for group in original.values():
            group.update({
                (case, book): {"status": "UNKNOWN", "reason": "CONTROL_NOT_REPRODUCED", "months": 0}
                for case in api.CASES if case != api.CONTROL for book in feed.BOOKS
            })
        return original, events, errors, 4

    others, other_events = api.replay(root, tuple(case for case in api.CASES if case != api.CONTROL))
    events.extend(other_events)
    for end, group in others.items():
        original[end].update(group)
        for (case, book), point in tuple(original[end].items()):
            free = group[api.FREE, book]
            if point["status"] != "OK" or free["status"] != "OK":
                continue
            error = abs((free["nav"] - point["nav"]) - point["carried_cost_usd"]) / free["nav"]
            if error <= api.NAV_TOL:
                point["carry_reconcile_relative"] = error
            else:
                reason = "COST_CARRY_RECONCILIATION"
                original[end][case, book] = {"status": "STOP", "reason": reason, "months": point["months"]}
                events.append({"case": case.key, "book": book, "end": end, "status": "STOP", "reason": reason})

    return original, events, errors, 32


def pair_sign(value):
    if value is None:
        return UNKNOWN
    if abs(value) <= api.TIE_BP:
        return "TIE"
    return "+" if value > 0 else "-"


def d_value(left, right):
    if left["status"] != "OK" or right["status"] != "OK":
        return None
    return 10_000 * log(left["nav"] / right["nav"])


def brackets(grid_rows):
    """Соседние строгие знаки, включая численные ничьи между ними"""
    switches = []
    last = None
    for row in grid_rows:
        sign = row["sign"]
        if sign == UNKNOWN:
            last = None
        elif sign != "TIE":
            if last is not None and last["sign"] != sign:
                switches.append([last["slip_bp"], row["slip_bp"]])
            last = row
    return switches


def make_report(result, events, control_errors, cases_started):
    accounts, pairs, switches, control = [], [], [], []
    horizons = {}
    for end, (kind, expected_months) in api.HORIZONS.items():
        group = result[end]
        ranks = {}
        for case in api.CASES:
            books = [group[case, book] for book in feed.BOOKS]
            if all(row["status"] == "OK" for row in books):
                ordered = sorted(zip(feed.BOOKS, books, strict=True), key=lambda x: -x[1]["nav"])
                numerical_tie = any(pair_sign(d_value(a, b)) == "TIE" for (_, a), (_, b) in zip(ordered, ordered[1:]))
                ranks[case.key] = "NUMERICAL_TIE" if numerical_tie else [book for book, _ in ordered]
            else:
                ranks[case.key] = "STOP" if any(row["status"] == "STOP" for row in books) else UNKNOWN
            for book, row in zip(feed.BOOKS, books, strict=True):
                base = group[api.CONTROL, book]
                have_comparison = row["status"] == base["status"] == "OK"
                effects = {
                    label: row[key] - base[key] if have_comparison else UNKNOWN
                    for label, key in (
                        ("nav_change_vs_control_usd", "nav"), ("cost_change_vs_control_usd", "cost_usd"),
                        ("cagr_change_vs_control", "cagr"), ("drawdown_change_vs_control", "drawdown"),
                    )
                }
                item = {
                    "end": end, "horizon": kind, "book": book, "case": case.key,
                    "fee_bp": round(case.fee * 10_000), "slip_bp": case.bp, "slip_pct_per_side": case.bp / 100,
                    "status": row["status"], "reason": row["reason"], "months": row["months"],
                    **{key: row.get(key, UNKNOWN) for key in PATH_FIELDS},
                    **effects,
                    **({} if case == api.CONTROL else {
                        "control_nav_relative": UNKNOWN, "control_weight_absolute": UNKNOWN,
                    }),
                    "carry_reconcile_relative": row.get("carry_reconcile_relative", UNKNOWN),
                }
                accounts.append(item)
                if case == api.CONTROL:
                    control.append({key: item[key] for key in ("book", "end", "months", "nav", "substitutions")})

        for x, y in api.PAIRS:
            base = d_value(group[api.CONTROL, x], group[api.CONTROL, y])
            items = []
            for case in api.CASES:
                left, right = group[case, x], group[case, y]
                d = d_value(left, right)
                status = "OK" if d is not None else "STOP" if "STOP" in (left["status"], right["status"]) else UNKNOWN
                items.append({
                    "end": end, "horizon": kind, "pair": f"{x}/{y}", "case": case.key,
                    "fee_bp": round(case.fee * 10_000), "slip_bp": case.bp, "slip_pct_per_side": case.bp / 100,
                    "status": status, "months": min(left["months"], right["months"]),
                    "d_bp": d if d is not None else UNKNOWN,
                    "change_vs_control_bp": d - base if d is not None and base is not None else UNKNOWN,
                    "sign": pair_sign(d),
                })
            pairs.extend(items)
            grid = items[:len(api.GRID)]
            intervals = brackets(grid)
            complete_grid = sum(row["status"] == "OK" for row in grid)
            switches.append({
                "end": end, "horizon": kind, "pair": f"{x}/{y}", "months": expected_months,
                "complete_variants": sum(row["status"] == "OK" for row in items),
                "stop_variants": sum(row["status"] == "STOP" for row in items),
                "unknown_variants": sum(row["status"] == UNKNOWN for row in items),
                "complete_grid": complete_grid, "grid_denominator": len(api.GRID),
                "intervals_bp": " | ".join(f"{a}-{b}" for a, b in intervals) if intervals else
                    "NONE" if complete_grid == len(api.GRID) else UNKNOWN,
                "first_interval_bp": f"{intervals[0][0]}-{intervals[0][1]}" if intervals else
                    "NONE" if complete_grid == len(api.GRID) else UNKNOWN,
            })

        rows = [r for r in accounts if r["end"] == end]
        complete = [r for r in rows if r["status"] == "OK"]
        horizons[end] = {
            "horizon": kind, "months": expected_months,
            "completed": len(complete),
            "stop": sum(r["status"] == "STOP" for r in rows),
            "unknown": sum(r["status"] == UNKNOWN for r in rows),
            "rank_nav": ranks,
            "max_a_residual": max((r["a_residual"] for r in complete), default=None),
            "max_close_balance_relative": max((r["nav_balance_relative"] for r in complete), default=None),
            "max_carry_reconcile_relative": max(
                (r["carry_reconcile_relative"] for r in complete if r["carry_reconcile_relative"] != UNKNOWN),
                default=None,
            ),
            "max_control_opening_relative": max(
                (r["control_nav_relative"] for r in complete if r["case"] == api.CONTROL.key), default=None,
            ),
            "max_control_weight_absolute": max(
                (r["control_weight_absolute"] for r in complete if r["case"] == api.CONTROL.key), default=None,
            ),
        }

    status = "STOP" if any(r["status"] == "STOP" for r in accounts) else UNKNOWN if any(
        r["status"] != "OK" for r in accounts
    ) else "OK"
    summary = {
        "status": status, "cases_started": cases_started, "optimization_calls": 0,
        "horizons": horizons, "first_switches": switches, "events": events,
        "control_endpoint_relative_errors": control_errors,
        "execution": UNKNOWN, "continuous_cost_threshold": UNKNOWN,
    }
    return {"accounts": accounts, "pairs": pairs, "switches": switches, "control": control, "summary": summary}


def fmt(value, mult=1, digits=2):
    if value is None or value == UNKNOWN:
        return UNKNOWN
    return f"{value * mult:,.{digits}f}".replace(",", " ").replace(".", ",")


def proof(value):
    return f"{value:.2e}" if value is not None else UNKNOWN


def section(report):
    summary = report["summary"]
    rows = report["accounts"]
    pairs = {(r["end"], r["pair"], r["case"]): r for r in report["pairs"]}
    reference_end = "2021-12-31"
    sample_case = api.GRID[-1].key
    sample = next(r for r in rows if (r["end"], r["book"], r["case"]) == (reference_end, "H", sample_case))
    free = next(r for r in rows if (r["end"], r["book"], r["case"]) == (reference_end, "H", api.FREE.key))
    gap = free["nav"] - sample["nav"] if sample["status"] == free["status"] == "OK" else UNKNOWN
    base_h = next(r for r in rows if (r["end"], r["book"], r["case"]) == (reference_end, "H", api.CONTROL.key))
    base_e = next(r for r in rows if (r["end"], r["book"], r["case"]) == (reference_end, "E", api.CONTROL.key))
    intervals_by_pair = {(row["end"], row["pair"]): row["first_interval_bp"] for row in report["switches"]}
    strict_end = "2019-06-28"

    def as_price_percent(value):
        if value in ("NONE", UNKNOWN):
            return value
        return "-".join(fmt(int(bp), 0.01) for bp in value.split("-")) + "%"

    def average_turnover(row):
        return fmt(row["turnover_nav"], 100 / row["months"]) if row["status"] == "OK" else UNKNOWN

    lines = [
        "# Стоимость исполнения и порядок портфелей",
        "",
        "На каждом сигнале сохранены доли после затрат из R131. Комиссии и оборот пересчитаны от "
        "капитала до сделки по остаткам своей книги. Смещение цены в обе стороны составляет от "
        "0 до 100 б.п., то есть до 1% цены на покупку и на продажу. Комиссия 3 б.п. начисляется "
        "на покупку по повышенной цене и продажу по пониженной. Отдельно проверен вариант с нулевыми затратами",
        "",
        "Первый горизонт заканчивается 28.06.2019 до подстановок по положительным позициям. "
        "Второй заканчивается 31.12.2021 с продолжением FLAT. Неизвестное изменение положительной "
        "доли заменяется нулем, дальнейшие цели берутся из этого же сохраненного сценария. "
        "Во всех вариантах начальный капитал 100 000 USD, деньги имеют нулевую доходность, "
        "финального закрытия позиций нет",
        "",
        "D - натуральный логарифм отношения конечных капиталов первой и второй политик в паре, "
        "умноженный на 10 000. При модуле D до 0,0001 б.п. фиксируется ничья. Пересечение показано по "
        "двум строгим противоположным знакам на испытанных точках. Сетка устанавливает интервалы "
        "между наблюдениями. Точная стоимость смены лидера внутри интервала остается UNKNOWN",
    ]
    for end, horizon in summary["horizons"].items():
        lines.extend([
            "",
            f"## {end}, {horizon['months']} месяцев",
            "",
            f"Завершились {horizon['completed']} из 32 счетов. STOP {horizon['stop']}, UNKNOWN {horizon['unknown']}",
            "",
            "| Политика | NAV при нулевых затратах, USD | NAV при комиссии 3 б.п., USD | NAV при сдвиге 1%, USD | Комиссия при 1%, USD | Смещение при 1%, USD |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ])
        for book in feed.BOOKS:
            table = {r["case"]: r for r in rows if r["end"] == end and r["book"] == book}
            high = table[sample_case]
            lines.append(
                f"| {book} | {fmt(table[api.FREE.key]['nav'])} | {fmt(table[api.CONTROL.key]['nav'])} | "
                f"{fmt(high['nav'])} | {fmt(high['commission_usd'])} | {fmt(high['slippage_usd'])} |"
            )
        lines.extend([
            "",
            "| Пара | D без затрат, б.п. | D при 3 б.п., б.п. | D при 3 б.п. и 1% на сторону, б.п. | Первый интервал сдвига, б.п. |",
            "| --- | ---: | ---: | ---: | --- |",
        ])
        for row in report["switches"]:
            if row["end"] != end:
                continue
            name = row["pair"]
            values = [pairs[end, name, key]["d_bp"] for key in (api.FREE.key, api.CONTROL.key, sample_case)]
            interval = {"NONE": "Смены нет на сетке"}.get(row["first_interval_bp"], row["first_interval_bp"])
            lines.append(f"| {name} | {' | '.join(fmt(v) for v in values)} | {interval} |")

        free_rank = horizon["rank_nav"][api.FREE.key]
        fee_rank = horizon["rank_nav"][api.CONTROL.key]
        lines.extend([
            "",
            f"Порядок капиталов без расходов {' > '.join(free_rank) if isinstance(free_rank, list) else free_rank}. "
            f"Порядок при одной комиссии {' > '.join(fee_rank) if isinstance(fee_rank, list) else fee_rank}. "
            f"Максимальный остаток уравнения для A {proof(horizon['max_a_residual'])}",
        ])
    if summary["status"] == "OK":
        early_e = as_price_percent(intervals_by_pair[strict_end, "E/H"])
        late_e = as_price_percent(intervals_by_pair[reference_end, "E/H"])
        early_m = as_price_percent(intervals_by_pair[strict_end, "M/H"])
        late_m = pairs[reference_end, "M/H", sample_case]["d_bp"]
        b_behind_h = all(row["sign"] == "-" for row in report["pairs"] if row["pair"] == "B/H")
        if all(value not in ("NONE", UNKNOWN) for value in (early_e, late_e, early_m)):
            lines.extend([
                "",
                f"Равновзвешенный E обходит H при смещении в интервале {early_e} цены на сторону "
                f"до подстановок и в интервале {late_e} при продолжении FLAT. На 300 месяцах при одной "
                f"комиссии средний месячный оборот E равен {average_turnover(base_e)}% входящего "
                f"капитала против {average_turnover(base_h)}% у H, включая денежные месяцы. "
                "Разный оборот дает разную нагрузку при одном и том же смещении",
                "",
                f"Между H и M строгий знак меняется на первом горизонте при смещении в интервале {early_m}. "
                f"На втором горизонте D для M/H при 1% составляет {fmt(late_m)} б.п",
            ])
        if b_behind_h:
            lines.extend(["", "B уступает H на обеих границах при всех восьми настройках, включая нулевые расходы"])
    lines.extend([
        "",
        "## Почему сумма расходов отличается от потери конечного капитала",
        "",
        "Для фиксированной доли после расходов месячный множитель равен A × G, где G учитывает "
        "движение этой корзины и деньги. Изъятие NAV × (1 − A) уменьшает капитал в момент "
        "сделки. К концу пути за каждой такой суммой стоит множитель G своего месяца и всех "
        "следующих. Поэтому итоговая разница с вариантом без затрат равна перенесенной стоимости "
        "этих изъятий. При росте после списания она может превысить сумму прямых расходов",
        "",
        f"У H на 300 месяцах при смещении 1% прямые расходы составили {fmt(sample['cost_usd'])} USD, "
        f"снижение конечного капитала {fmt(gap)} USD. Перенос по месячным множителям дал "
        f"{fmt(sample['carried_cost_usd'])} USD. Входы из денег на {sample['entries']} сигналах "
        f"стоили в сумме {fmt(sample['entry_cost_usd'])} USD. Продажи при недопуске к акциям "
        f"на {sample['cash_exits']} сигналах стоили {fmt(sample['cash_exit_cost_usd'])} USD. "
        "Начальный вход идет от пустой книги, при недопуске весь прежний остаток выходит в деньги",
        "",
        "Темп рассчитан от конечного и начального NAV в степени 12/число месяцев. "
        "Просадка относится к месячным закрытиям с учетом начального капитала. Оборот в USD "
        "суммирует покупки и продажи по отметке, оборот в долях суммирует месячные обороты "
        "от своего NAV перед каждой сделкой. Темп, просадка, оборот, составляющие издержек и "
        "сдвиги D доступны для каждого варианта в таблицах. [Счета](accounts.csv), [пары](pairs.csv), [интервалы](switches.csv)",
        "",
        "Результат характеризует чувствительность условных траекторий с фиксированными целями. "
        "Фактические цены исполнения, доступность сделок заданного объема и подтверждающая выборка остаются UNKNOWN",
        "",
    ])
    return "\n".join(lines)


def write_results(destination, report):
    destination.mkdir(parents=True, exist_ok=False)
    for key in ("accounts", "pairs", "switches", "control"):
        rows = report[key]
        with (destination / f"{key}.csv").open("w", encoding="utf-8", newline="") as tab:
            writer = csv.DictWriter(tab, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (destination / "section.md").write_text(section(report), encoding="utf-8")
    (destination / "summary.json").write_text(
        json.dumps(report["summary"], ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )


def main(repo, destination, root):
    if destination.exists():
        raise FileExistsError("Каталог результатов уже существует")
    witness, baseline = reference(repo)
    with threadpool_limits(limits=1):
        output = make_report(*run_cases(root, witness, baseline))
    write_results(destination, output)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO NEW_OUTPUT R132_DATA")
    main(*(Path(value).resolve() for value in sys.argv[1:]))
