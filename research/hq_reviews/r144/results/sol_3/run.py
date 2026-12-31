"""Один проход по зафиксированным планам до июня 2019 года"""

import csv
import json
from math import fsum, isclose, log
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FEE, liquidity


EPS = 1e-10
ARMS = ("H", "B")
GROUP_FOR_FLAGS = {
    (True, True): "both",
    (True, False): "only_H",
    (False, True): "only_B",
    (False, False): "neither",
}
GROUPS = tuple(GROUP_FOR_FLAGS.values())
CASES = ((0, True), (50, True), (100, True), (100, False))
COUNTS = (270, 205)
STOP_REASONS = {
    "CHOICE", "OPENING_CASH", "POSITIONS", "ACCOUNT_BALANCE", "FUNDING_CHECK",
    "DUPLICATE_SIGNAL", "FEED_CONTRACT", "LOG_GAP", "COVERAGE", "PARTITION",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def close(x, y):
    return isclose(x, y, rel_tol=0.0, abs_tol=EPS)


def feasible(cash, share):
    fraction = cash["fraction"]
    return fraction is not None and fraction <= share


def verify_balance(row, arm, full, delayed):
    point = row["points"][arm]
    fee = FEE * (point["buys"] + point["sells"])
    closing_cash = point["A"] - fsum(point["x"])
    delayed_receipt = (1 - FEE) * row["e"]
    require(
        close(full["required"], (1 + FEE) * point["buys"])
        and close(full["proceeds"], (1 - FEE) * point["sells"])
        and close(point["A"], 1 - fee)
        and close(fsum((full["initial"], full["proceeds"], -full["required"])), closing_cash)
        and close(fsum((delayed["initial"], delayed["proceeds"], -delayed["required"])),
                  closing_cash - delayed_receipt),
        "ACCOUNT_BALANCE",
    )


def disclose(changes, to_b, queries, months):
    """Сохранить минимум пять опор в каждой различимой непустой группе"""
    def enough(groups):
        return all(sum(abs(changes[i]) > EPS for i in group) >= 5 for group in groups if group)

    atom = set(changes)
    rest = atom - to_b
    # Общая сборка также показывает направления переключений при достаточной опоре
    parts = [to_b, rest] if enough((to_b, rest)) else [atom]
    result = {}
    for key, ids in queries:
        if not ids:
            result[key] = (0.0, "STRUCTURAL_ZERO")
            continue
        refined = [piece for part in parts for piece in (part & ids, part - ids) if piece]
        if not enough(refined):
            result[key] = (None, "SUPPRESSED")
            continue
        parts = refined
        mean = fsum(changes[i] for i in sorted(ids)) / months
        result[key] = (round(10_000 * mean, 8), "OK")
    return result


def summarize(rows, counts=COUNTS):
    scope = dict(months=0, ready=0, mix_B=0, H_B=0, switches=0)
    sizes = dict.fromkeys(((case, group) for case in CASES for group in GROUPS), 0)
    masks = {key: set() for key in sizes}
    changes = {}
    to_b = set()
    seen = set()
    exit_counts = dict(with_exit=0, both_lost=0, switches_lost=0, H_lost=0, B_lost=0)

    for i, row in enumerate(rows):
        day = row["day"]
        require(day not in seen, "DUPLICATE_SIGNAL")
        seen.add(day)
        mix = row["choice"]["mix"]
        history = row["choice"]["H"]
        require(mix in ARMS and history in ARMS and (row["ready"] or mix == history == "H"), "CHOICE")
        differs = mix != history
        scope["months"] += 1
        scope["ready"] += bool(row["ready"])
        scope["mix_B"] += mix == "B"
        scope["H_B"] += history == "B"
        scope["switches"] += differs
        if differs:
            value = row["d"] if mix == "B" else -row["d"]
            require(close(value, log(row["g"][mix]) - log(row["g"][history])), "LOG_GAP")
            changes[i] = value
            if mix == "B":
                to_b.add(i)

        full = {arm: liquidity(row, arm, True) for arm in ARMS}
        delayed = {arm: liquidity(row, arm, False) for arm in ARMS}
        for arm in ARMS:
            verify_balance(row, arm, full[arm], delayed[arm])

        passes = {}
        for case in CASES:
            pct, allow_exit = case
            funding = full if allow_exit else delayed
            flags = tuple(feasible(funding[arm], pct / 100) for arm in ARMS)
            passes[case] = flags
            key = (case, GROUP_FOR_FLAGS[flags])
            sizes[key] += 1
            if differs:
                masks[key].add(i)

            # Сверка по кассовому остатку с исходными оборотами из points
            for arm, ok in zip(ARMS, flags, strict=True):
                point = row["points"][arm]
                sales = point["sells"] - (0.0 if allow_exit else row["e"])
                budget = fsum((1.0, -fsum(row["c"]), -row["e"], pct / 100 * (1 - FEE) * sales))
                excess = budget - (1 + FEE) * point["buys"]
                require(abs(excess) <= EPS or ok == (excess >= 0), "FUNDING_CHECK")

        all_full = passes[100, True]
        all_delayed = passes[100, False]
        lost = all(all_full) and not all(all_delayed)
        exit_counts["with_exit"] += row["e"] > 0
        exit_counts["both_lost"] += lost
        exit_counts["switches_lost"] += lost and differs
        for arm, before, after in zip(ARMS, all_full, all_delayed, strict=True):
            require(not after or before, "FUNDING_CHECK")
            exit_counts[f"{arm}_lost"] += before and not after

    months = scope["months"]
    require((months, scope["ready"]) == counts, "COVERAGE")
    require(len(changes) == scope["switches"], "PARTITION")
    for case in CASES:
        require(sum(sizes[case, group] for group in GROUPS) == months, "PARTITION")
        require(set().union(*(masks[case, group] for group in GROUPS)) == set(changes), "PARTITION")
        require(sum(len(masks[case, group]) for group in GROUPS) == len(changes), "PARTITION")

    # Сначала весь эффект и возможность выбора при обеих доступных структурах
    effect_keys = [(case, group) for group in GROUPS for case in CASES if case[1]]
    queries = [("total", set(changes)), *((key, masks[key]) for key in effect_keys)]
    visible = disclose(changes, to_b, queries, months)
    total_bp, total_status = visible["total"]
    table = []
    for case in CASES:
        for group in GROUPS:
            key = (case, group)
            value, status = visible.get(key, (None, "COUNTS_ONLY"))
            table.append(dict(available_pct=case[0], allow_exit=case[1], group=group, months=sizes[key],
                              switches=len(masks[key]), mean_log_bp=value, effect_status=status))
    return dict(
        status="OK", actual_settlement="UNKNOWN", scope=scope,
        total_effect=dict(mean_log_bp=total_bp, effect_status=total_status),
        groups=table, delayed_exit=exit_counts,
        checks=dict(balanced_plans=2 * months, reconciled_funding_cases=len(CASES) * 2 * months),
    )


def bp(value):
    return "скрыто" if value is None else f"{value:+.4f}".replace(".", ",")


def section(result):
    rows = {(r["available_pct"], r["allow_exit"], r["group"]): r for r in result["groups"]}
    full = result["scope"]["months"]
    switches = result["scope"]["switches"]
    value = result["total_effect"]["mean_log_bp"]
    effect = ("Общий разрыв скрыт из-за недостаточной опоры для публикации"
              if value is None else f"Их общий подписанный разрыв составил {bp(value)} лог. б.п. в месяц")
    lines = [
        "# Сколько переключений допускает касса Марковица",
        "",
        f"На {full} месячных переходах США с декабря 1996 по июнь 2019 сравнили две готовые "
        f"структуры Келли с одного состояния M. Смесь прогнозов и выбор по одному прогнозу H "
        f"разошлись на {switches} датах. "
        f"{effect}",
        "",
        "| Доступность чистых продаж | Обе | Только H | Только B | Ни одна | "
        "Переключения при обеих | Вклад дат с обеими, лог. б.п. |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for pct, allowed in CASES:
        categories = [rows[pct, allowed, group] for group in GROUPS]
        sizes = " | ".join(str(entry["months"]) for entry in categories)
        both = categories[0]
        label = f"{pct}%" if allowed else "100% без выручки от обязательного выхода"
        shown = bp(both["mean_log_bp"]) if allowed else "только счетчики"
        lines.append(f"| {label} | {sizes} | {both['switches']} | {shown} |")

    lines += [
        "",
        "Число переключений, при которых касса допускает выбор из двух действий, "
        f"равно {rows[0, True, 'both']['switches']} без выручки, "
        f"{rows[50, True, 'both']['switches']} при доступности половины и "
        f"{rows[100, True, 'both']['switches']} при полной доступности. "
        "Счетчик измеряет возможность выбрать, денежный эффект зависит от разрыва исходов этих действий",
        "",
        "| Доступность чистых продаж | Обе | Только H | Только B | Ни одна |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for pct, allowed in CASES:
        if allowed:
            cells = " | ".join(bp(rows[pct, allowed, group]["mean_log_bp"]) for group in GROUPS)
            lines.append(f"| {pct}% | {cells} |")
    lines += [
        "",
        f"Во второй таблице вклад каждой группы выражен в лог. б.п. за месяц с общим знаменателем {full}. "
        "Учитывали исходный выбор каждого прогноза. Совпадающие решения имеют нулевой вклад. "
        "Положительный вклад означает преимущество смеси на датах группы. "
        "Ячейки с недостаточной опорой для публикации суммы или восстановимой разности скрыты",
        "",
        "Пусть C = 1 − Σc − e означает кассу M до операции, U означает покупки, "
        "а V означает продажи в текущей корзине. При комиссии f = 0,0003 требуются "
        "R = (1 + f)U. Чистая выручка P = (1 − f)(V + e) включает обязательный выход, "
        "если она разрешена к использованию. Минимальная доля P равна нулю при R ≤ C. "
        "При положительной нехватке доля равна (R − C)/P, если выручка покрывает ее. "
        "Иначе покупка невозможна даже при всей разрешенной выручке",
        "",
        "Сальдо при полном расчете C + P − R равно A − Σx. При задержке обязательного выхода "
        "доступное сальдо меньше на (1 − f)e. Расходы обязательного выхода остаются в плане",
        "",
    ]
    delayed = result["delayed_exit"]
    lines += [
        f"Число дат с обязательным выходом составило {delayed['with_exit']}. При задержке его чистой "
        f"выручки, даже с полной доступностью прочих продаж, возможность двух действий теряется "
        f"на {delayed['both_lost']} датах. Число затронутых переключений равно {delayed['switches_lost']}",
        "",
        "Вымышленный пример в долях входящего капитала. При кассе 10%, покупках 30%, "
        "прочих продажах 10% и обязательном выходе на 15% нужно 30,009% капитала. "
        "Чистая выручка 24,9925% покрывает нехватку при доступности примерно 80,06% ее суммы. "
        "При задержке обязательного выхода 9,997% чистой выручки от прочих продаж уже недостаточно",
        "",
        "Это сравнение разовых планов на прежних состояниях M. Не меняли выбранное действие "
        "после проверки кассы. Фактическое зачисление, расходуемость и рыночное исполнение остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    with (out / "liquidity.csv").open("w", newline="", encoding="utf-8") as file:
        rows = result["groups"]
        table = csv.DictWriter(file, fieldnames=tuple(rows[0]))
        table.writeheader()
        table.writerows(rows)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r144 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            require(feed.FEE == FEE and feed.EPS == EPS and len(feed.DAYS) == COUNTS[0] + 1,
                    "FEED_CONTRACT")
            result = summarize(feed.walk(data))
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in STOP_REASONS else type(error).__name__
            stop = dict(status="STOP", reason=reason, actual_settlement="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(
                f"# STOP\n\nРасчет остановлен при проверке {reason}. Результат UNKNOWN\n", encoding="utf-8"
            )
            raise SystemExit(1) from None
    write(out, result)


if __name__ == "__main__":
    main()
