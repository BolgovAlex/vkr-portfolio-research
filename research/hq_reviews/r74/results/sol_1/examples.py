"""Вымышленные срезы и независимая сверка с функциями R58"""

from copy import deepcopy
from fractions import Fraction as F
from importlib.util import module_from_spec, spec_from_file_location
import sys
from typing import Any

from adapter import CENT_MICRO, process
from layout import require


SIGNAL, NEXT = "2030-01-31", "2030-02-01"
ACTIVE = tuple(f"SYNTHETIC_{i:02}" for i in range(1, 17))
A, B = ACTIVE[:2]
EXIT = "SYNTHETIC_EXIT"
NEW = "SYNTHETIC_NEW"
UNUSED = "SYNTHETIC_UNUSED"
IGNORED = "SYNTHETIC_IGNORED"
CASH, PENDING, RIGHTS = 7_000_000_000, 1_000_000_000, 800_000_000
SOURCE = "research/hq_reviews/r58/results/sol_1/adapter.py"


def new_state(include_exit=True, scale=F(1), monetary=True) -> dict[str, Any]:
    p = int(10_000*scale)
    held = {A: 8, B: 4, EXIT: 2 if include_exit else 0}
    rows = [dict(security_id=sid, active=True, held=held.get(sid, 0), mark_cents=p,
                 prior_cents=p if sid in held else None) for sid in ACTIVE]
    px = int(7000*scale)
    rows.extend([
        dict(security_id=EXIT, active=False, held=held[EXIT], mark_cents=px, prior_cents=px if include_exit else None),
        dict(security_id=UNUSED, active=False, held=0, mark_cents=None, prior_cents=None),
        dict(security_id=IGNORED, active=False, held=0, mark_cents=p, prior_cents=None),
    ])
    free, pending, rights = (CASH, PENDING, RIGHTS) if monetary else (0, 0, 0)
    equity = CENT_MICRO * (held[A]*p + held[B]*p + held[EXIT]*px)
    return dict(
        scope="SYNTHETIC_ONLY", op="decision_marks", model="M", signal=SIGNAL, rows=rows,
        cash_micro=free, pending_micro=pending, rights_micro=rights, nav_micro=free+pending+rights+equity,
    )


def stock_row(query, sid):
    return next(row for row in query["rows"] if row["security_id"] == sid)


def make_cases() -> dict[str, dict[str, Any]]:
    cases = {"complete": new_state()}
    alt = deepcopy(cases["complete"])
    stock_row(alt, ACTIVE[-1])["active"] = False
    alt["rows"].append(dict(security_id=NEW, active=True, held=0, mark_cents=12_345, prior_cents=None))
    cases["new_active_without_prior"] = alt
    alt = deepcopy(cases["complete"])
    stock_row(alt, EXIT)["active"] = True
    stock_row(alt, ACTIVE[-1])["active"] = False
    cases["reentry_already_held"] = alt
    alt = deepcopy(cases["complete"])
    for row in alt["rows"]:
        row.update(held=0, prior_cents=None)
    alt["nav_micro"] = CASH+PENDING+RIGHTS
    cases["zero_holdings"] = alt
    for name, sid, field in (
        ("missing_active_without_holding", ACTIVE[-1], "mark_cents"),
        ("missing_held_exit_mark", EXIT, "mark_cents"),
        ("missing_held_prior", A, "prior_cents"),
    ):
        alt = deepcopy(cases["complete"])
        stock_row(alt, sid)[field] = None
        cases[name] = alt
    cases["double_rights"] = dict(cases["complete"], cash_micro=CASH+RIGHTS)
    cases["nav_omits_pending"] = dict(cases["complete"], nav_micro=cases["complete"]["nav_micro"]-PENDING)
    cases["nav_missing"] = dict(cases["complete"], nav_micro=None)
    cases["missing_active_row"] = dict(cases["complete"], rows=[
        row for row in cases["complete"]["rows"] if row["security_id"] != ACTIVE[-1]
    ])
    alt = deepcopy(cases["complete"])
    stock_row(alt, A)["mark_cents"] += 1
    stock_row(alt, B)["mark_cents"] -= 2
    require(sum(row["held"]*(row["mark_cents"]-row["prior_cents"]) for row in alt["rows"] if row["held"]) == 0,
            "synthetic/mark_sum", "суммарная стоимость в примере сдвига изменилась")
    cases["one_cent_same_aggregate"] = alt
    return cases


def open_r58(root):
    name = "_r74_sol1_r58"
    spec = spec_from_file_location(name, root / SOURCE)
    require(spec is not None and spec.loader is not None, "R58/import", "модуль не найден")
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def usd_text(cents):
    return f"{cents//100}.{cents%100:02d}"


