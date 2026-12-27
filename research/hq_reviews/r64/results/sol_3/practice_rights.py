"""Стенд очереди прав без формирования заявок или рыночного счета"""

from copy import deepcopy

BASE_CASH = 100_000_000_000
FIXTURE_MARK = 10_000


def account(model, date, stock=None, rights=None, credited=0):
    shares = dict(stock or {})
    claims = deepcopy(rights or [])
    marks = {sid: FIXTURE_MARK for sid in shares}
    free = BASE_CASH + credited
    nav = free + sum(qty * FIXTURE_MARK * 10_000 for qty in shares.values()) + sum(r["amount_micro"] for r in claims)
    return dict(model=model, date=date, stock=shares, marks_cents=marks, cash_micro=free, nav_micro=nav, unsettled=[], rights=claims)


def request(example, model, date, state):
    window = next(w for w in example.windows if date in w["days"])
    signal = window["signal"]
    actions, _ = example.session(signal, date)
    return dict(op="rights", model=model, signal=signal, date=date, days=list(example.days), account=state, **actions)


def examples(practice, process, rules):
    example = practice.Example()
    flows, windows, terminal = [], [], []
    for model in ("E", "C"):
        state = account(model, practice.START)
        credited = 0
        for i, window in enumerate(example.windows):
            opening, closing = window["days"][0], window["days"][-1]
            earned = paid = earned_count = paid_count = 0
            for day in window["days"]:
                incoming = state["stock"]
                upstream = request(example, model, day, state)
                result = process(upstream)
                if result["status"] != "OK":
                    issue = result["issues"][0]
                    raise rules.ContractError(result["status"], f"{model}/{day}/{issue['key']}", issue["reason"])
                outgoing = incoming
                if day == opening and model == "E":
                    outgoing = {practice.IDS[0]: 10, practice.IDS[15 + i % 2]: 7}
                for action in ("earned", "paid"):
                    for row in result[action]:
                        sid = row["security_id"]
                        flows.append(dict(model=model, signal=window["signal"], date=day, action=action.upper(), **row,
                                          shares_before=incoming.get(sid, 0), shares_after=outgoing.get(sid, 0)))
                earned += result["earned_micro"]
                paid += result["paid_micro"]
                earned_count += len(result["earned"])
                paid_count += len(result["paid"])
                credited += result["paid_micro"]
                before = sum(r["amount_micro"] for r in state["rights"])
                after = sum(r["amount_micro"] for r in result["rights"])
                rules.require(before + result["earned_micro"] == result["paid_micro"] + after,
                              f"{model}/{day}", "PRACTICE_RIGHTS_ROLL_FORWARD")
                state = account(model, day, outgoing, result["rights"], credited)
            windows.append(dict(model=model, signal=window["signal"], first=opening, last=closing,
                                sessions=len(window["days"]), earned_count=earned_count, paid_count=paid_count,
                                earned_micro=earned, paid_micro=paid, outstanding_count=len(state["rights"]),
                                outstanding_micro=sum(r["amount_micro"] for r in state["rights"])))
        terminal.extend(dict(model=model, date=state["date"], **row) for row in state["rights"])
    return flows, windows, terminal


def tamper_checks(practice, process):
    example = practice.Example()
    original = request(example, "E", "2020-02-03", account("E", "2020-01-31", {practice.IDS[15]: 7}))
    sid = original["events"][0]["security_id"]
    result = process(original)
    cases = []
    for kind in ("INTACT", "MISSING_EVENT", "MISSING_EVENT_AND_COVERAGE", "FALSE_NO_SOURCE_ROW"):
        changed = deepcopy(original)
        if kind != "INTACT":
            changed["events"] = []
        if kind == "MISSING_EVENT_AND_COVERAGE":
            changed["coverage"] = [row for row in changed["coverage"] if row["security_id"] != sid]
        elif kind == "FALSE_NO_SOURCE_ROW":
            changed["coverage"] = [dict(row, event_rows="0", source_observation="NO_SOURCE_ROW")
                                   if row["security_id"] == sid else row for row in changed["coverage"]]
        response = process(changed)
        issue = next(iter(response.get("issues", [])), {})
        digest = response.get("coverage_sha256")
        cases.append(dict(case=kind, status=response["status"], key=issue.get("key", ""), reason=issue.get("reason", ""),
                          earned_micro=response.get("earned_micro", "UNKNOWN"), coverage_sha256=digest or "UNKNOWN",
                          matches_independent_input_digest=(digest == result["coverage_sha256"]) if digest else "UNKNOWN"))
    return cases
