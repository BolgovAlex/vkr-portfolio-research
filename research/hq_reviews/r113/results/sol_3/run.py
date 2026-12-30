"""Повтор денежной сверки по опубликованным строкам трех счетов R113."""

import argparse
from collections import Counter, defaultdict
import csv
from decimal import Decimal
import gzip
from fractions import Fraction
from hashlib import file_digest
from itertools import groupby
import json
from pathlib import Path
import sys

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from money import MODELS, MONEY_FIELDS, check_step, integer, require, step_key

INPUT_REVISION = "3459660cb51494863ab2e47e34324144c61f16c9"
PREFIX = Path("research/hq_reviews/r113")
MANIFEST_HASH = "2a26a736c6cde5056f46f4a20220cf6257ad1a354c9733eeab4cb2722dada2ea"
FIRST = 72
LAST = 599
BLOCK_SIZE = 12
START_CASH = 100_000_000_000
SCENARIOS = ("dividends", "sales", "both")
DEFICIT_CASES = ("DIVIDENDS_ONLY", "SALES_ONLY", "BOTH_INDIVIDUALLY", "JOINT_EXCLUSION_ONLY", "NONE")
SCOPE = {
    "data": "SYNTHETIC_ONLY",
    "conditional_settlement": "NEXT",
    "real_execution_or_spendable_cash": "UNKNOWN",
    "market_execution": "STOP",
    "market_years_added": 0,
}


class InputMissing(ValueError):
    """Нет целой строки необходимого шага или позиции."""


