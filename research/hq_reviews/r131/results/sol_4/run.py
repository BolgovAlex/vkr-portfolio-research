"""137 независимых срезов E, арифметики цены и старого количества"""

import sys
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[2]))

from r129.results.sol_2.api import lots
from r130.results.sol_2.api import budget
from r130.results.sol_2.study import calendar, holding_input
from r131 import feed
from r131.results.sol_4.api import NEXT_CLOSE, ZERO, size, target_weights
from r131.results.sol_4.hold import Holding, assess_holding

FIRST = "2010-07-30"
CAPITAL = 100_000
BP = 10_000


@dataclass(frozen=True)
class Plan:
    job: dict
    signal: dict | None
    target: tuple = ()
    weights: dict | None = None
    baseline: dict | None = None
    problem: str | None = None


@dataclass
class Study:
    sizes: list = field(default_factory=list)
    old: list = field(default_factory=list)
    money: list = field(default_factory=list)
    entry_reasons: Counter = field(default_factory=Counter)
    transfer_reasons: Counter = field(default_factory=Counter)
    first_issues: Counter = field(default_factory=Counter)
    errors: list = field(default_factory=list)


def _one(reader, data, day):
    try:
        blocks = tuple(reader(data, first=day, through=day))
    except KeyError as error:
        if error.args == (day,):
            return None
        raise
    if not blocks:
        return None
    if len(blocks) != 1 or blocks[0]["day"] != day:
        raise ValueError("Нужен один блок на закрепленной дате")
    return blocks[0]


def freeze(data, first=FIRST, through=feed.LAST):
    plans = []
    for source in feed.jobs(data, first=first, through=through):
        job = {key: source[key] for key in ("day", "end", "keys", "ready", "links")}
        signal = _one(feed.signals, data, job["day"])
        if signal is None:
            plans.append(Plan(job, None, problem="MISSING_SIGNAL"))
            continue
        n = len(job["keys"])
        try:
            target = feed.equal(n, (0.0,) * n, 0.0)
            reference = (min(Fraction(1, 10), Fraction(4, 5 * n)),) * n if n else ()
            weights = target_weights(job, signal, target)
            unadjusted = target_weights(job, signal, reference)
        except ValueError:
            plans.append(Plan(job, signal, problem="STOP_TARGET"))
            continue
        plans.append(Plan(job, signal, target, weights, unadjusted))
    return plans


def _sizing(study, plan, frame):
    job = plan.job
    day, end = job["day"], job["end"]
    labels = job["keys"]
    meta = {"day": day, "end": end, "ready": job["ready"], "targets": len(labels)}
    unavailable = {
        "priced": None, "unpriced": None, "positive": None, "too_small": None,
        "quantity_comparisons": None, "changed_quantities": None, "positive_to_zero": None,
        "full_pricing": None,
    }
    problem = plan.problem or ("MISSING_ACCOUNT" if frame is None else None)
    if problem:
        study.sizes.append({**meta, "status": problem, **unavailable})
        study.errors.append({"day": day, "stage": "SIZE", "reason": problem})
        return None

    try:
        result = size(job, plan.signal, plan.target, CAPITAL, frame)
        before = budget(plan.signal, plan.baseline, frame, CAPITAL)
        entry = lots(plan.signal, plan.weights, frame)
        for label in labels:
            a = result["quantities"][label]
            b = before["quantities"][label]
            if (a is None) != (b is None) or (a is not None and a > b):
                raise ValueError("Несовместимый контроль количества")
        if sum((result[key] for key in ("whole", "unpriced", "buy_fee", "reserve")), ZERO) != 1:
            raise ValueError("Невязка бюджета")
    except ValueError:
        study.sizes.append({**meta, "status": "STOP_SIZE", **unavailable})
        study.errors.append({"day": day, "stage": "SIZE", "reason": "STOP_SIZE"})
        return None

    quantities = result["quantities"]
    priced = [key for key in labels if quantities[key] is not None]
    unknown = [key for key in labels if quantities[key] is None]
    changes = [key for key in priced if quantities[key] != before["quantities"][key]]
    for key in unknown:
        reason = entry[key]["reason"]
        study.entry_reasons[reason] += 1
        study.first_issues["ENTRY", day, frame["span"][1], reason] += 1
    full = bool(labels) and not unknown
    study.sizes.append({
        **meta, "status": "CASH_ONLY" if not labels else "PARTIAL" if unknown else "OK",
        "priced": len(priced), "unpriced": len(unknown),
        "positive": sum(quantities[k] > 0 for k in priced),
        "too_small": sum(quantities[k] == 0 for k in priced),
        "quantity_comparisons": len(priced), "changed_quantities": len(changes),
        "positive_to_zero": sum(quantities[k] == 0 for k in changes), "full_pricing": full,
    })
    study.money.append({
        "day": day, "full_pricing": full,
        **{key: result[key] for key in ("cash", "unpriced", "rounding", "whole", "buy_fee", "reserve")},
        **{f"baseline_{key}": before[key] for key in ("cash", "unpriced", "rounding", "whole")},
        "changed_quantities": len(changes),
        "lost_arithmetic_shares": sum(before["quantities"][k] - quantities[k] for k in changes),
        "positive_to_zero": sum(quantities[k] == 0 for k in changes),
        "old_common_known_sum": None, "old_common_complete": None, "old_marked": 0,
    })
    return result


