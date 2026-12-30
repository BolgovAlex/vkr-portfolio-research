"""Обработка сохраненных условий для одного выпуска на границе права"""

import csv
import json
import sys
from collections import defaultdict
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
UNKNOWN = "UNKNOWN"


def module(role):
    spec = spec_from_file_location("r115_" + role, BASE / "results" / role / "api.py")
    m = module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


astra, stock, book, money, market = map(
    module, ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
)


def need(ok):
    if not ok:
        raise ValueError("STOP R115")


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def registry():
    groups = defaultdict(list)
    for row in read(BASE / "shared/terms.csv"):
        groups[row["event_id"]].append(row)
    other = defaultdict(lambda: [[], [], [], []])
    for i, name in enumerate(("dates", "cutoffs", "otc", "funds")):
        for row in read(BASE / "shared" / (name + ".csv")):
            key = row["event_id"]
            need(key in groups and groups[key][0]["series"] == "GAP")
            other[key][i].append(row)
    need(set(other) == {k for k in groups if k.startswith("GAP|")})
    return groups, other


def position(row, quantity):
    return {
        "series": row["series"],
        "issue": row["issue"],
        "old": quantity,
        "free_cash": None,
        "seen": set(),
        "rights": {},
    }


def conditional(rows, quantity, record_quantity=None):
    """Точная пара на один заданный остаток в каждом варианте выбора"""
    answer = astra.alternatives(rows, quantity)
    options = {}
    for row in rows:
        name = row["branch"]
        lots = stock.exchange(row, quantity)
        claims = money.claims(row, quantity, record_quantity)
        shares = None if lots["whole"] is None else lots["whole"] + lots["fraction"]
        need((claims["exchange_cash"], shares) == answer["pairs"][name])
        need(claims["free_delta"] == 0)
        options[name] = {**lots, **claims, "shares": shares}
    return {**answer, "options": options}


def apply(
    state,
    rows,
    *,
    stage,
    eligible=None,
    branch=None,
    record_quantity=None,
    record_stage="UNORDERED",
    record_eligible=None,
):
    """Неизвестный выбор сохраняет альтернативы. Право CMX имеет свой остаток"""
    need(isinstance(rows, (list, tuple)) and rows)
    need(
        isinstance(state, dict)
        and {"series", "issue", "old", "free_cash", "seen", "rights"} <= state.keys()
    )
    fields = (
        "event_id",
        "series",
        "issue",
        "record",
        "special",
        "branch",
        "effective",
        "kind",
        "cash",
        "ratio",
        "successor",
    )
    need(
        all(
            isinstance(r, dict) and all(isinstance(r.get(k), str) for k in fields)
            for r in rows
        )
    )
    need(branch is None or isinstance(branch, str))
    need(isinstance(stage, str) and isinstance(record_stage, str))
    row = rows[0]
    key = row["event_id"]
    need((state["series"], state["issue"]) == (row["series"], row["issue"]))
    need(len({(r["record"], r["special"]) for r in rows}) == 1)
    need(branch is None or branch in {r["branch"] for r in rows})
    choices = conditional(rows, state["old"], record_quantity)
    old = state
    record_decision = None
    if row["record"] or row["special"]:
        step = book.apply_special(
            state, row, record_quantity, stage=record_stage, eligible=record_eligible
        )
        need(step["free_delta"] == 0)
        record_decision = {k: step[k] for k in ("action", "reason", "free_delta")}
        old = step["state"]
        if step["action"] == "ACCRUE":
            need(
                old["rights"][key]["special"]["cash"]
                == choices["options"][row["branch"]]["special_cash"]
            )
    transition = book.apply_event(
        old, rows, stage=stage, eligible=eligible, branch=branch
    )
    updated = transition["state"]
    need(transition["free_delta"] == 0 and updated["free_cash"] == state["free_cash"])
    if transition["action"] == "REPLACE":
        need(updated["old"] == 0 and key in updated["seen"])
        right = updated["rights"][key]["exchange"]
        choice = choices["options"][right["branch"]]
        need(
            all(
                right[f] == choice[f]
                for f in ("exchange_cash", "whole", "fraction", "shares")
            )
        )
    else:
        need(updated["old"] == state["old"])
    return {**transition, "record_decision": record_decision}


def at_gap(row, links):
    when = market.timeline(row, *links, row["gap"])
    stage = "AFTER" if when["economic_from"] else "UNORDERED"
    return stage, when


