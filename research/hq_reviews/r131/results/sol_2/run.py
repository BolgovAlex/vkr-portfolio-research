"""Сводки счета E без строк отдельных бумаг"""

import csv
import json
import math
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r131.results.sol_2.api import advance, align
from r131.results.sol_2.driver import INITIAL_NAV, feed, path


BASE = "a595a26b4b1df5003d403a112b1b73b924860bb2"
TASK = Path("research/hq_reviews/r131")
TYPES = ("ALL", "CASH", "FIRST_ENTRY", "RETURN_AFTER_CASH", "REBALANCE")


def metrics(rows):
    months = len(rows)
    last_nav = rows[-1]["after"]["nav"] if rows else INITIAL_NAV
    peak = INITIAL_NAV
    peak_day = feed.FIRST
    low = {"depth": 0.0, "peak": None, "trough": None}
    right_edges = Counter(row["end"][:4] for row in rows)
    for row in rows:
        day, value = row["end"], row["after"]["nav"]
        if value > peak:
            peak, peak_day = value, day
        drop = 1 - value / peak
        if drop > low["depth"]:
            low = {"depth": drop, "peak": peak_day, "trough": day}
    return {
        "months": months, "last_end": rows[-1]["end"] if rows else None,
        "full_calendar_years": [year for year, count in sorted(right_edges.items()) if count == 12],
        "cash_months": sum(not row["ready"] for row in rows), "nav_usd": last_nav,
        "cagr": math.expm1(math.log(last_nav / INITIAL_NAV) * 12 / months) if months else None,
        "max_drawdown": low if months else None,
    }


def amounts(scope, kind, rows):
    n = len(rows)
    errors = [row["decision"]["turnover_from_targets"] - row["after"]["turnover"] for row in rows]
    error_signs = Counter("higher" if diff > 1e-12 else "lower" if diff < -1e-12 else "equal" for diff in errors)
    missing = [row["after"]["missing_weight"] for row in rows if row["missing"]]
    pooled_missing = math.fsum(missing) if kind == "ALL" and len(missing) > 1 else None
    return {
        "scope": scope, "group": kind, "months": n,
        "exit_months": sum(bool(row["decision"]["exits"]) for row in rows),
        "exits": sum(len(row["decision"]["exits"]) for row in rows),
        "missing_months": len(missing), "substituted_weights_sum": pooled_missing,
        "substituted_positions": sum(len(row["missing"]) for row in rows),
        "turnover_sum": math.fsum(row["after"]["turnover"] for row in rows),
        "turnover_from_targets_sum": math.fsum(row["decision"]["turnover_from_targets"] for row in rows),
        "turnover_error_mean_bps": 10_000 * math.fsum(errors) / n if n else None,
        "turnover_error_mae_bps": 10_000 * math.fsum(map(abs, errors)) / n if n else None,
        "turnover_error_higher_months": error_signs["higher"], "turnover_error_lower_months": error_signs["lower"],
        "turnover_error_equal_months": error_signs["equal"],
        **{
            key: math.fsum(row["ledger"][key] for row in rows)
            for key in ("buy_usd", "sell_usd", "exit_usd", "fee_usd", "valuation_pnl_usd")
        },
        "max_balance_error_usd": max((row["ledger"]["max_balance_error_usd"] for row in rows), default=None),
    }


def month_counts(rows):
    by_day = {row["day"]: row for row in rows}
    for day, end in zip(feed.DAYS, feed.CALENDAR[1:], strict=True):
        row = by_day.get(day)
        if row is None:
            yield dict(day=day, end=end, status="NOT_REACHED", strict="UNKNOWN", reason="DEPENDENT_STOP",
                       ready=None, group=None, target_count=None, exit_count=None,
                       missing_positive_count=None, missing_leaving_count=None)
            continue
        plan = row["decision"]
        close = row["after"]
        flags = [row["missing_leaving"].get(key) for key in row["missing"]] if close is not None else []
        leaving_count = sum(flags) if close is not None and all(type(flag) is bool for flag in flags) else None
        yield dict(
            day=day, end=end, status=row["status"], strict=row["strict"], reason=row["reason"], ready=row["ready"],
            group=plan["type"] if plan is not None else None,
            target_count=len(plan["targets"]) if plan is not None else None,
            exit_count=len(plan["exits"]) if plan is not None else None,
            missing_positive_count=len(row["missing"]) if close is not None else None,
            missing_leaving_count=leaving_count,
        )