def _path_row(study, plan, next_plan, frame, following, index, sized):
    job = plan.job
    day, end = job["day"], job["end"]
    sessions, indices = index
    edge = None if end == feed.END else sessions[indices[end] + 1]
    meta = {"day": day, "end": end, "common_session": edge}
    fields = (
        "positive", "linked", "unlinked", "unclassified_next",
        "unchanged", "unchanged_linked", "unchanged_unlinked", "adjusted", "adjusted_linked",
        "path_unknown", "path_stop", "censored", "old_known_at_common", "old_unknown_at_common",
        "old_known_at_cutoff", "whole_old_package_known", "whole_targets_known",
    )
    if sized is None:
        study.old.append({**meta, "frame_status": "SIZE_UNAVAILABLE", **dict.fromkeys(fields)})
        return
    quantities = {key: q for key, q in sized["quantities"].items() if q is not None and q > 0}
    totals = Counter(positive=len(quantities))
    path_reason = "NO_POSITIVE_QUANTITY"
    evidence = None
    if quantities:
        try:
            evidence, path_reason = holding_input(day, end, frame, following, index)
        except ValueError:
            path_reason = "STOP_OLD_FRAME"
            study.errors.append({"day": day, "stage": "HOLD", "reason": path_reason})

    known_sum = ZERO
    linked_keys = set(next_plan.job["links"].values()) if next_plan is not None else set()
    for ticker, quantity in quantities.items():
        link = "unclassified_next" if next_plan is None else "linked" if ticker in linked_keys else "unlinked"
        totals[link] += 1
        holding = Holding("UNKNOWN", path_reason)
        if evidence is not None:
            expected, older, newer, actions = evidence
            key = plan.signal["members"][ticker]["cusip"]
            try:
                holding = assess_holding(
                    day, end, key, quantity, expected, older.get(key, []),
                    newer.get(key, []), actions, path_reason,
                )
            except ValueError:
                holding = Holding("STOP", "STOP_OLD_POSITION")
                totals["path_stop"] += 1
                study.errors.append({"day": day, "stage": "HOLD", "reason": holding.reason})
        elif path_reason == "STOP_OLD_FRAME":
            holding = Holding("STOP", path_reason)
            totals["path_stop"] += 1
        issue = holding.first_reason or (
            holding.reason if holding.transfer in ("UNKNOWN", "STOP") else None
        )
        if issue:
            study.first_issues["OLD_PATH", day, holding.first_day, issue] += 1

        study.transfer_reasons[holding.reason] += 1
        if edge is None:
            totals["censored"] += 1
            if holding.old_value is not None:
                totals["old_known_at_cutoff"] += 1
            continue
        if holding.transfer == "UNCHANGED":
            totals["unchanged"] += 1
            if link != "unclassified_next":
                totals[f"unchanged_{link}"] += 1
        elif holding.transfer == "ADJUSTED":
            totals["adjusted"] += 1
            totals["adjusted_linked"] += link == "linked"
        elif holding.transfer == "UNKNOWN":
            totals["path_unknown"] += 1

        if holding.old_value is not None:
            totals["old_known_at_common"] += 1
            known_sum += holding.old_value
        else:
            totals["old_unknown_at_common"] += 1

    whole = edge is not None and totals["positive"] > 0 and not totals["old_unknown_at_common"]
    values = {key: totals[key] for key in fields} | {
        "whole_old_package_known": None if edge is None else whole,
        "whole_targets_known": None if edge is None else whole and sized["unpriced"] == 0,
    }
    study.old.append({**meta, "frame_status": path_reason, **values})
    money = study.money[-1]
    if totals["old_known_at_common"]:
        money["old_common_known_sum"] = known_sum
        money["old_common_complete"] = whole
        money["old_marked"] = totals["old_known_at_common"]


def analyze(data, first=FIRST, through=feed.LAST):
    study = Study()
    plans = freeze(data, first, through)
    days = feed.DAYS[feed.DAYS.index(first):feed.DAYS.index(through) + 1]
    if tuple(plan.job["day"] for plan in plans) != days:
        raise ValueError("Пропущено задание на календаре")
    sessions = calendar(feed.END)

    def account(end):
        try:
            return _one(feed.accounts, data, end)
        except ValueError:
            study.errors.append({"day": end, "stage": "ACCOUNT", "reason": "STOP_ACCOUNT_BLOCK"})
            return None

    frames = {}
    for offset, plan in enumerate(plans):
        next_plan = plans[offset + 1] if offset + 1 < len(plans) else None
        end = plan.job["end"]
        frame = None
        if end in frames:
            frame = frames.pop(end)
        elif plan.problem is None:
            frame = account(end)
        sized = _sizing(study, plan, frame)
        following = None
        if sized is not None and end != feed.END and any(q for q in sized["quantities"].values()):
            next_end = NEXT_CLOSE[end]
            following = frames[next_end] = account(next_end)
        _path_row(study, plan, next_plan, frame, following, sessions, sized)
    return study


def main(root, output, data):
    from r131.results.sol_4.report import publish

    study = analyze(data)
    if len(study.sizes) != 137 or len(study.old) != 137:
        raise ValueError("Нужны все 137 срезов")
    prefix = analyze(data, first=FIRST, through=FIRST)
    if study.sizes[0] != prefix.sizes[0]:
        raise ValueError("Количество первого среза изменилось на коротком наборе")
    output.mkdir(parents=True, exist_ok=True)
    publish(root, output, study)


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    main(root, output, data)
