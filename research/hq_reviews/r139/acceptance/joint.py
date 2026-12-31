"""Допуск заявок по двум крайним состояниям, включая недоступную выручку"""

from collections import Counter
import csv
from fractions import Fraction as F
import json
from pathlib import Path
import sys

P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P.parent))
from r139 import feed
from r139.results.astra.api import certificate
from r139.results.sol_1.api import exposure
from r139.results.sol_2.api import access
from r139.results.sol_3.api import ledger
from r139.results.sol_4.api import ticket
from r139.results.sol_4.app import file_result
from r138.results.sol_3.api import cash
from r138.results.sol_4.api import orders


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def complete(s, b):
    v = feed.previous.simple(s["c"], s["e"], s["w"], exact=True)["v"]
    old = dict(s, v=v)
    lots = orders(old, "safe")
    cost = cash(old, "safe")
    check(
        all(lots[k] == s[k] for k in ("before", "target", "delta")),
        "Сопоставимость лотов",
    )
    for x, y in (
        ("opening", "opening_low"),
        ("free", "free_low"),
        ("paid", "paid"),
        ("pending", "pending"),
        ("nav", "nav"),
    ):
        check(cost[x] == b[y] * feed.V, "Сопоставимость денег")


def inspect(s):
    proof = certificate(s)
    exp = exposure(s)
    b = ledger(s)
    known = s["known"]
    check(
        all(s["delta"][i] == 0 for i, p in enumerate(s["prices"]) if p is None),
        "Заявка без цены",
    )
    check(
        all(
            s["target"][i] == s["before"][i] + s["delta"][i] and s["target"][i] >= 0
            for i in known
        ),
        "Направление",
    )
    v = {i: s["prices"][i] * s["target"][i] / feed.V for i in known}
    check(
        sum(v.values()) == exp["known_stock"] == exp["low"]
        and exp["high"] == exp["low"] + s["X"],
        "Замороженная часть",
    )
    check(
        exp["low"] + b["free_high"] + b["pending"]
        == exp["high"] + b["free_low"] + b["pending"]
        == b["nav"],
        "Баланс",
    )
    sales = s["e"] + sum(max(0, s["k"][i] - v[i]) for i in known)
    buys = sum(max(0, v[i] - s["k"][i]) for i in known)
    check(
        b["free_low"] == 1 - s["e"] - sum(s["k"]) - s["X"] - buys * F(1002001, 1000000)
        and b["pending"] == sales * F(998001, 1000000),
        "Выручка до расчета",
    )
    frozen = all(s["c"][i] <= s["w"][i] for i in s["held"])
    limits = (
        b["free_low"] >= 0
        and 5 * exp["high"] <= 4 * b["nav"]
        and 10 * max([s["m"], *v.values()]) <= b["nav"]
        and all(v[i] <= s["w"][i] for i in known)
    )
    check(exp["only_frozen"] == (limits and not frozen), "Разделение причин")
    admitted = limits and frozen
    if admitted:
        check(
            not proof["impossible"] and b["nav"] <= proof["upper_nav"],
            "Граница капитала",
        )
    if proof["reason"] == "FROZEN_TARGET":
        check(not frozen, "Свидетель невозможности")
    modes = {}
    for mode in feed.MODES:
        gate = access(s, mode)
        order = ticket(s, mode)
        observed = {
            "complete": s["group"] == "complete",
            "skip": not s["held"],
            "lock": True,
        }[mode]
        ok = admitted and observed
        active = ok and any(s["delta"])
        check(gate == dict(eligible=observed, admitted=ok, active=active), "Допуск")
        status = "ORDERS" if active else ("EMPTY" if ok else "STOP")
        check(
            order["status"] == status
            and order["delta"] == (s["delta"] if ok else None),
            "Подписанные заявки",
        )
        modes[mode] = order
    if s["group"] == "complete":
        complete(s, b)
    return modes, proof, exp["only_frozen"]


def run(root):
    stats = {
        key: Counter(
            {
                name: 0
                for name in (
                    "frames",
                    "old",
                    "complete",
                    "skip",
                    "lock",
                    "new_active",
                    "old_active",
                    "old_empty",
                    "old_rejected",
                    "proof_target",
                    "only_frozen",
                    "buys",
                    "sells",
                )
            }
        )
        for key in ("strict", "late")
    }
    for s in feed.walk(root):
        row = stats["strict" if s["end"] <= feed.STRICT_END else "late"]
        modes, proof, only = inspect(s)
        row["frames"] += 1
        for mode, item in modes.items():
            row[mode] += int(item["status"] == "ORDERS")
        order = modes["lock"]
        row["buys"] += order["buys"]
        row["sells"] += order["sells"]
        if s["group"] == "old":
            row["old"] += 1
            row["old_active"] += int(order["status"] == "ORDERS" and s["ready"])
            row["old_empty"] += int(order["status"] == "EMPTY")
            row["old_rejected"] += int(order["status"] == "STOP")
            row["proof_target"] += int(proof["reason"] == "FROZEN_TARGET")
            row["only_frozen"] += int(only)
        elif s["group"] == "new":
            row["new_active"] += int(order["status"] == "ORDERS")
    x = stats["strict"]
    check(
        (x["frames"], x["old"], stats["late"]["frames"]) == (107, 78, 30), "Календарь"
    )
    with (P / "results/sol_2/output/flow.csv").open() as f:
        rows = {
            r["mode"]: int(r["active"])
            for r in csv.DictReader(f)
            if r["window"] == "STRICT" and r["group"] == "all"
        }
    check(rows == {m: x[m] for m in feed.MODES}, "Число допущенных дат")
    return dict(**stats, expanded=x["lock"] - x["skip"] == x["old_active"] > 0)


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), indent=2, sort_keys=True))