def r58_check(query, native):
    """Вызвать только проверку состава, собственного счета и отметок"""
    universe, marks, holdings, prior_marks = [], [], {}, {}
    rank = 0
    for row in query["rows"]:
        sid, member, held = (row[key] for key in ("security_id", "active", "held"))
        require(sid.startswith("SYNTHETIC"), "R58/synthetic", "для сверки допустим только вымышленный выпуск")
        rank += int(member)
        key = dict(signal=query["signal"], security_id=sid, active=str(int(member)), ordinal=str(rank) if member else "")
        universe.append(key)
        price = row["mark_cents"]
        known = price is not None
        marks.append(dict(
            **key, next_session=NEXT, source_next_session=NEXT, signal_at_utc=query["signal"]+"T23:00:00+00:00",
            nominal_mark_admitted=str(int(known)), admission="CONDITIONAL" if known else "UNKNOWN",
            mark_status="conditional_nominal_close" if known else "synthetic_missing", mark_usd=usd_text(price) if known else "",
        ))
        if held:
            holdings[sid] = held
            prior_marks[sid] = row["prior_cents"]
    ledger = dict(
        model=query["model"], date=query["signal"], cash_micro=query["cash_micro"], nav_micro=query["nav_micro"],
        stock=holdings, marks_cents=prior_marks,
        unsettled=[dict(security_id=A, origin=SIGNAL, release=NEXT, amount_micro=query["pending_micro"])],
        rights=[dict(security_id=B, origin=SIGNAL, planned=NEXT, amount_micro=query["rights_micro"])],
    )
    try:
        market = native.signal_inputs(query["signal"], universe, marks)
        account = native.closed_account(ledger, query["model"], query["signal"])
        usable, issues, diagnostics = native.decision_marks(market, account, "SYNTHETIC")
    except native.Refusal as error:
        return dict(status=error.status, reason=error.issue["reason"])
    if issues:
        return dict(status="UNKNOWN", reason=issues[0]["reason"])
    equity = account.nav - account.cash - account.unsettled - account.rights
    return dict(status="OK", active_ids=list(market.active), exits=sorted(holdings.keys()-set(market.active)),
                marks_cents={sid: mark.cents for sid, mark in usable.items()}, equity_micro=equity,
                unused_missing_marks=len(diagnostics))


def synthesized_examples(native):
    probes = make_cases()
    expected = {
        "complete": ("OK", "OK"), "new_active_without_prior": ("OK", "OK"),
        "reentry_already_held": ("OK", "OK"), "zero_holdings": ("OK", "OK"),
        "missing_active_without_holding": ("UNKNOWN", "UNKNOWN"), "missing_held_exit_mark": ("UNKNOWN", "UNKNOWN"),
        "missing_held_prior": ("UNKNOWN", "STOP"), "double_rights": ("STOP", "STOP"),
        "nav_omits_pending": ("STOP", "STOP"), "nav_missing": ("UNKNOWN", "STOP"), "missing_active_row": ("UNKNOWN", "UNKNOWN"),
        "one_cent_same_aggregate": ("STOP", "STOP"),
    }
    all_cases, evidence = {}, []
    for name, query in probes.items():
        response = process(query)
        reference = r58_check(query, native)
        require((response["status"], reference["status"]) == expected[name], f"synthetic/{name}", "статус расходится с ожидаемым")
        if response["status"] == "OK":
            fields = ("active_ids", "exits", "equity_micro", "marks_cents")
            require(all(response[key] == reference[key] for key in fields), f"synthetic/{name}", "результат расходится с R58")
        all_cases[name] = dict(request=query, response=response, r58_reference=reference)
        evidence.append(dict(
            scope="SYNTHETIC_ONLY", case=name, status=response["status"], r58_status=reference["status"],
            reported_nav_micro=query["nav_micro"], equity_micro=response.get("equity_micro"),
            exits=" ".join(response.get("exits", [])), reason=response.get("reason"),
            r58_reason=reference.get("reason"), r58_unused_mark_diagnostics=reference.get("unused_missing_marks"),
        ))
    good = all_cases["complete"]
    return dict(request=good["request"], response=good["response"]), all_cases, evidence


def weights():
    output = []
    for monetary in (True, False):
        baseline = new_state(False, F(1), monetary)
        a = CENT_MICRO * stock_row(baseline, A)["held"] * stock_row(baseline, A)["prior_cents"]
        b = CENT_MICRO * stock_row(baseline, B)["held"] * stock_row(baseline, B)["prior_cents"]
        d = sum(baseline[field] for field in ("cash_micro", "pending_micro", "rights_micro"))
        for scale in (F(1), F(3, 2), F(1, 2)):
            query = new_state(False, scale, monetary)
            answer = process(query)
            require(answer["status"] == "OK", "weights", "вымышленный срез не согласован")
            nav = query["nav_micro"]
            require(answer["equity_micro"] == scale*(a+b) and nav == d+scale*(a+b),
                    "weights", "отметки и собственный NAV расходятся")
            w, initial = scale*a/nav, F(a, d+a+b)
            delta = a*d*(scale-1) / ((d+scale*(a+b))*(d+a+b))
            require(w-initial == delta, "weights", "расходится точная разность начальных долей")
            output.append(dict(
                scope="SYNTHETIC_ONLY", case="FIXED_MONEY" if monetary else "STOCK_ONLY", scale=scale,
                cash_micro=query["cash_micro"], pending_micro=query["pending_micro"], rights_micro=query["rights_micro"],
                equity_micro=answer["equity_micro"], nav_micro=nav, a_micro=scale*a, b_micro=scale*b,
                a_over_b=F(a, b), weight_a=w, weight_b=scale*b/nav, stale_weight_a=initial, weight_change_a=delta,
                stale_implied_value_a_micro=initial*nav, stale_value_error_a_micro=scale*a-initial*nav,
            ))
    return output
