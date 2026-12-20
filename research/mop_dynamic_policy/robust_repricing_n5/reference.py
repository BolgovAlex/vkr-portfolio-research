"""Независимая сверка исходных пакетов и совместных радиусов N4/R18."""

import argparse
from collections import Counter, defaultdict
import csv
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as F
import hashlib
import io
import json
from math import ceil, floor
from pathlib import Path


FEE = F(3, 10_000)
PORT = F(4, 5)
NAME = F(1, 10)
ALL = "ALL"
SCENARIOS = ("start", "target", "full_mark", "box_mark", "full_limit", "box_limit")

PACKETS = "research/hq_reviews/r17/packets.csv"
LIMITS = "research/hq_reviews/r17/limits.csv"
FRONTIERS = "research/mop_dynamic_policy/robust_buy_reduction_n4/results/frontiers.csv"
JOINT = "research/hq_reviews/r18/joint.csv"
PINS = {
    PACKETS: "ba85a2dfc7ef3d049f5d2ec78718fc641b7916cc62c3c3f61d939eacf08bb635",
    LIMITS: "37e335183f02e5e46b352c666a85312f580550f9cf02a331046a2f797a980a65",
    FRONTIERS: "de44b6d02b08ab5ca074cbaf8a760feedc5db9a2cf91724d676a26509b9fca70",
    JOINT: "1c79187f097872ccb98ff3ba934d081ac07352d99986a09eaebdb0916a3c5695",
}


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def read_data(root, rel):
    data = (root / rel).read_bytes()
    need(hashlib.sha256(data).hexdigest() == PINS[rel], f"Не совпал SHA-256 {rel}")
    return data


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"))))


def key(row):
    return row["model"], row["signal"], row["rule"]


def case_key(case):
    return case["model"], case["day"], case["rule"]


def limit_at(mark, side):
    cents = mark * (105 if side > 0 else 95)
    return F(floor(cents) if side > 0 else ceil(cents), 100)


def load(root: Path):
    groups, baseline, seen = defaultdict(list), defaultdict(dict), set()
    for rec in csv_rows(read_data(root, PACKETS)):
        issue = rec["security_id"]
        full_key = (*key(rec), issue)
        need(issue and full_key not in seen, f"Неполный или повторный ключ {full_key}")
        seen.add(full_key)
        row = dict(key=issue, held=int(rec["held"]), mark=F(rec["mark"]), raw=int(rec["raw"]),
                   sent=int(rec["sent"]), limit=F(rec["limit"]) if rec["limit"] else None)
        need(row["held"] >= 0 and row["mark"] > 0 and row["held"] + row["raw"] >= 0, full_key)
        submitted = row["sent"]
        expected = limit_at(row["mark"], submitted) if submitted else None
        need(row["limit"] == expected, f"Центовый лимит {full_key}")
        groups[key(rec)].append(row)
    for rec in csv_rows(read_data(root, LIMITS)):
        table = baseline[key(rec)]
        stage = rec["scenario"]
        need(stage in SCENARIOS and stage not in table, f"Повторный срез {key(rec)} {stage}")
        table[stage] = rec

    kinds = Counter((model, rule) for model, _, rule in groups)
    need(kinds == {("H", "archive"): 12, ("B", "archive"): 12,
                   ("M", "archive"): 12, ("M", "hold"): 12}, "Состав 48 пакетов")
    need(groups.keys() == baseline.keys(), "Несовпадение ключей пакетов и резервов")
    cases = []
    for (model, day, rule), rows in groups.items():
        stages = baseline[model, day, rule]
        need(stages.keys() == set(SCENARIOS), f"Неполный набор запасов {model} {day} {rule}")
        start = stages["start"]
        nav, cash = F(start["nav_usd"]), F(start["cash_usd"])
        need(cash >= 0 and nav > 0, f"Некорректные остатки {model} {day} {rule}")
        cases.append(dict(model=model, day=day, rule=rule, nav=nav, cash=cash,
                          rows=tuple(sorted(rows, key=lambda row: row["key"])), baseline=stages))
    return cases


