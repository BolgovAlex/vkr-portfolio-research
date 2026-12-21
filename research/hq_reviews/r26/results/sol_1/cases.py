"""Искусственные состояния для проверки решения вне короткого примера"""

from dataclasses import dataclass
from fractions import Fraction

from checks import EARLY
from decision import MODELS, Refusal, prepare


PFE = "CUSIP.717081103"
FE = "CUSIP.337932107"
CASE_FIELDS = ("case", "model", "signal", "security_id", "held_shares", "inventory_complete",
               "source_admission", "expected", "observed", "included", "positions", "reason", "match")


@dataclass(frozen=True)
class Case:
    name: str
    model: str
    signal: str
    expected: str = "PASS"
    security_id: str = ""
    quantity: str = "0"
    complete: bool = True
    included: bool = False


def examples(cuts):
    for signal in cuts:
        if signal not in EARLY:
            for model in MODELS:
                yield Case("independent_empty_inventory", model, signal)
    yield Case("pfe_known_zero", "H", "2020-11-30", security_id=PFE)
    yield Case("pfe_positive", "H", "2020-11-30", "UNKNOWN", PFE, "7")
    yield Case("pfe_unknown_quantity", "H", "2020-11-30", "UNKNOWN", PFE, "")
    yield Case("pfe_inventory_incomplete", "H", "2020-11-30", "UNKNOWN", PFE, complete=False)
    yield Case("fe_exit_after_unfilled_sale", "H", "2020-02-28", security_id=FE, quantity="7", included=True)
    yield Case("fe_same_remainder_next_signal", "H", "2020-03-31", security_id=FE, quantity="7", included=True)


def exercise(case, cut):
    cash, pending, rights = map(Fraction, ("1000.01", "17.83", "3.17"))
    quote = next((row for row in cut.marks if row["security_id"] == case.security_id), None)
    nav = cash + pending + rights
    if quote is not None and quote["admission"] == "CONDITIONAL" and case.quantity:
        nav += Fraction(quote["mark_usd"]) * int(case.quantity)
    state = dict(model=case.model, signal=case.signal, nav_usd=str(nav), settled_usd=str(cash),
                 unsettled_usd=str(pending), rights_usd=str(rights))
    positions = ()
    if case.security_id and case.complete:
        positions = (dict(model=case.model, signal=case.signal, security_id=case.security_id,
                          held_shares=case.quantity),)

    included, count, reason = False, 0, ""
    expected_key = (case.model, case.signal, case.security_id) if case.complete else (case.model, case.signal)
    try:
        own = prepare(state, positions, inventory_complete=case.complete,
                      inventory_as_of_utc=f"{case.signal}T23:00:00+00:00", window=cut.window,
                      universe=cut.universe, marks=cut.marks)
    except Refusal as err:
        observed, reason = err.status, str(err)
        match = case.expected == observed and err.key == expected_key
    else:
        observed = "PASS"
        count = len(own.holdings)
        included = any(row["security_id"] == case.security_id for row in own.holdings)
        match = observed == case.expected and included == case.included and count == 16 + int(case.included)
        if included:
            row = next(row for row in own.holdings if row["security_id"] == case.security_id)
            match = match and row["held_shares"] == case.quantity and row["mark_usd"] == quote["mark_usd"]
    return dict(case=case.name, model=case.model, signal=case.signal, security_id=case.security_id,
                held_shares=case.quantity if case.security_id and case.complete else "",
                inventory_complete=int(case.complete), source_admission=quote["admission"] if quote else "",
                expected=case.expected, observed=observed, included=int(included), positions=count,
                reason=reason, match=int(match))
