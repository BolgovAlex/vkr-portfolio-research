"""Статическая сверка префиксов на сохраненных пакетах TEST."""

import csv
from collections import Counter, defaultdict
from fractions import Fraction

from prefix import BUY_UNIT, MICRO_PER_CENT, SELL_UNIT, _base, _buy_cost, prefix


MODELS = ("H", "B", "M")
MODES = ("I", "II")
PACKAGE_FIELDS = ("model", "step", "nav", "opening", "reserve", "old80", "old10")
SIGNAL_FIELDS = ("model", "step", "key", "old", "mark", "sent", "limit", "active")


def _int_field(row, key):
    value = row[key]
    if value in ("", None):
        raise ValueError(f"UNKNOWN: в строке отсутствует {key}")
    try:
        return int(value)
    except ValueError as error:
        raise ValueError(f"STOP: поле {key} не содержит целое число") from error


def _csv(path, fields):
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if tuple(reader.fieldnames or ()) != fields:
            raise ValueError(f"STOP: не совпал заголовок {path.name}")
        yield from reader


def read_packets(package_path, signal_path):
    packets = {}
    controls = {}
    active = defaultdict(dict)
    for row in _csv(package_path, PACKAGE_FIELDS):
        key = (row["model"], _int_field(row, "step"))
        if key in packets:
            raise ValueError(f"STOP: повтор пакета {key}")
        packets[key] = dict(nav=_int_field(row, "nav"), opening=_int_field(row, "opening"), rows={})
        controls[key] = tuple(_int_field(row, k) for k in ("reserve", "old80", "old10"))
    for row in _csv(signal_path, SIGNAL_FIELDS):
        key = (row["model"], _int_field(row, "step"))
        issue = row["key"]
        if key not in packets or issue in packets[key]["rows"]:
            raise ValueError(f"STOP: нет единственного пакета для строки {key}, {issue}")
        packets[key]["rows"][issue] = dict(
            old=_int_field(row, "old"), mark=_int_field(row, "mark"), sent=_int_field(row, "sent"),
            limit=None if row["limit"] == "" else _int_field(row, "limit"),
        )
        flag = _int_field(row, "active")
        if flag not in (0, 1):
            raise ValueError(f"STOP: поле active пакета {key}, {issue}")
        active[key][issue] = flag
    return packets, controls, active


def account_controls(problem):
    holdings = [row["old"] * row["mark"] * MICRO_PER_CENT for row in problem["rows"].values()]
    reserve = sum(
        BUY_UNIT * row["limit"] * row["sent"] for row in problem["rows"].values() if row["sent"] > 0
    )
    nav = problem["nav"]
    return reserve, 8 * nav - 10 * sum(holdings), nav - 10 * max(holdings)


def apply_buys(problem, buys, s80, individual):
    losses = 0
    for key, quantity in buys.items():
        value, _, loss = _buy_cost(problem["rows"][key])
        losses += loss * quantity
        s80 -= (8 * loss + 10 * value) * quantity
        individual[key] -= 10 * value * quantity
    least, issue = min((value, key) for key, value in individual.items())
    return s80, least - losses, issue


def margins(problem, mode, buys):
    """Наименьшие запасы на заданном префиксе, отдельно для двух пределов."""
    return apply_buys(problem, buys, *_base(problem, mode))


def sale_effect(row):
    volume = -row["sent"] * MICRO_PER_CENT * row["mark"]
    loss = volume + row["sent"] * SELL_UNIT * row["limit"]
    return volume, loss


def one_sale_confirmed(problem, buys, key):
    """Свидетель для примера: одна продажа фиксирована, остальные произвольны."""
    s80, individual = _base(problem, "I")
    volume, loss = sale_effect(problem["rows"][key])
    individual[key] += 10 * volume - loss
    return apply_buys(problem, buys, s80 + 10 * volume - 8 * loss, individual)


def next_buy(problem, buys):
    for key, row in sorted(problem["rows"].items()):
        if row["sent"] > buys.get(key, 0):
            return key
    return None


def failing(s80, s10):
    if s80 < 0 and s10 < 0:
        return "BOTH"
    if s80 < 0:
        return "80_ONLY"
    if s10 < 0:
        return "10_ONLY"
    return "NONE"