def prices(case, mode):
    need(mode in ("mark", "limit"), mode)
    if mode == "mark":
        return tuple(row["mark"] for row in case["rows"])
    return tuple(row["limit"] or row["mark"] for row in case["rows"])


def risk_scores(case, signed, trade, partial):
    rows = case["rows"]
    held = tuple(row["held"] for row in rows)
    marks = tuple(row["mark"] for row in rows)
    owned = tuple(h * p for h, p in zip(held, marks, strict=True))
    stock_delta = tuple(d * p for d, p in zip(signed, marks, strict=True))
    loss = tuple(d * a - dx + abs(d) * a * FEE for d, a, dx in zip(signed, trade, stock_delta, strict=True))
    cash = case["cash"] - (1 + FEE) * sum(max(d, 0) * a for d, a in zip(signed, trade, strict=True))
    if not partial:
        equity = tuple(v + dx for v, dx in zip(owned, stock_delta, strict=True))
        nav = case["nav"] - sum(loss)
        book = (PORT * nav - sum(equity), *(NAME * nav - v for v in equity))
        return cash, nav, book, min(h + d for h, d in zip(held, signed, strict=True))

    positive_loss = tuple(max(c, 0) for c in loss)
    nav = case["nav"] - sum(positive_loss)
    risky = PORT * case["nav"] - sum(owned) + sum(min(-PORT * c - dx, 0)
                                                 for c, dx in zip(loss, stock_delta, strict=True))
    by_name = tuple(NAME * (nav + positive) - v + min(-NAME * c - dx, 0)
                    for positive, v, c, dx in zip(positive_loss, owned, loss, stock_delta, strict=True))
    minimum_units = min(h + min(d, 0) for h, d in zip(held, signed, strict=True))
    return cash, nav, (risky, *by_name), minimum_units


def source_check(case, original):
    rows = case["rows"]
    raw = tuple(row["raw"] for row in rows)
    reserve_raw = (1 + FEE) * sum(q * limit_at(row["mark"], q)
                                   for row, q in zip(rows, raw, strict=True) if q > 0)
    reserve_sent = (1 + FEE) * sum(row["sent"] * row["limit"] for row in rows if row["sent"] > 0)
    scale = min(1, case["cash"] / reserve_raw) if reserve_raw else F(1)
    sent = tuple(row["sent"] for row in rows)
    need(sent == tuple(floor(scale * n) if n > 0 else n for n in raw), case_key(case))
    need(0 <= reserve_sent <= case["cash"], case_key(case))
    need(tuple(row["key"] for row in rows) == tuple(row["key"] for row in original["rows"]), case_key(case))

    marks, limits = prices(case, "mark"), prices(case, "limit")
    zero = (0,) * len(rows)
    opening = risk_scores(case, zero, marks, False)[2]
    all_scores = {
        "start": opening,
        "target": risk_scores(case, raw, marks, False)[2],
        "full_mark": risk_scores(case, sent, marks, False)[2],
        "box_mark": risk_scores(case, sent, marks, True)[2],
        "full_limit": risk_scores(case, sent, limits, False)[2],
        "box_limit": risk_scores(case, sent, limits, True)[2],
    }
    ids = tuple(row["key"] for row in rows)
    altered = sum(a != b["sent"] for a, b in zip(sent, original["rows"], strict=True))
    for stage, score in all_scores.items():
        control = case["baseline"][stage]
        names = score[1:]
        actual = {
            "nav_usd": case["nav"], "cash_usd": case["cash"], "raw_reserve_usd": reserve_raw,
            "sent_reserve_usd": reserve_sent, "changed_vs_archive": altered, "risky_slack_usd": score[0],
            "name_slack_usd": min(names), "violating_names": sum(s < 0 for s in names),
            "new_name_violations": sum(a >= 0 > b for a, b in zip(opening[1:], names, strict=True)),
            "new_total_violation": int(opening[0] >= 0 > score[0]),
        }
        need(all(F(control[field]) == value for field, value in actual.items())
             and control["tightest"] == min(zip(names, ids, strict=True))[1],
             f"Расходится исходный запас {case_key(case)} {stage}")