def sha256(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def verify_inputs(repo):
    manifest = repo / PREFIX / "sol_3.sha256"
    require(sha256(manifest) == MANIFEST_HASH, "sol_3.sha256", "хеш описи изменился")
    declared = {name: digest for digest, name in (
        line.split() for line in manifest.read_text(encoding="utf-8").splitlines()
    )}
    inputs = {}
    files = ("sol_3-paths.txt", "shared/ledger.csv.gz", "shared/orders.csv.gz", "shared/status.json")
    for entry in files:
        relative = PREFIX / entry
        digest = sha256(repo / relative)
        require(digest == declared[str(relative)], relative, "хеш входа изменился")
        inputs[entry] = digest
    return {"revision": INPUT_REVISION, "manifest_sha256": MANIFEST_HASH, "sha256": inputs}


def index_records(ledger_rows, order_rows):
    accounts, orders = {}, defaultdict(list)
    for row in ledger_rows:
        key = step_key(row)
        require(FIRST <= key[2] <= LAST and key not in accounts, key, "вне сетки или повтор строки счета")
        accounts[key] = row
    for row in order_rows:
        key = step_key(row)
        require(FIRST <= key[2] <= LAST, key, "строка ордера вне сетки")
        orders[key].append(row)
    return accounts, orders


def cash_gaps(opening, reserve, dividends, sales):
    """Чувствительность к погашениям при фиксированном резерве этого шага."""
    require(0 <= reserve <= opening and min(dividends, sales) >= 0 and dividends + sales <= opening,
            "касса", "несогласованные суммы открытия")
    slack = opening - reserve
    removed = {"dividends": dividends, "sales": sales, "both": dividends + sales}
    slacks = {scenario: slack - amount for scenario, amount in removed.items()}
    deficits = {scenario: max(0, -value) for scenario, value in slacks.items()}
    if deficits["dividends"] and deficits["sales"]:
        case = "BOTH_INDIVIDUALLY"
    elif deficits["dividends"]:
        case = "DIVIDENDS_ONLY"
    elif deficits["sales"]:
        case = "SALES_ONLY"
    elif deficits["both"]:
        case = "JOINT_EXCLUSION_ONLY"
    else:
        case = "NONE"
    return {
        "slack_micro": slack,
        **{f"slack_without_{scenario}_micro": value for scenario, value in slacks.items()},
        **{f"deficit_without_{scenario}_micro": value for scenario, value in deficits.items()},
        "deficit_case": case,
    }


def order_detail(model, step, row, pending):
    key = row["key"]
    quantities = {name: int(row[name]) for name in ("active", "selected", "old", "sent", "filled", "after")}
    old, sent, fill, after = (quantities[name] for name in ("old", "sent", "filled", "after"))
    retry = None
    if sent < 0:
        retry = pending.pop(key, None)
        if fill == 0:
            pending[key] = step
            outcome = "SALE_REJECTED"
        else:
            outcome = "PARTIAL_POSITION_SALE" if after else "FULL_SALE"
    elif fill > 0:
        outcome = "BOUGHT"
    elif sent > 0:
        outcome = "BUY_REJECTED"
    else:
        outcome = "HELD"
    units = int(row["units"])
    dividend, sale = int(row["dividend"]), int(row["sale"])
    loss = max(0, -fill) * units
    extra = max(0, fill) * units
    outside = quantities["active"] == 0 and old > 0
    if not (dividend or sent < 0 or extra or outside):
        return None
    return {
        "model": model, "step": step, "key": key, **quantities, "outcome": outcome,
        "limit_cents": int(row["limit"]) if row["limit"] else None,
        "price_cents": int(row["price"]) if row["price"] else None,
        "retry_after_step": retry, "retry_delay_steps": step - retry if retry is not None else None,
        "inactive_held_at_open": int(outside), "unit_micro": units, "dividend_micro": dividend,
        "sales_micro": sale, "missed_if_after_micro": loss, "extra_if_after_micro": extra,
    }


def final_claims(model, order_rows):
    for order in order_rows:
        key = order["key"]
        for code, field in (("D", "dividend"), ("S", "sale")):
            amount = int(order[field])
            if amount > 0:
                yield {
                    "model": model, "key": key, "claim_id": f"{LAST}/{code}/{key}",
                    "kind": code, "origin_step": LAST, "amount_micro": amount,
                    "due_step": LAST + 1, "released_step": None, "status": "OPEN_AT_END",
                }


def track_exits(details):
    inactive = defaultdict(list)
    for row in details:
        if row["inactive_held_at_open"]:
            inactive[row["model"], row["key"]].append(row)
    for model, key in sorted(inactive, key=lambda pair: (MODELS.index(pair[0]), pair[1])):
        for _, seq in groupby(enumerate(inactive[model, key]), key=lambda item: item[1]["step"] - item[0]):
            rows = [row for _, row in seq]
            first, last = rows[0], rows[-1]
            if last["after"] == 0:
                status = "SOLD"
            elif last["step"] == LAST:
                status = "OPEN_AT_END"
            else:
                status = "ACTIVE_AGAIN"
            yield {
                "model": model, "key": key, "first_step": first["step"], "last_step": last["step"],
                "steps": len(rows), "old_at_start": first["old"], "remaining": last["after"], "status": status,
                "sale_attempts": sum(row["sent"] < 0 for row in rows),
                "sale_rejections": sum(row["outcome"] == "SALE_REJECTED" for row in rows),
                "resubmissions": sum(row["retry_after_step"] is not None for row in rows),
                "earned_micro": sum(row["dividend_micro"] for row in rows),
                "sales_micro": sum(row["sales_micro"] for row in rows),
            }


def rights_stats(rows):
    sells = [row for row in rows if row["sent"] < 0]
    filled = [row for row in sells if row["filled"] < 0]
    sent_again = [row for row in sells if row["retry_after_step"] is not None]
    inactive = [row for row in rows if row["inactive_held_at_open"]]
    return {
        "right_rows_positive": sum(row["dividend_micro"] > 0 for row in rows),
        "earned_micro": sum(row["dividend_micro"] for row in rows),
        "inactive_step_keys": len(inactive),
        "inactive_step_keys_with_rights": sum(row["dividend_micro"] > 0 for row in inactive),
        "inactive_earned_micro": sum(row["dividend_micro"] for row in inactive),
        "inactive_full_sales": sum(row["outcome"] == "FULL_SALE" for row in inactive),
        "inactive_partial_sales": sum(row["outcome"] == "PARTIAL_POSITION_SALE" for row in inactive),
        "inactive_rejections": sum(row["outcome"] == "SALE_REJECTED" for row in inactive),
        "sale_attempts": len(sells),
        "sale_rejections": len(sells) - len(filled),
        "full_sales": sum(row["outcome"] == "FULL_SALE" for row in filled),
        "partial_position_sales": sum(row["outcome"] == "PARTIAL_POSITION_SALE" for row in filled),
        "resubmissions": len(sent_again),
        "resubmissions_executed": sum(row["filled"] < 0 for row in sent_again),
        "resubmissions_delayed": sum(row["retry_delay_steps"] > 1 for row in sent_again),
        "resubmissions_inactive": sum(row["inactive_held_at_open"] for row in sent_again),
        "earned_on_sale_attempt_micro": sum(row["dividend_micro"] for row in sells),
        "earned_on_rejected_sale_micro": sum(row["dividend_micro"] for row in sells if row["filled"] == 0),
        "earned_on_executed_sale_micro": sum(row["dividend_micro"] for row in filled),
        "earned_on_full_sale_micro": sum(row["dividend_micro"] for row in filled if row["after"] == 0),
        "earned_on_partial_position_sale_micro": sum(row["dividend_micro"] for row in filled if row["after"] > 0),
        "missed_rows_if_after": sum(row["missed_if_after_micro"] > 0 for row in rows),
        "extra_rows_if_after": sum(row["extra_if_after_micro"] > 0 for row in rows),
        "missed_if_after_micro": sum(row["missed_if_after_micro"] for row in rows),
        "extra_if_after_micro": sum(row["extra_if_after_micro"] for row in rows),
        "extra_on_new_position_micro": sum(row["extra_if_after_micro"] for row in rows if row["old"] == 0),
    }


def by_issue(details):
    grouped = defaultdict(list)
    for row in details:
        grouped[row["model"], row["key"]].append(row)
    for model, key in sorted(grouped, key=lambda pair: (MODELS.index(pair[0]), pair[1])):
        yield {"model": model, "key": key, **rights_stats(grouped[model, key])}


def reconcile_chain_state(step, model, ledger, orders, previous_state):
    key = model, "1", step
    previous_row, previous_positions = previous_state
    previous_cash = START_CASH if previous_row is None else previous_row["cash"]
    old_rights = 0 if previous_row is None else previous_row["earned"]
    old_sales = 0 if previous_row is None else previous_row["sales"]
    opening = integer(ledger, "opening", key)
    require(opening == previous_cash + old_rights + old_sales, key, "не сходится зачисление на открытии")
    old_positions = {
        row["key"]: (int(row["old"]), int(row["mark"])) for row in orders if int(row["old"]) > 0
    }
    missing = previous_positions.keys() - {row["key"] for row in orders}
    if missing:
        raise InputMissing(f"{key} - отсутствует строка прежней позиции {min(missing)}")
    require(old_positions == previous_positions, key, "не сходятся остаток или отметка при переносе")
    if previous_row is not None:
        require(integer(ledger, "nav", key) == previous_row["nav_after"], key, "не сходится перенос NAV")
    new_positions = {
        row["key"]: (int(row["after"]), int(row["close"])) for row in orders if int(row["after"]) > 0
    }
    return previous_cash, old_rights, old_sales, new_positions


def analyze(ledger_rows, order_rows):
    accounts, orders = index_records(ledger_rows, order_rows)
    tables = {"money": [], "steps": [], "claims": [], "end_claims": [], "rights_detail": []}
    pending_counts = {}
    for model in MODELS:
        previous_money, positions = None, {}
        pending, cash_steps = {}, []
        for step in range(FIRST, LAST + 1):
            key = model, "1", step
            if key not in accounts or key not in orders:
                raise InputMissing(f"{key} - нет строки счета или среза выпусков")
            ledger = accounts[key]
            order_rows = sorted(orders[key], key=lambda row: row.get("key") or "")
            money = dict(zip(MONEY_FIELDS, check_step(ledger, order_rows), strict=True))
            require(sum(r["selected"] == "1" for r in order_rows) == 8,
                    key, "неполный или расширенный выделенный состав")
            prev_cash, rights, sales, positions = reconcile_chain_state(
                step, model, ledger, order_rows, (previous_money, positions),
            )
            previous_money = money
            opening, reserve = (integer(ledger, field, key) for field in ("opening", "reserve"))
            gaps = cash_gaps(opening, reserve, rights, sales)
            identifiers = {"model": model, "step": step}
            tables["money"].append({**identifiers, **money})
            cash_steps.append({
                **identifiers, "block": (step - FIRST) // BLOCK_SIZE, "action": ledger["action"],
                "gate": ledger["gate"], "opening_micro": opening, "reserve_micro": reserve,
                "paid_micro": money["paid"], "closing_cash_micro": money["cash"],
                "nav_before_micro": integer(ledger, "nav", key), "nav_after_micro": money["nav_after"],
                "gross_micro": integer(ledger, "gross", key), "previous_cash_micro": prev_cash, "released_dividends_micro": rights, "released_sales_micro": sales,
                "new_dividends_micro": money["earned"], "new_sales_micro": money["sales"], **gaps,
            })
            for order in order_rows:
                detail = order_detail(model, step, order, pending)
                if detail is not None:
                    tables["rights_detail"].append(detail)
            if step == LAST:
                tables["end_claims"].extend(final_claims(model, order_rows))
        tables["steps"].extend(cash_steps)
        pending_counts[model] = len(pending)
        tables["claims"].append({
            "model": model, "steps": len(cash_steps),
            "dividends_micro": sum(row["new_dividends_micro"] for row in cash_steps),
            "sales_micro": sum(row["new_sales_micro"] for row in cash_steps),
            "released_dividends_micro": sum(row["released_dividends_micro"] for row in cash_steps),
            "released_sales_micro": sum(row["released_sales_micro"] for row in cash_steps),
            "end_dividends_micro": previous_money["earned"], "end_sales_micro": previous_money["sales"],
            "end_cash_micro": previous_money["cash"], "end_claims_micro": previous_money["claims"],
        })
    tables["exit_episodes"] = list(track_exits(tables["rights_detail"]))
    tables["rights_by_issue"] = list(by_issue(tables["rights_detail"]))
    return tables, pending_counts


def deficit_totals(rows):
    cases = Counter(row["deficit_case"] for row in rows)
    stats = {
        "steps": len(rows), "positive_reserve_steps": sum(row["reserve_micro"] > 0 for row in rows),
        **{f"case_{case.lower()}": cases[case] for case in DEFICIT_CASES},
    }
    for scenario in SCENARIOS:
        field = f"deficit_without_{scenario}_micro"
        affected = [row for row in rows if row[field] > 0]
        worst = max(affected, key=lambda row: row[field], default=None)
        stats.update({
            f"{scenario}_steps": len(affected),
            f"{scenario}_sum_micro": sum(row[field] for row in affected),
            f"{scenario}_max_micro": worst[field] if worst else 0,
            f"{scenario}_max_step": worst["step"] if worst else None,
            f"{scenario}_first_step": min(row["step"] for row in affected) if affected else None,
        })
    return stats


def block_rows(steps):
    for (model, block), iterator in groupby(steps, key=lambda row: (row["model"], row["block"])):
        rows = list(iterator)
        first, last = rows[0], rows[-1]
        opening_nav, closing_nav = first["nav_before_micro"], last["nav_after_micro"]
        nav_sum = sum(row["nav_before_micro"] for row in rows)
        gross = sum(row["gross_micro"] for row in rows)
        loss = Fraction(opening_nav - closing_nav, opening_nav) if opening_nav else None
        turnover = Fraction(gross * len(rows), nav_sum) if nav_sum else None
        yield {
            "model": model, "block": block, "first_step": first["step"], "last_step": last["step"],
            "opening_nav_micro": opening_nav, "closing_nav_micro": closing_nav,
            "opening_nav_sum_micro": nav_sum, "gross_micro": gross,
            "loss_ratio": float(loss) if loss is not None else None,
            "loss_reason": None if opening_nav else "ZERO_INITIAL_NAV",
            "turnover_ratio": float(turnover) if turnover is not None else None,
            "turnover_reason": None if nav_sum else "ZERO_MEAN_NAV",
            **deficit_totals(rows),
        }


def summarize(tables, pending_counts, published_status, inputs):
    steps, details = tables["steps"], tables["rights_detail"]
    observed_gates, model_results = {}, {}
    for model in MODELS:
        model_steps = [row for row in steps if row["model"] == model]
        model_details = [row for row in details if row["model"] == model]
        model_blocks = [row for row in tables["blocks"] if row["model"] == model]
        observed_gates[model] = dict(sorted(Counter(row["gate"] for row in model_steps).items()))
        cash = deficit_totals(model_steps)
        claims = next(row for row in tables["claims"] if row["model"] == model)
        rights = rights_stats(model_details)
        require(rights["earned_micro"] == claims["dividends_micro"], model, "не сходится детализация прав")
        for code, field, subtotal in (("D", "end_dividends_micro", "dividends_micro"),
                                      ("S", "end_sales_micro", "sales_micro")):
            amount = sum(
                row["amount_micro"] for row in tables["end_claims"] if row["model"] == model and row["kind"] == code
            )
            require(amount == claims[field], model, "не сходится детализация конечных требований")
            require(claims[subtotal] == claims[f"released_{subtotal}"] + amount,
                    model, "не сходится итог погашения требований")
        require(claims["end_claims_micro"] == claims["end_dividends_micro"] + claims["end_sales_micro"],
                model, "не сходится конечная сумма требований")
        model_results[model] = {
            "cash": cash, "rights": rights, "claims": claims, "unresolved_sale_rejections_at_end": pending_counts[model],
            "blocks_with_combined_deficit": sum(row["both_steps"] > 0 for row in model_blocks),
            "worst_block_by_sum": max(model_blocks, key=lambda row: row["both_sum_micro"]),
        }
    require(not published_status["stopped"] and published_status["gates"] == observed_gates,
            "status.json", "не сходятся опубликованные допуски или технические остановки")
    total_rights = rights_stats(details)
    max_gap = max(steps, key=lambda row: row["deficit_without_both_micro"])
    example_episode = max(tables["exit_episodes"], key=lambda row: (row["sale_rejections"], row["earned_micro"]))
    exit_rows = [
        row for row in details
        if row["model"] == example_episode["model"] and row["key"] == example_episode["key"]
        and example_episode["first_step"] <= row["step"] <= example_episode["last_step"]
    ]
    full_sale = max(
        (row for row in details if row["outcome"] == "FULL_SALE" and row["step"] < LAST),
        key=lambda row: row["dividend_micro"],
    )
    return {
        "status": "OK", "scope": SCOPE, "runtime": "CPython 3.13", "inputs": inputs,
        "units": {"money": "micro_USD", "prices": "cents", "positions": "shares", "time": "TEST_step"},
        "steps": len(steps), "rollovers": len(steps) - len(MODELS),
        "blocks_per_model": len(tables["blocks"]) // len(MODELS),
        "stop_actions": sum(row["action"] == "STOP" for row in steps),
        "gates": observed_gates, "by_model": model_results,
        "cash": deficit_totals(steps), "rights": total_rights,
        "exit_episodes": len(tables["exit_episodes"]),
        "remaining_claim_rows": len(tables["end_claims"]),
        "examples": {
            "maximum_combined_deficit": max_gap,
            "inactive_exit": {"episode": example_episode, "rows": exit_rows},
            "full_sale_with_right": full_sale,
        },
    }


def count_label(number):
    return f"{number:,}".replace(",", " ")


def usd(micro, places=2):
    return f"{Decimal(micro) / 1_000_000:,.{places}f}".replace(",", " ").replace(".", ",")


def cash_line(model, stats):
    return (
        f"| {model} | {stats['positive_reserve_steps']} | {stats['sales_steps']} | {stats['dividends_steps']} | "
        f"{stats['both_steps']} | {stats['case_joint_exclusion_only']} | {usd(stats['both_sum_micro'])} | "
        f"{usd(stats['both_max_micro'])} |"
    )


def build_section(summary):
    cash, rights = summary["cash"], summary["rights"]
    max_gap = summary["examples"]["maximum_combined_deficit"]
    episode = summary["examples"]["inactive_exit"]["episode"]
    sales = summary["examples"]["inactive_exit"]["rows"]
    right_step = next(row for row in sales if row["dividend_micro"] > 0)
    final = sales[-1]
    full = summary["examples"]["full_sale_with_right"]
    models = summary["by_model"]
    cash_grid = "\n".join(cash_line(model, item["cash"]) for model, item in models.items())
    closing_grid = "\n".join(
        f"| {model} | {usd(item['claims']['end_cash_micro'], 6)} | "
        f"{usd(item['claims']['end_dividends_micro'], 6)} | {usd(item['claims']['end_sales_micro'], 6)} |"
        for model, item in models.items()
    )
    return rf"""## Начисление прав, погашение требований и доступный резерв

Проверка охватывает {count_label(summary['steps'])} решения трех счетов и {count_label(summary['rollovers'])} перенос с шага на шаг. Покупки списываются по цене исполнения с комиссией, продажи образуют требование за вычетом комиссии. Новое право равно $q_{{t,i}}u_{{t,i}}$, где $q_{{t,i}}$ - целое количество на входе, $u_{{t,i}}$ - ставка на акцию. На закрытии стоимость равна свободной кассе плюс требования и стоимость позиций по отметкам закрытия. Перед следующим сигналом в свободную кассу переходят оба вида требований прошлого шага [Денежная сверка](money.csv), [перенос по шагам](steps.csv)

В статической проверке резерв $R_t$ равен сумме по фактически выпущенным покупкам по лимиту с комиссией. Диагностика исключает из открывающей кассы $O_t$ сумму $X$ погашенных продаж, дивидендов или обоих источников. Дефицит равен $\max(0,R_t-O_t+X)$. Равенство допустимо. Каждая проба использует свои записанные заявки и прежний размер резерва

| Счет | Шаги с резервом из 528 | Дефицит без продаж | Дефицит без дивидендов | Дефицит без обоих | Только при совместном исключении | Сумма дефицитов без обоих, USD | Максимум без обоих, USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{cash_grid}

Из {cash['both_steps']} шагов с дефицитом при совместном исключении на {cash['sales_steps']} уже достаточно задержки прошлых продаж. При исключении только дивидендов кассы хватает на всех шагах. Еще на {cash['case_joint_exclusion_only']} шагах H дефицит возникает только при совместном исключении. Наибольший разрыв {usd(max_gap['deficit_without_both_micro'], 6)} USD на шаге {max_gap['step']} счета {max_gap['model']}. Погашенные продажи на этом открытии составили {usd(max_gap['released_sales_micro'], 6)} USD, права {usd(max_gap['released_dividends_micro'], 6)} USD, исходный запас {usd(max_gap['slack_micro'], 6)} USD. Суммы в таблице складывают отдельные проверки резерва. По 44 блокам каждого счета отдельно приведены число шагов, сумма и максимальный дефицит по каждому исключению [Разложение по блокам](blocks.csv)

На последнем шаге 599 в остатке числятся {summary['remaining_claim_rows']} отдельных требований с модельным сроком 600 за пределами наблюдаемой последовательности. Таблица сохраняет разные суммы для свободной кассы и открытых требований [Конечные требования по выпускам](end_claims.csv)

| Счет | Свободная касса, USD | Открытые дивиденды, USD | Чистая выручка к расчету, USD |
| --- | ---: | ---: | ---: |
{closing_grid}

У прежних позиций с состоявшейся продажей в тот же шаг начислено {usd(rights['earned_on_executed_sale_micro'])} USD, в том числе {usd(rights['earned_on_full_sale_micro'])} USD при полном выходе. Подстановка конечного количества занизила бы начисления на {count_label(rights['missed_rows_if_after'])} строках на {usd(rights['missed_if_after_micro'])} USD и завысила на {count_label(rights['extra_rows_if_after'])} строках на {usd(rights['extra_if_after_micro'])} USD. Например, на шаге {full['step']} у счета {full['model']} проданы все {count_label(full['old'])} акций {full['key']}. Начисление {usd(full['dividend_micro'])} USD рассчитано по прежнему количеству, после сделки остаток равен нулю. Это право и {usd(full['sales_micro'], 6)} USD чистой выручки поступают перед подачей следующего шага [Права и продажи по выпускам](rights_by_issue.csv)

На {rights['inactive_step_keys']} шагах по выпускам зарегистрирован остаток вне активного списка. Это {summary['exit_episodes']} последовательностей удержания. Из них {rights['inactive_full_sales']} завершились полной продажей, {rights['inactive_rejections']} связаны с отказами. В случае {episode['key']} у {episode['model']} одна акция осталась после двух отказов на шагах {sales[0]['step']} и {sales[1]['step']}. На втором отказе начислено {usd(right_step['dividend_micro'])} USD по входящему остатку, чистой выручки в этот шаг нет. Третья подача на шаге {final['step']} исполнена по {final['price_cents']} центов при лимите {final['limit_cents']}, остаток равен нулю. Право с шага {right_step['step']} погашено перед третьей подачей, чистая выручка {usd(final['sales_micro'], 6)} USD доступна на шаге {final['step'] + 1}. По трем счетам было {rights['resubmissions']} повторных подач по удержанному выпуску после отказа, из них {rights['resubmissions_executed']} исполнены [Последовательности выходов](exit_episodes.csv), [строки заявок и прав](rights_detail.csv)

Все суммы и сроки относятся к трем записанным цепочкам на одной искусственной ленте TEST. Проверка удерживает записанные решения фиксированными. Реальное зачисление, возможность расходовать деньги и исполнение на бирже остаются UNKNOWN
"""


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    try:
        inputs = verify_inputs(args.repo)
        shared = args.repo / PREFIX / "shared"
        published_status = json.loads((shared / "status.json").read_text(encoding="utf-8"))
        with gzip.open(shared / "ledger.csv.gz", "rt", encoding="utf-8", newline="") as ledger:
            with gzip.open(shared / "orders.csv.gz", "rt", encoding="utf-8", newline="") as orders:
                tables, pending = analyze(csv.DictReader(ledger), csv.DictReader(orders))
        tables["blocks"] = list(block_rows(tables["steps"]))
        summary = summarize(tables, pending, published_status, inputs)
        section = build_section(summary)
    except (OSError, EOFError, ValueError, csv.Error) as error:
        status = "UNKNOWN" if isinstance(error, (FileNotFoundError, InputMissing)) else "STOP"
        if isinstance(error, OSError):
            reason = "вход недоступен" if status == "UNKNOWN" else "ошибка чтения входа"
        else:
            reason = str(error)
        write_json(args.output / "summary.json", {
            "status": status, "reason": reason, "scope": SCOPE, "input_revision": INPUT_REVISION,
        })
        (args.output / "section.md").write_text(f"{status} - {reason}\n", encoding="utf-8")
        print(f"{status} - {reason}", file=sys.stderr)
        return 2
    for name, rows in tables.items():
        write_csv(args.output / f"{name}.csv", rows)
    (args.output / "section.md").write_text(section, encoding="utf-8")
    write_json(args.output / "summary.json", summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