def diagnosis(model, step, mode, problem, decision, source):
    initial_reserve, old80, old10 = source
    buys = decision["buys"] or {}
    s80, s10, issue = margins(problem, mode, buys)
    next_key = next_buy(problem, buys) if decision["status"] == "CUT" else None
    if next_key is not None:
        more = dict(buys)
        more[next_key] = buys.get(next_key, 0) + 1
        next80, next10, next_issue = margins(problem, mode, more)
        next_limit = failing(next80, next10)
    else:
        next80 = next10 = next_issue = next_limit = None

    buy_rows = {key: row["sent"] for key, row in problem["rows"].items() if row["sent"] > 0}
    has_solution = decision["status"] != "STOP"
    if has_solution and (s80 < 0 or s10 < 0):
        raise ValueError(f"STOP: неверный допустимый префикс {model},{step},{mode}")
    if not has_solution and failing(s80, s10) == "NONE":
        raise ValueError(f"STOP: неверная остановка {model},{step},{mode}")
    if next_limit == "NONE":
        raise ValueError(f"STOP: префикс не максимален для {model},{step},{mode}")
    return dict(
        model=model, step=step, mode=mode, **{k: decision[k] for k in ("status", "keep", "released")},
        old80=old80, old10=old10, s80=s80, s10=s10, issue=issue,
        stop_limit=None if has_solution else failing(s80, s10),
        next_key=next_key, next80=next80, next10=next10, next_issue=next_issue, next_limit=next_limit,
        original_rows=len(buy_rows), original_shares=sum(buy_rows.values()), original_reserve=initial_reserve,
        removed_rows=sum(key not in buys for key in buy_rows) if has_solution else None,
        partial_rows=sum(quantity < buy_rows[key] for key, quantity in buys.items()) if has_solution else None,
        cut_shares=sum(buy_rows.values()) - decision["keep"] if has_solution else None,
        kept_reserve=initial_reserve - decision["released"] if has_solution else None,
    )


def compare_modes(first, second):
    comparable = first["status"] != "STOP" and second["status"] != "STOP"
    rescued = first["status"] == "STOP" and second["status"] != "STOP"
    if first["status"] != "STOP" and second["status"] == "STOP":
        raise ValueError("STOP: условие II должно сохранять все допустимое в I")
    if comparable and (second["keep"] < first["keep"] or second["released"] > first["released"]):
        raise ValueError("STOP: длина и резерв нарушили вложенность I и II")
    return dict(
        model=first["model"], step=first["step"], status_I=first["status"], status_II=second["status"],
        keep_I=first["keep"], keep_II=second["keep"], original_reserve=first["original_reserve"],
        comparable=int(comparable), rescued=int(rescued),
        more_shares=second["keep"] - first["keep"] if comparable else None,
        more_reserve=first["released"] - second["released"] if comparable else None,
        kept_reserve_I=first["kept_reserve"], kept_reserve_II=second["kept_reserve"],
    )


def ratio(numerator, denominator):
    return Fraction(numerator, denominator) if denominator else None


def summarize_mode(rows):
    counts = Counter(row["status"] for row in rows)
    decisions = [row for row in rows if row["status"] != "STOP"]
    stops = [row for row in rows if row["status"] == "STOP"]
    next_counts = Counter(row["next_limit"] for row in rows if row["next_limit"] is not None)
    stop_counts = Counter(row["stop_limit"] for row in stops)
    totals = {
        key: sum(row[key] for row in decisions)
        for key in ("original_rows", "original_shares", "original_reserve", "removed_rows", "partial_rows",
                    "cut_shares", "released", "kept_reserve")
    }
    return dict(
        cases=len(rows), full=counts["FULL"], cut=counts["CUT"], stop=counts["STOP"],
        zero_prefix_cuts=sum(row["status"] == "CUT" and row["keep"] == 0 for row in decisions),
        no_buys=sum(row["original_rows"] == 0 for row in rows),
        cut_package_share=ratio(counts["CUT"], len(decisions)),
        cut_row_share=ratio(totals["removed_rows"] + totals["partial_rows"], totals["original_rows"]),
        cut_share_of_buy_shares=ratio(totals["cut_shares"], totals["original_shares"]),
        next_limits=dict(next_counts), stop_limits=dict(stop_counts),
        stop_with_initial_breach=sum(row["old80"] < 0 or row["old10"] < 0 for row in stops),
        stop_with_initially_valid=sum(row["old80"] >= 0 and row["old10"] >= 0 for row in stops),
        **totals,
    )