def quantities(sent, alpha):
    return tuple(floor(alpha * q) if q > 0 else q for q in sent)


def failures(case, signed, trade):
    cash, nav, book, smallest_units = risk_scores(case, signed, trade, True)
    failed = []
    if cash < 0:
        failed.append("cash")
    if nav <= 0:
        failed.append("nav")
    if book[0] < 0:
        failed.append("risky")
    failed.extend("name/" + row["key"] for row, s in zip(case["rows"], book[1:], strict=True) if s < 0)
    if smallest_units < 0:
        failed.extend("short/" + row["key"] for row, q in zip(case["rows"], signed, strict=True)
                      if row["held"] + min(q, 0) < 0)
    return tuple(failed)


def n4_bounds(case, trade):
    sent = tuple(row["sent"] for row in case["rows"])
    zeros = (0,) * len(sent)
    start_bad = bool(failures(case, zeros, trade))
    sale_bad = bool(failures(case, quantities(sent, F(0)), trade))
    if sale_bad:
        return ("STOP_PREEXISTING" if start_bad else "STOP_SALES_ONLY"), None, F(0), None

    if not failures(case, sent, trade):
        last = sent
        first_bad = None
    else:
        levels = sorted({F(0), F(1), *(F(k, q) for q in sent if q > 0 for k in range(1, q + 1))})
        low, high = 0, len(levels) - 1
        while high - low > 1:
            mid = (low + high) // 2
            if failures(case, quantities(sent, levels[mid]), trade):
                high = mid
            else:
                low = mid
        last = quantities(sent, levels[low])
        first_bad = levels[high]

    alpha = max((F(q, cap) for q, cap in zip(last, sent, strict=True) if cap > 0), default=F(0))
    need(quantities(sent, alpha) == last, f"Неверный левый край {case_key(case)}")
    if first_bad is not None:
        need(alpha < first_bad, f"Пустой допустимый интервал {case_key(case)}")
    return ("FULL" if first_bad is None else "REDUCED"), alpha, first_bad, last


def compare_n4(case, mode, control):
    trade = prices(case, mode)
    status, alpha, first_bad, last = n4_bounds(case, trade)
    name = (*case_key(case), mode)
    need(control["status"] == status, f"Статус N4 {name}")
    need(control["last_package_left"] == ("" if alpha is None else str(alpha)), f"Левый край N4 {name}")
    need(control["first_bad_alpha"] == ("" if first_bad is None else str(first_bad)), f"Правая точка N4 {name}")
    sent = tuple(row["sent"] for row in case["rows"])
    initial, sales = (risk_scores(case, q, trade, True)[2]
                      for q in ((0,) * len(sent), quantities(sent, F(0))))
    required = {
        "joint_start_ok": int(min(initial) >= 0), "opening_risky_slack_usd": initial[0],
        "opening_name_slack_usd": min(initial[1:]), "sales_only_risky_slack_usd": sales[0],
        "sales_only_name_slack_usd": min(sales[1:]),
    }
    if first_bad is not None:
        violated = failures(case, quantities(sent, first_bad), trade)
        need(control["first_bad_constraints"] == "|".join(violated), f"Остановка N4 {name}")
    else:
        need(not control["first_bad_constraints"], f"Лишняя остановка N4 {name}")

    if last is None:
        need(all(not control[field] for field in ("alpha_feasible", "alpha_supremum", "alpha_supremum_attained",
                                                   "last_package_alpha", "cash_min_usd", "nav_min_usd")),
             f"Результат после STOP N4 {name}")
    else:
        before = F(1) if first_bad is None else first_bad
        right = "]" if first_bad is None else ")"
        need(control["alpha_feasible"] == f"[0,{before}{right}" and
             control["last_package_alpha"] == f"[{alpha},{before}{right}", f"Интервалы N4 {name}")
        drop = tuple(a - b for a, b in zip(sent, last, strict=True))
        cash, nav, scores, inventory = risk_scores(case, last, trade, True)
        required |= {
            "alpha_supremum": before, "alpha_supremum_attained": int(first_bad is None),
            "buy_lines_reduced": sum(d > 0 for d in drop),
            "buy_lines_removed": sum(d > 0 and q == 0 for d, q in zip(drop, last, strict=True)),
            "buy_shares_removed": sum(drop),
            "nominal_removed_usd": sum(d * row["mark"] for d, row in zip(drop, case["rows"], strict=True)),
            "released_at_execution_prices_usd": (1 + FEE) * sum(d * a for d, a in zip(drop, trade, strict=True)),
            "released_limit_reserve_usd": (1 + FEE) * sum(d * a for d, a in zip(drop, prices(case, "limit"), strict=True)),
            "cash_min_usd": cash, "nav_min_usd": nav, "risky_slack_usd": scores[0],
            "name_slack_usd": min(scores[1:]), "min_inventory_shares": inventory,
        }
        tightest = min((m, row["key"]) for m, row in zip(scores[1:], case["rows"], strict=True))[1]
        need(control["tightest_name"] == tightest, f"Выпуск N4 {name}")
    need(all(F(control[k]) == v for k, v in required.items()), f"Денежный запас или объем N4 {name}")
    return status, alpha, last