def analyze(rows):
    full = [row for row in rows if row["after"] is not None]
    strict = [row for row in full if row["status"] == "STRICT"]
    stop = next((row for row in rows if row["status"] == "STOP"), None)
    first = next((row["first_unknown"] for row in rows if row["first_unknown"] is not None), None)
    aggregate = [
        amounts(scope, kind, [row for row in sample if kind == "ALL" or row["decision"]["type"] == kind])
        for scope, sample in (("STRICT", strict), ("FLAT", full)) for kind in TYPES
    ]
    trades = {row["group"]: row for row in aggregate if row["scope"] == "FLAT"}
    for scope in ("STRICT", "FLAT"):
        groups = [row for row in aggregate if row["scope"] == scope]
        small = any(row["months"] == 1 and row["group"] not in ("ALL", "FIRST_ENTRY") for row in groups)
        for row in groups:
            if row["group"] != "ALL":
                # Сумма результата оценки публикуется только по всему срезу
                row["valuation_pnl_usd"] = row["max_balance_error_usd"] = None
            if (small and row["group"] not in ("ALL", "FIRST_ENTRY")) or (
                row["group"] == "ALL" and row["months"] == 1
            ):
                for key in ("buy_usd", "sell_usd", "exit_usd", "fee_usd", "turnover_sum",
                            "turnover_from_targets_sum", "turnover_error_mean_bps", "turnover_error_mae_bps",
                            "valuation_pnl_usd", "max_balance_error_usd"):
                    row[key] = None
    return {
        "status": "STOP" if stop else "OK_CONDITIONAL",
        "expected_months": len(feed.DAYS), "ready_months": sum(row["ready"] is True for row in full),
        "strict": metrics(strict) | {"status": "UNKNOWN" if first else "STOP" if stop else "OK"},
        "flat": metrics(full) | {"status": "STOP" if stop else "SCENARIO"},
        "first_unknown": {key: first[key] for key in ("day", "end", "reason", "count")} if first else None,
        "stop": ({key: stop[key] for key in ("day", "end", "reason", "error_type")} if stop else None),
        "money": trades, "historical_availability": "UNKNOWN", "execution": "STOP",
    }, aggregate


def _csv(pathname, rows):
    rows = list(rows)
    with pathname.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _fmt(number):
    if number is None:
        return "UNKNOWN"
    return f"{number:,.2f}".replace(",", " ").replace(".", ",")


def _percent(number):
    return "UNKNOWN" if number is None else _fmt(100 * number) + "%"


def synthetic_example():
    job = {"keys": ("TEST_NEW", "TEST_SAME"), "links": {"TEST_NEW": "TEST_OLD"}}
    positions = {"TEST_OLD": 0.1, "TEST_SAME": 0.2, "TEST_GONE": 0.1}
    _, exit_weight = align(job, positions)
    result = advance(job, INITIAL_NAV, positions, (0.05, 0.0), (0.2, None))
    return {"exit_weight": exit_weight, "turnover": result["turnover"], "fee_usd": INITIAL_NAV * result["fee"],
            "end_cash_usd": result["cash"], "end_nav_usd": result["nav"]}


