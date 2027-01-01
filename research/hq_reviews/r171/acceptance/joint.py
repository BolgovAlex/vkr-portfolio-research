"""Общий расчет по закрепленным планам без доступа к последующим ценам"""

from pathlib import Path
import sys
import json
from collections import Counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r171 import feed
from r171.feed import require
from r171.results.astra.api import certify
from r171.results.sol_1.api import count_orders
from r171.results.sol_2.api import execute
from r171.results.sol_3.api import funds
from r171.results.sol_4.api import batches

ROLES = {
    "astra": certify,
    "sol_1": count_orders,
    "sol_2": execute,
    "sol_3": funds,
    "sol_4": batches,
}


def audit(parts, k):
    a, pc, exe, cash, group = [parts[role][k] for role in ROLES]
    names = ("active", "base", "route", "stop", "unknown")
    require(
        all(all(part[k][v] == a[v] for v in names) for part in parts.values()),
        "Распределение статусов",
    )
    passed = a["base"] + a["route"]
    require(a["active"] == 205 == passed + a["stop"] + a["unknown"], "Покрытие")
    require(
        passed == a["certified"] == exe["completed"] and exe["refused"] == 205 - passed,
        "Допуск",
    )
    require(
        a["subgroup_ok"] + a["subgroup_stop"] + a["subgroup_unknown"]
        == a["subgroup"]
        == 2,
        "Подгруппа",
    )
    require(
        pc["small"] + pc["large"] == 410
        and pc["none"] + pc["some"] + pc["all"] == pc["small"],
        "Перестановки",
    )
    require(
        exe["tickets"]
        == exe["cancelled"]
        == exe["blocked_after_cancel"]
        == group["tickets"],
        "Отмена",
    )
    require(
        cash["staged"] == exe["staged"] == cash["finished"]["100"]
        and cash["funded_tickets"]["100"] == cash["second_tickets"],
        "Зачисление",
    )
    require(
        group["batches4"]
        <= group["batches2"]
        <= group["tickets"]
        <= 4 * group["batches4"],
        "Размеры групп",
    )
    return {
        **a,
        "small": pc["small"],
        "any_order": pc["all"],
        "large": pc["large"],
        "staged": cash["staged"],
        "start_25": cash["started"]["25"],
        "end_25": cash["finished"]["25"],
        "cancelled": exe["cancelled"],
        **{k: group[k] for k in ("tickets", "batches2", "batches4", "unsafe_block")},
    }


def report(parts):
    return {k: audit(parts, k) for k in feed.BOOKS}


def saved(role):
    return json.loads(
        (HERE.parent / "results" / role / "output" / "summary.json").read_text()
    )["result"]


def calculate(root):
    rows = feed.panel(root)
    require(all("actual" not in r for r in rows), "Исход открыт")
    result = report({r: fn(rows) for r, fn in ROLES.items()})
    for k, item in result.items():
        diag = Counter()
        for row in rows:
            if not row["ready"]:
                continue
            book = row["books"][k]
            route = book["route"]
            diag[route["status"].lower()] += 1
            if not route["omit"]:
                continue
            p = book["chosen"]
            i = max(range(len(p)), key=p.__getitem__)
            stripped = p[:i] + (feed.ZERO,) + p[i + 1 :]

            def admissible(u):
                v = feed.previous.partial(book, u)
                return (
                    v["cash"] >= 0
                    and feed.previous.risk(row["paths"], v["y"]) + v["fee"]
                    <= feed.BUDGET
                )

            require(not admissible(stripped), "Пропуск")
            diag["omitted_breach"] += 1
            if admissible((feed.ZERO,) * len(p)) and admissible(p):
                diag["subgroup"] += 1
                diag["subgroup_ok"] += int(route["status"] in ("BASE", "ROUTE"))
        require(
            all(
                item[c] == diag[c]
                for c in (
                    "base",
                    "route",
                    "stop",
                    "unknown",
                    "omitted_breach",
                    "subgroup",
                    "subgroup_ok",
                )
            ),
            "Основной результат",
        )
    return result


if __name__ == "__main__":
    try:
        print(json.dumps(calculate(Path(sys.argv[1])), sort_keys=True, indent=2))
    except Exception:
        raise SystemExit("STOP - совместный расчет не подтвержден") from None