def movement_bound(case, trade, signed, constraint):
    cap = PORT if constraint == ALL else NAME
    rows = case["rows"]
    coefficients = tuple(cap - int(constraint in (ALL, row["key"])) for row in rows)
    starting_values = tuple(row["held"] * row["mark"] for row in rows)
    nonstock = case["nav"] - sum(starting_values)
    opening = cap * nonstock + sum(c * value for c, value in zip(coefficients, starting_values, strict=True))
    decay = sum(abs(c) * value for c, value in zip(coefficients, starting_values, strict=True))
    terms = {}
    for c, d, a, row in zip(coefficients, signed, trade, rows, strict=True):
        if d:
            trade_value = d * a + FEE * abs(d) * a
            terms[row["key"]] = c * d * row["mark"] - cap * trade_value, abs(c) * d * row["mark"]

    def selected(rho):
        return tuple(sorted(k for k, (value, slope) in terms.items()
                            if value - rho * slope < 0 or value - rho * slope == 0 and slope > 0))

    def direct(rho, mask):
        money = nonstock
        valued = []
        for c, d, a, row in zip(coefficients, signed, trade, rows, strict=True):
            traded = d if row["key"] in mask else 0
            money -= traded * a + FEE * abs(traded) * a
            remaining = row["held"] + traded
            need(remaining >= 0, "Отрицательная позиция в свидетеле")
            adjustment = -rho if c > 0 else rho
            valued.append(c * remaining * row["mark"] * (1 + adjustment))
        need(money > 0, "Неположительная денежная часть совместной границы")
        return cap * money + sum(valued)

    changes = {F(0), F(1)}
    changes.update(value / slope for value, slope in terms.values()
                   if slope and 0 < value / slope < 1)
    lines = sorted(changes)
    bound = F(1)
    for left, right in zip(lines, lines[1:]):
        mask = selected(left)
        intercept = opening + sum(terms[k][0] for k in mask)
        gradient = decay + sum(terms[k][1] for k in mask)
        need(gradient >= 0 and intercept - left * gradient >= 0, f"Неверный сегмент {constraint}")
        if intercept - right * gradient < 0:
            bound = intercept / gradient
            need(left <= bound < right, f"Точка вышла за сегмент {constraint}")
            break
    witness = selected(bound)
    slack = direct(bound, witness)
    need(slack >= 0 and (bound == 1 or slack == 0), f"Свидетель не подтверждает радиус {constraint}")
    if bound < 1:
        delta = (1 - bound) / 2
        just_beyond = bound + delta
        need(direct(just_beyond, selected(just_beyond)) < 0, f"Граница не является последней {constraint}")
    return bound, witness


