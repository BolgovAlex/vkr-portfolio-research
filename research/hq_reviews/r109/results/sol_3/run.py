"""Повтор расчета Сол 3 из двух закрепленных таблиц R109."""

import argparse
import csv
from decimal import Decimal
import gzip
from hashlib import file_digest
from io import TextIOWrapper
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from settlement import (
    CASES, CLAIM_FIELDS, EFFECT_FIELDS, SCENARIOS, EvidenceError, analyze, require,
)

INPUT_REVISION = "d042b073f8d306273fe76b5fc277120c8381c998"
PREFIX = Path("research/hq_reviews/r109")
MANIFEST_HASH = "31e8bdf6e055d7c1fe616229a3f718709dc0c702a246cc511da0cf04809bac3f"
SCOPE = {
    "data": "SYNTHETIC_ONLY",
    "market_cash_and_settlement": "UNKNOWN",
    "market_orders": "STOP",
    "market_years_added": 0,
    "availability_phase": "OPEN_BEFORE_ORDERS",
    "last_step": 599,
}
CASH_FIELDS = (
    "model", "budget", "step", "opening", "reserve", "paid", "previous_cash_micro",
    "released_dividends_micro", "released_sales_micro", "slack_micro",
    "slack_without_dividends_micro", "slack_without_sales_micro", "slack_without_both_micro",
    "deficit_dividends_micro", "deficit_sales_micro", "deficit_both_micro", "both_only",
)