def summarize_pairs(rows):
    comparable = [row for row in rows if row["comparable"]]
    rescued = [row for row in rows if row["rescued"]]
    total = sum(row["original_reserve"] for row in comparable)
    retained_I = sum(row["kept_reserve_I"] for row in comparable)
    retained_II = sum(row["kept_reserve_II"] for row in comparable)
    return dict(
        cases=len(rows), comparable=len(comparable), rescued=len(rescued),
        additional_packages=sum(row["more_shares"] > 0 for row in comparable),
        comparable_additional_shares=sum(row["more_shares"] for row in comparable),
        comparable_additional_reserve=retained_II - retained_I,
        comparable_original_reserve=total,
        comparable_kept_reserve_I=retained_I, comparable_kept_reserve_II=retained_II,
        comparable_kept_share_I=ratio(retained_I, total), comparable_kept_share_II=ratio(retained_II, total),
        comparable_recovered_share_of_released=ratio(retained_II - retained_I, total - retained_I),
        rescued_shares=sum(row["keep_II"] for row in rescued),
        rescued_reserve=sum(row["kept_reserve_II"] for row in rescued),
        both_stop=sum(row["status_I"] == row["status_II"] == "STOP" for row in rows),
    )


def analyze(packets, controls):
    details = []
    pairs = []
    for model, step in sorted(packets, key=lambda key: (MODELS.index(key[0]), key[1])):
        key = (model, step)
        problem = packets[key]
        decisions = {mode: prefix(problem, mode) for mode in MODES}
        source = account_controls(problem)
        if source != controls[key]:
            raise ValueError(f"STOP: не совпали контрольные поля пакета {model},{step}")
        readings = [
            diagnosis(model, step, mode, problem, decisions[mode], source) for mode in MODES
        ]
        details.extend(readings)
        pairs.append(compare_modes(*readings))
    return details, pairs


def examples(packets, active, details, pairs):
    comparable = next(row for row in pairs if row["model"] == "M" and (row["more_shares"] or 0) > 0)
    rescued = next(row for row in pairs if row["model"] == "M" and row["rescued"])
    case_rows = []
    summaries = []
    for label, pair in (("M_BOUNDARY", comparable), ("M_RESCUED", rescued)):
        step = pair["step"]
        key = ("M", step)
        problem = packets[key]
        first, second = (prefix(problem, mode) for mode in MODES)
        first_buys, second_buys = first["buys"], second["buys"]
        reads = [r for r in details if r["model"] == "M" and r["step"] == step]
        s80, s10, issue = margins(problem, "I", second_buys)
        case = dict(
            label=label, step=step, nav=problem["nav"], opening=problem["opening"],
            original_reserve=pair["original_reserve"], I=reads[0], II=reads[1],
            replayed_II_prefix_in_I=dict(s80=s80, s10=s10, issue=issue),
            per_sale=[],
        )
        for issue, row in sorted(problem["rows"].items()):
            sent = row["sent"]
            value = row["mark"] * MICRO_PER_CENT
            buy_loss = _buy_cost(row)[2] if sent > 0 else None
            sale_value = sale_loss = only80 = only10 = only_issue = None
            if sent < 0:
                sale_value, sale_loss = sale_effect(row)
                only80, only10, only_issue = one_sale_confirmed(problem, second_buys, issue)
                case["per_sale"].append(dict(
                    key=issue, s80_increase=10 * sale_value - 8 * sale_loss,
                    s80_if_only_confirmed=only80, s10_if_only_confirmed=only10, issue_if_only_confirmed=only_issue,
                ))
            case_rows.append(dict(
                case=label, model="M", step=step, key=issue, active=active[key][issue], **row,
                buy_I=(None if first_buys is None else first_buys.get(issue, 0)) if sent > 0 else None,
                buy_II=second_buys.get(issue, 0) if sent > 0 else None,
                sale_mark_value_micro=sale_value, sale_nav_loss_micro=sale_loss,
                sale_s80_increase=10 * sale_value - 8 * sale_loss if sent < 0 else None,
                s80_if_only_sale_confirmed=only80, s10_if_only_sale_confirmed=only10,
                issue_if_only_sale_confirmed=only_issue,
                buy_nav_loss_per_share=buy_loss,
                buy_s80_decrease_per_share=8 * buy_loss + 10 * value if sent > 0 else None,
            ))
        summaries.append(case)
    return case_rows, summaries