def render_bp(rho):
    with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
        return f"{Decimal(10000 * rho.numerator) / Decimal(rho.denominator):.6f}"


def format_rows(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def verify(root: Path, cases):
    by_key = {case_key(case): case for case in cases}
    for case in cases:
        model, day, _ = case_key(case)
        source_check(case, by_key[model, day, "archive"])
    frontiers = [row for row in csv_rows(read_data(root, FRONTIERS)) if row["criterion"] == "strict"]
    joint = read_data(root, JOINT)
    used, results, radii = set(), [], []
    for row in frontiers:
        source_key, mode = key(row), row["prices"]
        k = (*source_key, mode)
        need(k not in used, f"Повторная граница {k}")
        used.add(k)
        case = by_key[source_key]
        status, alpha, sent = compare_n4(case, mode, row)
        result = {field: row[field] for field in ("model", "signal", "rule", "prices")}
        result.update(n4_status=status, alpha=alpha, filled_ids=None, status="N4_STOP",
                      radius=None, tightest=None, radius_bp=None)
        result.update({f"safe_{bp}bp": 0 for bp in (1, 10, 100)})
        if sent is not None:
            trade = prices(case, mode)
            opening_equity = sum(r["held"] * r["mark"] for r in case["rows"])
            min_nonstock = case["nav"] - opening_equity - (1 + FEE) * sum(
                max(d, 0) * a for d, a in zip(sent, trade, strict=True)
            )
            need(min_nonstock > 0, f"NAV не строго положителен при спаде цен до нуля {k}")
            constraints = (ALL, *(r["key"] for r in case["rows"]))
            limits = {constraint: movement_bound(case, trade, sent, constraint) for constraint in constraints}
            bound, tightest = min((limit, constraint) for constraint, (limit, _) in limits.items())
            witness = limits[tightest][1]
            result.update(filled_ids="|".join(witness), status="SAFE_THROUGH", radius=bound,
                          tightest=tightest, radius_bp=render_bp(bound))
            result.update({f"safe_{bp}bp": int(bound >= F(bp, 10000)) for bp in (1, 10, 100)})
            radii.append((bound, k, tightest))
        results.append(result)
    need(len(used) == 96 == 2 * len(cases), "Неполный список N4")
    independently_rendered = format_rows(results)
    if independently_rendered != joint:
        expected = csv_rows(joint)
        for actual, control in zip(csv_rows(independently_rendered), expected, strict=True):
            need(actual == control, f"Совместный радиус отличается {actual} ожидается {control}")
        raise ValueError("Разное байтовое представление совместных радиусов")

    minimum, smallest_key, tightest = min(radii)
    summary = {
        "source_packages": len(cases),
        "hq_opening_and_reserve_rows": 6 * len(cases),
        "n4_strict_cases": len(frontiers),
        "hq_joint_rows": len(results),
        "hq_joint_byte_for_byte": True,
        "hq_joint_sha256": hashlib.sha256(independently_rendered).hexdigest(),
        "n4_admissible": len(radii),
        "n4_stop": len(cases) * 2 - len(radii),
        "safe_1bp": sum(r["safe_1bp"] for r in results),
        "safe_10bp": sum(r["safe_10bp"] for r in results),
        "safe_100bp": sum(r["safe_100bp"] for r in results),
        "smallest_radius": str(minimum),
        "smallest_radius_bp": render_bp(minimum),
        "smallest_radius_case": list(smallest_key),
        "smallest_radius_constraint": tightest,
        "input_sha256": PINS,
    }
    return [{field: "" if value is None else str(value) for field, value in r.items()} for r in results], summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    _, summary = verify(args.root, load(args.root))
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