def validate_branch(rows, name, block):
    event = rows[0]["event_id"]
    first = position(rows[0], 1)
    for stage, eligibility, action in (
        ("BEFORE", True, "KEEP"),
        ("UNORDERED", True, "PENDING"),
        ("AFTER", None, "PENDING"),
    ):
        result = apply(first, rows, stage=stage, eligible=eligibility, branch=name)
        need(result["action"] == action)
    resolved = apply(first, rows, stage="AFTER", eligible=True, branch=name)
    if rows[0]["kind"] == "VENUE":
        need(resolved["action"] == "PENDING" and not resolved["state"]["seen"])
        return
    need(resolved["action"] == "REPLACE")
    repeat = apply(resolved["state"], rows, stage="AFTER", eligible=True, branch=name)
    need(repeat["action"] == "ALREADY" and repeat["state"] == resolved["state"])
    if block:
        result = apply(
            position(rows[0], block), rows, stage="AFTER", eligible=True, branch=name
        )
        stock_right = result["state"]["rights"][event]["exchange"]
        need(stock_right["whole"] > 0 and stock_right["fraction"] == 0)


def crossings(pairs):
    """Сравнение прав на одну акцию, до отдельного расчета дробной части"""
    points = []
    for i, (first, (cash, ratio)) in enumerate(pairs.items()):
        for second, (other, slope) in list(pairs.items())[i + 1 :]:
            x = (other - cash) / (ratio - slope)
            values = {name: c + r * x for name, (c, r) in pairs.items()}
            need(x >= 0 and values[first] == values[second])
            bound = "MIN" if values[first] == min(values.values()) else "MAX"
            need(bound == "MIN" or values[first] == max(values.values()))
            points.append((x, bound, max(values.values()) - min(values.values())))
    observed = [
        (Fraction(r["x"]), r["tie_at"], Fraction(r["spread"]))
        for r in read(BASE / "results/astra/output/unocal_crossings.csv")
    ]
    need(sorted(points) == observed)
    return [
        {"price": str(x), "tie": bound, "width": str(d)}
        for x, bound, d in sorted(points)
    ]


def output(dest):
    groups, other = registry()
    decisions = []
    summary = {}
    for key, rows in groups.items():
        row = rows[0]
        series = row["series"]
        part = summary.setdefault(
            series,
            {
                "events": 0,
                "branches": 0,
                "complete_pairs": 0,
                "unique_pair": 0,
                "complete_events": 0,
                "pending_after_if_no_choice": 0,
            },
        )
        part["events"] += 1
        part["branches"] += len(rows)
        variants = conditional(rows, 1)
        part["complete_events"] += int(variants["complete"])
        part["unique_pair"] += int(variants["unique"])
        no_choice = apply(position(row, 1), rows, stage="AFTER", eligible=True)
        part["pending_after_if_no_choice"] += int(no_choice["action"] == "PENDING")
        if key == astra.UNOCAL:
            part["joint_boundaries"] = crossings(variants["pairs"])
        gap_action = economic = inactive = mark = "NA"
        if series == "GAP":
            stage, when = at_gap(row, other[key])
            gap_action = apply(position(row, 1), rows, stage=stage, eligible=True)[
                "action"
            ]
            economic = when["economic_from"] or UNKNOWN
            inactive = when["inactive_from"] or UNKNOWN
            mark = when["mark_kind"]
            part.setdefault("gap_replace", 0)
            part.setdefault("gap_replace_complete", 0)
            if gap_action == "REPLACE":
                part["gap_replace"] += 1
                part["gap_replace_complete"] += int(variants["complete"])
        for r in rows:
            name = r["branch"]
            result = variants["options"][name]
            validate_branch(rows, name, result["block"])
            cash, shares = variants["pairs"][name]
            part["complete_pairs"] += int(cash is not None and shares is not None)
            decisions.append(
                {
                    "event_id": key,
                    "branch": name,
                    "exchange_usd": cash,
                    "successor": r["successor"] or ("NA" if shares == 0 else UNKNOWN),
                    "whole": result["whole"],
                    "fraction": result["fraction"],
                    "record": r["record"] or "NA",
                    "special_per_record_share": r["special"] or "NA",
                    "after_if_eligible_no_election_evidence": no_choice["action"],
                    "gap": r["gap"] or "NA",
                    "economic_at_gap": economic,
                    "inactive_at_gap": inactive,
                    "mark_at_gap": mark,
                    "gap_if_eligible": gap_action,
                    "actual_eligibility": UNKNOWN,
                    "actual_credit": UNKNOWN,
                    "free_delta_from_terms": 0,
                }
            )
    dest.mkdir(parents=True, exist_ok=True)
    with (dest / "decisions.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(decisions[0]), lineterminator="\n"
        )
        writer.writeheader()
        for d in decisions:
            writer.writerow({k: UNKNOWN if v is None else v for k, v in d.items()})
    (dest / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    output(Path(sys.argv[1]))
