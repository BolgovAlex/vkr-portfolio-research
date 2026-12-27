"""Проверка датированных исходных строк и отдельный вымышленный пример учета"""

from copy import deepcopy

import adapter


def validate_controls(root, manifest):
    feed = adapter.load_source("r69_pinned_feed", root / "research/hq_reviews/r69/feed.py")
    rows = []
    for path in feed.PATHS:
        source = feed.Feed(path)
        for day, case in sorted(manifest["cases"].items()):
            signal, sid = case["signal"], case["security_id"]
            actions, _, pair = source.inputs(signal, day)
            response = adapter.validate(actions, pair)
            if response != {"status": "OK"}:
                raise ValueError(f"{path}/{signal}/{day}/{sid}: {response}")
            original = pair["original"]["event"]
            rows.append(dict(path=path, signal=signal, date=day, security_id=sid,
                             universe_rows=len(actions["universe"]), coverage_rows=len(actions["coverage"]),
                             event_rows=len(actions["events"]), actions_sha256=feed.digest(actions),
                             pair_sha256=feed.digest(pair), validation_status=response["status"],
                             source_event_status=original["usability"], planned_amount_usd=original["cash_per_share_usd"],
                             planned_date=original["scheduled_date"], actual_payment=original["actual_payment"],
                             actual_spendability=original["cash_available"]))
    return rows


def fixture():
    source = adapter.load_source("r67_synthetic_controls_for_r69", adapter.HQ / "r67/control_case.py")
    example = source.Example()
    sessions = {day: {"signal": window["signal"], "pair": None} for window in example.windows for day in window["days"]}
    for day, case in example.cases.items():
        signal = case["signal"]
        actions, prices, pair = example.inputs(signal, day)
        if prices["execution"] or prices["settlement"]:
            raise ValueError(day)
        sessions[day].update(actions=adapter.previous.digest(actions), pair=adapter.previous.digest(pair))
    return example, dict(sessions=sessions, cases=deepcopy(example.cases))


def rights_request(example, date, model="E", stock=None, rights=None, unsettled=None, cash=1_000_000_000, data=None):
    signal = next(w["signal"] for w in example.windows if date in w["days"])
    i = example.days.index(date)
    prior = example.days[i - 1] if i else signal
    held = {} if stock is None else stock
    queue = [] if rights is None else rights
    pending = [] if unsettled is None else unsettled
    marks = {sid: example.price(sid, prior) for sid in held}
    nav = cash + sum(held[sid] * marks[sid] * 10_000 for sid in held)
    nav += sum(r["amount_micro"] for r in queue + pending)
    account = dict(model=model, date=prior, cash_micro=cash, stock=held, rights=queue,
                   unsettled=pending, marks_cents=marks, nav_micro=nav)
    actions = example.inputs(signal, date)[0] if data is None else data
    return dict(op="rights", model=model, signal=signal, date=date, days=example.days, account=account, **actions)


def solve_case(example, manifest, day, quantity):
    case = example.cases[day]
    signal, sid = case["signal"], case["security_id"]
    actions, _, pair = example.inputs(signal, day)
    prepared = adapter._prepare(actions, pair, quantity, manifest, "SYNTHETIC_ONLY")
    if prepared["status"] != "OK":
        raise ValueError(prepared)
    model, stock = ("E", {sid: quantity}) if quantity else ("C", {})
    answer = adapter.process(rights_request(example, day, model=model, stock=stock, data=prepared["data"]))
    if answer["status"] != "OK":
        raise ValueError(answer)
    return sid, model, prepared, answer


def example_rows():
    example, manifest = fixture()
    first, middle, late = sorted(example.cases)
    output = []

    def capture(step, date, sid, model, held, applied, result):
        if result["status"] != "OK":
            raise ValueError(result)
        earned, paid, remaining = (sum(r["amount_micro"] for r in result[field] if r["security_id"] == sid)
                                   for field in ("earned", "paid", "rights"))
        output.append(dict(step=step, date=date, security_id=sid, model=model, quantity_before=held,
                           applied=applied, rights_status=result["status"], earned_micro=earned,
                           paid_micro=paid, remaining_micro=remaining,
                           actual_spendability=result["actual_spendability"]))

    sid, model, prepared, earned = solve_case(example, manifest, first, 7)
    capture("ACCRUAL", first, sid, model, 7, prepared["applied"], earned)
    first_index = example.days.index(first)
    sale, after = example.days[first_index + 1:first_index + 3]
    release = example.days[first_index + 4]
    proceeds = 7 * example.price(sid, sale) * 10_000
    pending = [dict(security_id=sid, origin=sale, release=release, amount_micro=proceeds)]
    held_right = adapter.process(rights_request(example, after, rights=earned["rights"], unsettled=pending))
    capture("AFTER_SALE", after, sid, model, 0, False, held_right)
    planned, = {r["planned"] for r in earned["rights"]}
    paid = adapter.process(rights_request(example, planned, rights=held_right["rights"], cash=1_000_000_000 + proceeds))
    capture("PAID_AFTER_SALE", planned, sid, model, 0, False, paid)

    sid, model, prepared, zero = solve_case(example, manifest, middle, 0)
    capture("NO_POSITION", middle, sid, model, 0, prepared["applied"], zero)

    sid, model, prepared, outside = solve_case(example, manifest, late, 3)
    capture("ACCRUAL_OUTSIDE_PAYMENT_HORIZON", late, sid, model, 3, prepared["applied"], outside)
    end = example.days[-1]
    remaining = adapter.process(rights_request(example, end, stock={sid: 3}, rights=outside["rights"]))
    capture("STILL_OPEN_AT_HORIZON", end, sid, model, 3, False, remaining)
    return output