def sha256(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def verify_inputs(repo):
    manifest = repo / PREFIX / "sol_3.sha256"
    require(sha256(manifest) == MANIFEST_HASH, "sol_3.sha256", "хеш описи изменился")
    expected = dict(
        (name, digest)
        for digest, name in (line.split() for line in manifest.read_text(encoding="utf-8").splitlines())
    )
    source_files = ("shared/ledger.csv", "shared/orders.csv.gz", "sol_3-paths.txt")
    fingerprints = {}
    for relative in source_files:
        path = str(PREFIX / relative)
        digest = sha256(repo / path)
        require(digest == expected[path], path, "хеш входа изменился")
        fingerprints[relative] = digest
    return {"revision": INPUT_REVISION, "manifest_sha256": MANIFEST_HASH, "sha256": fingerprints}


def state_excerpt(row):
    return {field: row[field] for field in CASH_FIELDS}


def deficit_stats(rows, scenario):
    field = f"deficit_{scenario}_micro"
    affected = [row for row in rows if row[field] > 0]
    first = min(affected, key=lambda row: row["step"]) if affected else None
    return {
        "steps": len(affected),
        "deficit_sum_micro": sum(row[field] for row in affected),
        "first": state_excerpt(first) if first else None,
        "first_accounts": [
            {"model": row["model"], "budget": row["budget"]}
            for row in affected if row["step"] == first["step"]
        ],
        "max": state_excerpt(max(affected, key=lambda row: row[field])) if affected else None,
    }


def cash_stats(rows):
    joint_only = [row for row in rows if row["both_only"]]
    return {
        "steps": len(rows),
        "positive_reserve_steps": sum(row["reserve"] > 0 for row in rows),
        "both_individually": sum(
            row["deficit_dividends_micro"] > 0 and row["deficit_sales_micro"] > 0 for row in rows
        ),
        **{scenario: deficit_stats(rows, scenario) for scenario in SCENARIOS},
        "both_only": {
            "steps": len(joint_only),
            "first": state_excerpt(min(joint_only, key=lambda row: row["step"])) if joint_only else None,
            "max": state_excerpt(max(joint_only, key=lambda row: row["deficit_both_micro"]))
            if joint_only else None,
        },
    }


def summarize(result, inputs):
    rights = {
        case: {
            field: sum(row[field] for row in result.rights_cases if row["case"] == case)
            for field in EFFECT_FIELDS
        }
        for case in CASES
    }
    states = result.states
    claim_totals = {field: sum(row[field] for row in result.claims) for field in CLAIM_FIELDS}
    for singular, plural in (("dividend", "dividends"), ("sale", "sales")):
        amount = f"{singular}_micro"
        released = f"released_{singular}_micro"
        require(
            claim_totals[plural] == sum(row[amount] for row in result.details)
            and claim_totals[f"released_{plural}"] == sum(row[released] for row in result.details)
            and claim_totals[f"end_{plural}"] == sum(
                row[amount] for row in result.details if row["status"] == "OPEN_AT_END"
            ),
            "требования", f"не сходятся детализация и итог по {plural}",
        )
    return {
        "status": "OK",
        "scope": SCOPE,
        "money_unit": "micro_USD",
        "runtime": "CPython 3.13",
        "inputs": inputs,
        "chains": len(result.claims),
        "steps": len(states),
        "rollovers": len(states) - len(result.claims),
        "order_rows": sum(row["rows"] for row in states),
        "releases_with_dividend": sum(row["released_dividends_micro"] > 0 for row in states),
        "releases_with_sales": sum(row["released_sales_micro"] > 0 for row in states),
        "recorded_stop_steps": sum(row["action"] == "STOP" for row in states),
        "claims": claim_totals,
        "rights": {field: sum(row[field] for row in rights.values()) for field in EFFECT_FIELDS},
        "rights_by_case": rights,
        "cash": cash_stats(states),
        "cash_by_budget": {
            budget: cash_stats([row for row in states if row["budget"] == budget])
            for budget in ("0", "1", "2", "ALL")
        },
        "examples": {
            "final_full_exit": max(
                (line for line in result.details
                 if line["case"] == "FULL_SALE" and line["status"] == "OPEN_AT_END"),
                key=lambda line: line["dividend_micro"],
            ),
            "retained_inactive": max(
                (line for line in result.details if line["case"] == "SALE_REJECTED" and not line["active"]),
                key=lambda line: line["dividend_micro"],
            ),
            "partial_position_sale": max(
                (line for line in result.details if line["case"] == "PARTIAL_SALE"),
                key=lambda line: line["dividend_micro"],
            ),
            "first_purchase": max(
                (line for line in result.details if line["case"] == "FIRST_PURCHASE"),
                key=lambda line: line["closing_bias_micro"],
            ),
        },
    }


def sensitivity_table(result):
    for chain in result.claims:
        identifiers = {field: chain[field] for field in ("model", "budget")}
        stats = cash_stats([
            row for row in result.states
            if (row["model"], row["budget"]) == (chain["model"], chain["budget"])
        ])
        values = {**identifiers, "steps": stats["steps"], "positive_reserve_steps": stats["positive_reserve_steps"]}
        for scenario in (*SCENARIOS, "both_only"):
            item = stats[scenario]
            deficit_field = f"deficit_{scenario if scenario != 'both_only' else 'both'}_micro"
            values[f"{scenario}_steps"] = item["steps"]
            values[f"{scenario}_first_step"] = item["first"]["step"] if item["first"] else None
            values[f"{scenario}_max_step"] = item["max"]["step"] if item["max"] else None
            values[f"{scenario}_max_micro"] = item["max"][deficit_field] if item["max"] else 0
            if scenario != "both_only":
                values[f"{scenario}_sum_micro"] = item["deficit_sum_micro"]
        yield values


def write_csv(path, rows):
    def write(file):
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    if path.suffix == ".gz":
        with path.open("wb") as stream:
            with gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as compressed:
                with TextIOWrapper(compressed, encoding="utf-8", newline="") as file:
                    write(file)
    else:
        with path.open("w", encoding="utf-8", newline="") as file:
            write(file)


def usd(micro, places=2):
    return f"{Decimal(micro) / 1_000_000:,.{places}f}".replace(",", " ").replace(".", ",")


def percent(part, total):
    return f"{100 * Decimal(part) / total:.2f}".replace(".", ",")


def step_name(row):
    return f"шаге {row['step']} счета {row['model']} с бюджетом {row['budget']}"


def section(summary):
    claims = summary["claims"]
    rights = summary["rights"]
    cash = summary["cash"]
    examples = summary["examples"]
    final = examples["final_full_exit"]
    rejected = examples["retained_inactive"]
    partial = examples["partial_position_sale"]
    first = examples["first_purchase"]
    maximum = cash["both"]["max"]
    joint = cash["both_only"]["max"]
    first_step = cash["both"]["first"]["step"]
    first_accounts = " и ".join(
        f"{row['model']} с бюджетом {row['budget']}" for row in cash["both"]["first_accounts"]
    )
    budget0 = summary["cash_by_budget"]["0"]
    budget_all = summary["cash_by_budget"]["ALL"]
    pct0 = percent(budget0["both"]["steps"], budget0["positive_reserve_steps"])
    pct_all = percent(budget_all["both"]["steps"], budget_all["positive_reserve_steps"])
    budget_lines = "\n".join(
        f"| {budget} | {stats['positive_reserve_steps']} | {stats['dividends']['steps']} | "
        f"{stats['sales']['steps']} | {stats['both']['steps']} | {stats['both_only']['steps']} | "
        f"{usd(stats['both']['max']['deficit_both_micro'])} |"
        for budget, stats in summary["cash_by_budget"].items()
    )
    return rf"""## Как права и выручка ограничивают покупки на следующем сигнале

В учете разделены право на дивиденд по входящему количеству и чистая выручка по исполненной продаже. На шаге $t$ для позиции с входящим количеством $q_{{t,i}}$, ставкой права $u_{{t,i}}$ и исполнением $f_{{t,i}}$ право равно $q_{{t,i}}u_{{t,i}}$. Для продажи чистая выручка равна $\max(0,-f_{{t,i}})p_{{t,i}}\cdot 9997$ миллионных USD, где $p_{{t,i}}$ - цена в центах. После сделки обе суммы хранятся как требования. Свободная касса на открытии следующего шага равна кассе закрытия плюс погашенные требования двух видов

В 12 отдельных счетах сверено {summary['steps']} открытий и {summary['rollovers']} переходов между строками. К концу окна из {usd(claims['dividends'])} USD прав и {usd(claims['sales'], 6)} USD чистой выручки оставались открытыми соответственно {usd(claims['end_dividends'])} и {usd(claims['end_sales'], 6)} USD. Итоги сложены по шагам и отдельным счетам на одной ленте. На {step_name(final)} полная продажа {final['key']} оставила {usd(final['dividend_micro'])} USD права и {usd(final['sale_micro'], 6)} USD выручки к расчету при нулевой позиции. Обе суммы вышли за границу наблюдения [Реестр требований](claims.csv)

Начисление по количеству на закрытии дало бы ошибку $f_{{t,i}}u_{{t,i}}$. Положительные ошибки составили {usd(rights['closing_positive_micro'])} USD, отрицательные {usd(rights['closing_negative_micro'])} USD. Сумма абсолютных ошибок {usd(rights['closing_abs_micro'])} USD, а итоговая разность {usd(rights['closing_net_micro'])} USD. По впервые купленным позициям верное начисление равно нулю, ошибка составила {usd(summary['rights_by_case']['FIRST_PURCHASE']['closing_positive_micro'])} USD. Повторный вход при нулевом входящем количестве добавил бы еще {usd(summary['rights_by_case']['REPURCHASE']['closing_positive_micro'])} USD. Например, на {step_name(first)} покупка {first['key']} дала бы ложные {usd(first['closing_bias_micro'])} USD

Полный выход оставил права на {usd(summary['rights_by_case']['FULL_SALE']['dividend_micro'])} USD. При частичном сокращении позиции на {step_name(partial)} проданы {abs(partial['filled'])} из {partial['old']} акций {partial['key']}. Начислено {usd(partial['dividend_micro'])} USD по всей прежней позиции, расчет на закрытие занизил бы право на {usd(-partial['closing_bias_micro'])} USD. При отказах в продаже вне активного списка сохранены {rights['inactive_retained_entitled_rows']} положительных начисления на {usd(rights['inactive_retained_dividend_micro'])} USD. На {step_name(rejected)} отказ по {rejected['key']} дал нулевую выручку, при этом {usd(rejected['dividend_micro'])} USD права вошли в кассу на шаге {rejected['release_step']} [Разложение по исходам](rights_by_case.csv)

Для проверки ликвидности запас равен $O_t-R_t$, где $O_t$ - записанная касса открытия, $R_t$ - резерв выпущенных покупок по лимиту с комиссией. Если убрать из открытия сумму $X$ погашенных требований, дефицит равен $\max(0,R_t-O_t+X)$. Равенство кассы и резерва допустимо. Текущие права и выручка остаются в требованиях до следующего сигнала

| Бюджет обязательных продаж | Шаги с резервом из 1 800 | Дефицит без дивидендов | Дефицит без выручки | Дефицит без обоих | Только без обоих | Максимум без обоих, USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{budget_lines}

Доля дефицитов без обоих поступлений среди шагов с выпущенным резервом составила {pct0}% при бюджете 0 и {pct_all}% при ALL. Без выручки и при совместном исключении первые дефициты возникли на шаге {first_step} в счетах {first_accounts}. Первый дефицит без дивидендов возник на {step_name(cash['dividends']['first'])}. По всей ленте выручка была критична на {cash['sales']['steps']} шагах, дивиденды на {cash['dividends']['steps']}. На {cash['both_individually']} шагах обе одиночные пробы дали дефицит. На {cash['both_only']['steps']} шагах кассы хватало при каждом одиночном исключении. Совместное исключение давало дефицит. Например, на {step_name(joint)} после исключения только выручки оставалось {usd(joint['slack_without_sales_micro'], 6)} USD запаса, а исключение обоих дало {usd(joint['deficit_both_micro'], 6)} USD дефицита [Диагностика по шагам](states.csv)

Наибольший дефицит получен на {step_name(maximum)}. Резерв составил {usd(maximum['reserve'], 6)} USD при открытии {usd(maximum['opening'], 6)} USD. Из них {usd(maximum['released_sales_micro'], 6)} USD пришли из продаж и {usd(maximum['released_dividends_micro'], 6)} USD из прав прошлого шага. Без обоих поступлений дефицит равен {usd(maximum['deficit_both_micro'], 6)} USD. Это проверка резерва на одном состоянии. В расчете сохраняются количество, лимиты и подача исходного шага. Различия бюджетов относятся к собственным состояниям из одной вымышленной ленты TEST. Реальные сроки, доступность средств и исполнимость двух фаз на бирже остаются UNKNOWN
"""


def write_summary(path, content):
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    try:
        inputs = verify_inputs(args.repo)
        shared = args.repo / PREFIX / "shared"
        with (shared / "ledger.csv").open(encoding="utf-8", newline="") as ledger:
            with gzip.open(shared / "orders.csv.gz", "rt", encoding="utf-8", newline="") as orders:
                result = analyze(csv.DictReader(ledger), csv.DictReader(orders))
        summary = summarize(result, inputs)
    except (EvidenceError, FileNotFoundError) as error:
        status = error.status if isinstance(error, EvidenceError) else "UNKNOWN"
        reason = str(error) if isinstance(error, EvidenceError) else f"нет входа {Path(error.filename).name}"
        write_summary(args.output / "summary.json", {
            "status": status, "reason": reason, "scope": SCOPE, "input_revision": INPUT_REVISION,
        })
        print(f"{status} - {reason}", file=sys.stderr)
        return 2

    write_csv(args.output / "claims.csv", result.claims)
    write_csv(args.output / "claims_detail.csv.gz", result.details)
    write_csv(args.output / "rights_by_case.csv", result.rights_cases)
    write_csv(args.output / "states.csv", result.states)
    write_csv(args.output / "cash_sensitivity.csv", list(sensitivity_table(result)))
    write_summary(args.output / "summary.json", summary)
    (args.output / "section.md").write_text(section(summary), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