def section(result):
    strict, flat, first = result["strict"], result["flat"], result["first_unknown"]
    money = result["money"]
    sample = result["synthetic_example"]
    narrative_break = (
        f'Первый пропуск положительной доли приходится на переход {first["day"]} - {first["end"]}, '
        f'пропущенных исходов {first["count"]}. Точная доля на этой дате показывается в локальном запросе'
        if first else "До конца успешно оцененной части пропусков у положительных долей нет"
    )
    lines = ["| Ряд E | Месяцы | Полные календарные годы | Конечный NAV, USD | CAGR | Максимальная просадка |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for name, row in (("Строгий префикс", strict), ("Продолжение FLAT", flat)):
        drawdown = row["max_drawdown"]
        lines.append(
            f'| {name} | {row["months"]} | {len(row["full_calendar_years"])} | {_fmt(row["nav_usd"])} | '
            f'{_percent(row["cagr"])} | {_percent(drawdown["depth"] if drawdown else None)} |'
        )
    all_rows, cash_rows, entry_rows, returned = (money[key] for key in ("ALL", "CASH", "FIRST_ENTRY", "RETURN_AFTER_CASH"))
    balance_error = all_rows["max_balance_error_usd"]
    balance = "UNKNOWN" if balance_error is None else format(balance_error, ".2e")
    effects = ["| Группа FLAT | Месяцы | Покупки, USD | Продажи, USD | Выходы без связи, USD | Комиссия, USD |",
               "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for key, name in (("FIRST_ENTRY", "Первый вход"), ("CASH", "Месяцы в деньгах"),
                      ("RETURN_AFTER_CASH", "Возвраты после денег"), ("REBALANCE", "Обычные пересмотры"), ("ALL", "Всего")):
        row = money[key]
        effects.append(
            f'| {name} | {row["months"]} | {_fmt(row["buy_usd"])} | {_fmt(row["sell_usd"])} | '
            f'{_fmt(row["exit_usd"])} | {_fmt(row["fee_usd"])} |'
        )
    return f"""# Непрерывный условный счет равных долей E

Счет начинает с 100 000 USD на сигнале 31.12.1996. Каждая цель определяется от своих прежних дрейфовавших долей и выходов. При недопуске остаток акций целиком переходит в деньги по условной оценке конца прошлого месяца. Комиссия 3 б.п. списывается однократно с полного оборота. Конечная ликвидация отсутствует

{narrative_break}. С этого перехода FLAT переносит капитал и доли дальше, принимая за ноль изменение только неизвестной части портфеля с положительным весом

{chr(10).join(lines)}

Полные годы считаются по правым краям. CAGR получен из отношения конечного NAV к начальному со степенью 12/n при n завершенных месяцах. Просадка измерена от предшествующего максимума месячного NAV с учетом начального капитала. У строгого префикса и FLAT разные горизонты. Сценарный прирост после строгого префикса включает известные изменения оставшихся месяцев

{chr(10).join(effects)}

В {cash_rows["exit_months"]} из {cash_rows["months"]} денежных месяцев закрыто {cash_rows["exits"]} прежних позиций. Выручка по условной оценке составила {_fmt(cash_rows["exit_usd"])} USD до комиссии {_fmt(cash_rows["fee_usd"])} USD. Первый вход составил {_fmt(entry_rows["buy_usd"])} USD. Число возвратов после месяцев в деньгах - {returned["months"]}. Денежная сверка сопоставляет кассу после покупки и продажи, остаток акций и изменение NAV через комиссию и результат оценки. Максимальный модуль невязки по пяти тождествам составляет {balance} USD

Подстановка целей предыдущего сигнала, измеренных от его капитала до затрат, вместо дрейфовавших долей дала среднюю знаковую ошибку оборота {_fmt(all_rows["turnover_error_mean_bps"])} б.п. входящего NAV за месяц и среднюю абсолютную ошибку {_fmt(all_rows["turnover_error_mae_bps"])} б.п. Оборот увеличился в {all_rows["turnover_error_higher_months"]} месяцах и уменьшился в {all_rows["turnover_error_lower_months"]}. Сумма весов подстановок по {all_rows["missing_months"]} месяцам - {_percent(all_rows["substituted_weights_sum"])}, знаменатель каждого слагаемого - капитал в начале его месяца

На искусственном переходе старые доли 10%, 20% и 10%. Первую связывает переименование, две другие выходят, включая старую бумагу с тем же именем. При новой цели 5% и изменении +20% полный выход составляет {_percent(sample["exit_weight"])}, оборот {_percent(sample["turnover"])}, комиссия {_fmt(sample["fee_usd"])} USD, касса {_fmt(sample["end_cash_usd"])} USD и конечный NAV {_fmt(sample["end_nav_usd"])} USD

Капитал условный, до первого пропуска используется исход месяца, после - сценарий FLAT. Историческая доступность версий, реализуемость выхода и деньги для подачи остаются UNKNOWN. Фактическое исполнение имеет статус STOP. Этот расчет дает контроль по сменному составу индекса и месячным закрытиям. Для годового риска, целых акций и широкого рынка требуется отдельное подтверждение
"""


def main(repo, output, private):
    rows = list(path(private))
    result, aggregate = analyze(rows)
    result["base"] = BASE
    result["synthetic_example"] = synthetic_example()
    result["input_manifest_sha256"] = sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    output.mkdir(parents=True, exist_ok=False)
    _csv(output / "months.csv", month_counts(rows))
    _csv(output / "money.csv", aggregate)
    (output / "summary.json").write_text(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True,
                                                     allow_nan=False) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(result), encoding="utf-8")
    return result["status"]


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python -I -B run.py REPO OUTPUT R131_DATA")
    try:
        result = main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
    except (ValueError, OSError, ArithmeticError):
        raise SystemExit("STOP - сбой выпуска сводки R131") from None
    print(result)
