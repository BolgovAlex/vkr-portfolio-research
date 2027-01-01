"""Сопоставление прогнозов на одинаковых входах и учет каждого решения"""

import csv
from fractions import Fraction as Q
import io
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import LABELS, decision, apply, feed, loss
from r177.results.sol_3.api import shortfall

check = feed.require


def paths(d):
    rows = d["rows"]
    check(rows["H"]["loss_h_bp"] == rows["B"]["loss_b_bp"] == "0.000000", "Оптимумы")
    a = d["choice"]
    check(
        rows["fixed"]["count"] == rows["queue"]["count"]
        and rows["fixed"]["ratio"] == a["fixed_ratio"]
        and rows["queue"]["ratio"] == a["control_ratio"]
        and rows["minimax"]["ratio"] == a["ratio"],
        "Оборот и критерий",
    )
    check(
        (rows["joint"] is not None)
        == (a["within"] > 0)
        == (Q(*a["ratio"]) <= Q(201, 200)),
        "Допуск",
    )
    check(rows["joint"] is None or rows["joint"]["passes"], "Порог")
    check(Q(*a["ratio"]) <= Q(*a["fixed_ratio"]) <= Q(*a["control_ratio"]), "Состав")
    out = {}
    for model in LABELS:
        run = apply(d, model, "full")
        check(run["orders"] == run["execution"]["filled"], "Исполнено не все")
        if run["status"] == "CONFLICT":
            check(
                not run["execution"]["rows"] and rows[model] is None,
                "Подача при конфликте",
            )
        check(
            not any(run["post_trade"][k] for k in ("stock", "tail", "issue")), "Предел"
        )
        out[model] = dict(
            status=run["status"], sold=run["close"]["sold"], **run["balance"]
        )
    return out


def study():
    records = []
    pairs = []
    detail = []
    special = None
    for k, early, bp, profile in feed.cases():
        if not early:
            continue
        snapshot = feed.prev.first(k)
        wide = decision(snapshot, True, bp, profile)
        narrow = decision(snapshot, False, bp, profile, wide["choice"]["tops"])
        e, l = wide["choice"], narrow["choice"]
        check(
            wide["max_count"] >= narrow["max_count"]
            and wide["prices"] == narrow["prices"]
            and feed.prev.nav(wide["state"], wide["prices"])
            == feed.prev.nav(narrow["state"], narrow["prices"])
            and wide["state"]["qty"] == narrow["state"]["qty"],
            "Области",
        )
        check(
            all(x >= y for x, y in zip(e["tops"], l["tops"]))
            and Q(*e["ratio"]) <= Q(*l["benchmark_ratio"]),
            "Общие эталоны",
        )
        pairs.append(
            dict(
                k=k,
                bp=bp,
                profile=profile,
                early_tops=e["tops"],
                late_tops=l["tops"],
                early_min=e["ratio"],
                late_min=l["ratio"],
                late_min_early_basis=l["benchmark_ratio"],
                added_cash_needed=shortfall(
                    feed.example(k, False, bp, profile), wide["rows"]["queue"]["qty"]
                ),
            )
        )
        for d in (wide, narrow):
            a = d["choice"]
            r = d["rows"]
            account = paths(d)
            key = dict(k=k, early=d["early"], bp=bp, profile=profile)
            changed = Q(*a["fixed_ratio"]) < Q(*a["control_ratio"])
            record = dict(
                **key,
                feasible=a["feasible"],
                within=a["within"],
                status=account["joint"]["status"],
                control_pass=r["queue"]["passes"],
                fixed_pass=r["fixed"]["passes"],
                better_fixed=changed,
                control_count=r["queue"]["count"],
                joint_count=None if r["joint"] is None else r["joint"]["count"],
                control_bp=loss(*a["control_ratio"]),
                fixed_bp=loss(*a["fixed_ratio"]),
                best_bp=loss(*a["ratio"]),
            )
            records.append(record)
            for name in (*LABELS, "fixed", "minimax"):
                row = r[name]
                final = account.get(name)
                detail.append(
                    dict(
                        **key,
                        method=name,
                        status=final["status"] if final else "DIAGNOSTIC",
                        qty=None if row is None else "/".join(map(str, row["qty"])),
                        cost=None if row is None else row["cost"],
                        loss_h_bp=None if row is None else row["loss_h_bp"],
                        loss_b_bp=None if row is None else row["loss_b_bp"],
                        sale=None if not final else final["sold"],
                        nav=None if not final else final["nav"],
                        fees_after_first=None if not final else final["fees"],
                    )
                )
            if (k, d["early"], bp, profile) == feed.PRIMARY:
                special = dict(
                    selection=d,
                    full=account,
                    confirmations={
                        mode: apply(d, "joint", mode) for mode in feed.MODES
                    },
                )
    check(len(records) == 32 and len(pairs) == 16 and special is not None, "Комплект")
    planned = [r for r in records if r["joint_count"] is not None]
    summary = dict(
        cases=len(records),
        pairs=len(pairs),
        money="micro-USD",
        status={
            s: sum(r["status"] == s for r in records)
            for s in ("PLAN", "HOLD", "CONFLICT")
        },
        queue_outside=sum(not r["control_pass"] for r in records),
        improved_same_count=sum(r["better_fixed"] for r in records),
        rescued_by_composition=sum(
            not r["control_pass"] and r["fixed_pass"] for r in records
        ),
        feasible_only_at_smaller_count=sum(not r["fixed_pass"] for r in planned),
        reduced_count=sum(r["joint_count"] < r["control_count"] for r in planned),
        relative={
            s: sum(
                (Q(*r["early_min"]) > Q(*r["late_min"]))
                - (Q(*r["early_min"]) < Q(*r["late_min"]))
                == t
                for r in pairs
            )
            for s, t in (("worse", 1), ("same", 0), ("better", -1))
        },
        improved_common=sum(
            Q(*r["early_min"]) < Q(*r["late_min_early_basis"]) for r in pairs
        ),
    )
    check(
        summary["queue_outside"]
        == summary["rescued_by_composition"]
        + summary["feasible_only_at_smaller_count"]
        + summary["status"]["CONFLICT"],
        "Разложение",
    )
    return {
        "joint.json": summary,
        "primary.json": special,
        "benchmarks.json": pairs,
        "cases.csv": records,
        "portfolios.csv": detail,
    }


def encode(name, obj):
    if name.endswith(".json"):
        return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode()
    file = io.StringIO()
    w = csv.DictWriter(file, fieldnames=list(obj[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(obj)
    return file.getvalue().encode()


if __name__ == "__main__":
    try:
        for name, obj in study().items():
            data = encode(name, obj)
            f = HERE / "output" / name
            if sys.argv[1:] == ["--save"]:
                with f.open("xb") as out:
                    out.write(data)
            else:
                check(
                    not sys.argv[1:] and f.read_bytes() == data, "Расхождение " + name
                )
        print("MATCH R177")
    except (ValueError, KeyError, OSError) as exc:
        sys.exit(
            "STOP - " + (str(exc) if isinstance(exc, ValueError) else "Опись или входы")
        )
