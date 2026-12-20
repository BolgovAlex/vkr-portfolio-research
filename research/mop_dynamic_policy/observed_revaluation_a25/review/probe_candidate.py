"""Mutation checks against the A25 implementation, no trading calls."""
from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from independent import collect, sources


def demand(test, key):
    if not test:
        raise RuntimeError(key)


def rejected(func, what):
    try:
        func()
    except ValueError:
        return
    raise RuntimeError((what, "mutation silently accepted"))


def execute(repo, module):
    sys.path.insert(0, str(module))
    from cash_a25 import cash_bridge, ledger_evidence
    from inputs_a25 import archived_packets, calendar, join_trade, market_scope
    from market_inputs import load_market
    raw = sources(repo)
    _, _, _, _, _, lines = collect(raw)
    session, planned, clearing = calendar(raw)
    packets, books, _ = archived_packets(raw, session, planned)
    signal_keys, daily_keys, held = market_scope(packets, books, session)
    current, close, market_events = load_market(raw, signal_keys, daily_keys, held)

    model, date, old_day, sid, hold, order, _, mark, limit, *_ = next(
        x for x in lines if x[5] and not x[6])
    saved = {
        "security_id": sid, "held": str(hold), "sent": str(order), "mark": str(D(mark.numerator) / D(mark.denominator)),
        "limit": str(D(limit.numerator) / D(limit.denominator)),
    }
    submission = (sid, order, saved["limit"])
    archive = dict(signed_order=str(order), archive_units_at_signal=str(hold),
                   archived_fill="0", archive_fill_status="no_archived_fill")
    observed = join_trade(saved, submission, None, archive)
    demand(observed.qty == 0 and observed.price is None and observed.fee == 0, "missing fill is a refusal")
    rejected(lambda: join_trade(saved, submission, (old_day, sid, order, saved["limit"], "0"), archive),
             "injected fill on refusal")
    print("PASS archived refusal cannot turn into an execution")

    model, date, old_day, sid, hold, order, qty, mark, limit, price, fee = next(x for x in lines if x[6])
    dec = lambda n: D(n.numerator) / D(n.denominator)
    saved = dict(security_id=sid, held=str(hold), sent=str(order), mark=str(dec(mark)), limit=str(dec(limit)))
    submission = (sid, order, saved["limit"])
    archive = dict(signed_order=str(order), archive_units_at_signal=str(hold),
                   archived_fill=str(qty), archive_fill_status="full")
    rejected(lambda: join_trade(saved, submission, (old_day, sid, qty, dec(price), 2 * dec(fee)), archive),
             "duplicate fee")
    print("PASS exact transaction fee, doubled commission rejected")

    ca = next(p for p in packets if p.model == "H" and p.execution == "2020-08-03")
    book = books[ca.model]
    def rederive(events, packet, book):
        return ledger_evidence(book, events, session, clearing, {packet.signal, packet.execution})
    ev = rederive(market_events, ca, book)
    claims = [c for c in ev.claims if c.ex == ca.execution and c.sid == "CUSIP.205887102"]
    demand(len(claims) == 1 and claims[0].units == 268 and claims[0].value == D("56.95"),
           "same-day entitlement from pre-trade holdings")
    demand(claims[0].sid not in ev.positions[ca.execution], "ex-day sale does not remove claim")
    mutated = deepcopy(market_events)
    mutated[(ca.execution, claims[0].sid)] = {
        **mutated[(ca.execution, claims[0].sid)], "kind": "UNKNOWN", "reason": "review_unknown_event",
    }
    bad = rederive(mutated, ca, book)
    _, _, why = cash_bridge(ca, bad, D(0), D(0))
    demand("review_unknown_event" in why, "missing ex terms stop the dependent layer")
    mutated_split = deepcopy(market_events)
    mutated_split[(ca.execution, claims[0].sid)] = {
        **mutated_split[(ca.execution, claims[0].sid)], "kind": "splits", "ratio": D(2), "amount": D(0),
    }
    _, _, why = cash_bridge(ca, rederive(mutated_split, ca, book), D(0), D(0))
    demand("unconfirmed_split_or_fill_basis" in why, "same-day split and archived fill basis")
    print("PASS ex before sale, unknown event and split with fill stop dependent layer")

    fe = next(p for p in packets if p.model == "H" and p.signal == "2020-02-28")
    fe_claim = [x for x in rederive(market_events, fe, books["H"]).claims if x.payable == "2020-03-01"]
    demand(len(fe_claim) == 1 and fe_claim[0].posted == "2020-03-02" and fe_claim[0].value == D("68.64"),
           "Sunday scheduled pay maps to first session")
    print("PASS dated entitlement payment on first session after a weekend")


if __name__ == "__main__":
    execute(Path(sys.argv[1]), Path(sys.argv[2]))
