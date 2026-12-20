"""Compare the implementation with an independently reconstructed A25 ledger."""
from collections import Counter, defaultdict
import csv
import hashlib
import json
from fractions import Fraction as F
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from independent import compute, sources


def demand(ok, label):
    if not ok:
        raise ValueError(label)


def equal(got, expected, label):
    demand(got is not None and F(got) == F(expected), (label, got, expected))


def label(previous, current):
    if previous is None:
        return "initial_excess" if current < 0 else "within"
    return ("new_excess" if current < 0 else "within") if previous >= 0 else (
        "continuing_excess" if current < 0 else "cured")


STAGES = dict(zip(("start", "quantities", "hq_marks_fee", "trade_price", "trade_price_fee", "close"),
                  ("start", "qty", "hq", "price", "fee", "close")))
PATH = ("start", "quantities", "trade_price", "trade_price_fee", "close")


def assert_transitions(transition, expected):
    ref = {}
    sid_set = expected["stages"]["start"]["individual"].keys()
    for name in ("stocks_80pct", "any_issue_10pct", *sorted(sid_set)):
        prior = None
        for stage in PATH:
            st = expected["stages"][STAGES[stage]]
            current = F(st["total"] if name == "stocks_80pct" else
                        st["name"] if name == "any_issue_10pct" else st["individual"][name])
            status = label(prior, current)
            if status != "within":
                ref[name, stage] = prior, current, status
            prior = current
    seen = set()
    for row in transition:
        name = row["security_id"] or row["constraint"]
        key = name, row["stage"]
        before, after, status = ref[key]
        demand(key not in seen and row["transition"] == status, (key, "transition", row))
        if before is None:
            demand(row["before_slack_usd"] is None and row["delta_slack_usd"] is None, (key, "transition opening"))
        else:
            equal(row["before_slack_usd"], before, (key, "prior same CUSIP"))
            equal(row["delta_slack_usd"], after - before, (key, "same CUSIP delta"))
        equal(row["after_slack_usd"], after, (key, "margin at crossing"))
        seen.add(key)
    demand(seen == ref.keys(), ("transition coverage", seen ^ ref.keys()))


def compare_files(src, peers, orders):
    output = src / "output"
    if not output.exists():
        return
    receipt = json.loads((output / "receipt.json").read_bytes())
    demand(receipt["submitted"] == 465 and receipt["filled"] == 442 and receipt["unfilled"] == 23
           and receipt["hq_observed_matches"] == 36 and receipt["closing_stop_rows"] == 0,
           "published receipt coverage")
    for filename, sha in receipt["outputs_sha256"].items():
        demand(hashlib.sha256((output / filename).read_bytes()).hexdigest() == sha, (filename, "SHA"))

    def read(name):
        with (output / name).open(newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))

    def key(row):
        return f"{row['model']} {row['signal']}"

    held = {(m, sig, ex, sid): q for m, sig, ex, sid, q, *_ in orders}
    lookup = {(m, sig, ex, sid): (q, sent, fill, mark, limit, price, fee)
              for m, sig, ex, sid, q, sent, fill, mark, limit, price, fee in orders if sent}
    observed = read("orders.csv")
    demand(len(observed) == len(lookup) == 465, "published orders count")
    for x in observed:
        r = lookup.pop(tuple(x[f] for f in ("model", "signal", "execution", "security_id")))
        for key_name, value in zip(("held_at_signal", "signed_order", "archived_fill", "signal_mark_usd",
                                    "order_limit_usd", "fill_price_usd", "commission_usd"), r, strict=True):
            if value is None:
                demand(x[key_name] == "", (key(x), key_name, "missing distinct from zero"))
            else:
                equal(x[key_name], value, (key(x), key_name))
        demand(x["status"] == ("full" if r[2] else "no_archived_fill"), (key(x), "serialized refusal"))


    expect = {(identity, stage): peers[identity]["stages"][st] for identity in peers for stage, st in STAGES.items()}
    for x in read("stages.csv"):
        k = key(x), x["stage"]
        b = expect.pop(k)
        demand(x["status"] == "exact" and x["execution"] == peers[k[0]]["execution"], (k, "stage support"))
        for a, v in (("nav_usd", "nav"), ("stocks_usd", "equity"),
                     ("risk_slack_usd", "total"), ("name_slack_usd", "name")):
            equal(x[a], b[v], (k, a))
        if b["equity"]:
            demand(x["worst_issue"] == b["worst"], (k, "worst fixed key"))
    demand(not expect, "serialized stages")

    for x in read("issues.csv"):
        k = key(x)
        sid = x["security_id"]
        old = None
        for period in PATH:
            st = peers[k]["stages"][STAGES[period]]
            slack = st["individual"][sid]
            equal(x[f"{period}_10pct_slack_usd"], slack, (k, sid, period))
            if old is not None:
                equal(x[f"{period}_change_in_slack_usd"], slack - old, (k, sid, period, "delta same issue"))
            old = slack
        held.pop(tuple(x[f] for f in ("model", "signal", "execution", "security_id")))
    demand(not held, "serialized held issues")

    trans = defaultdict(list)
    for x in read("transitions.csv"):
        for c in ("before_slack_usd", "after_slack_usd", "delta_slack_usd"):
            if not x[c]:
                x[c] = None
        trans[key(x)].append(x)
    for identity, x in peers.items():
        assert_transitions(trans[identity], x)
    demand(trans.keys() == peers.keys(), "transition table coverage")
    for x in read("summary.csv"):
        model, stage = x["model"], STAGES[x["stage"]]
        group = [r["stages"][stage] for k, r in peers.items() if model == "all_models" or k.startswith(model + " ")]
        for field in ("packets", "packets_exact"):
            demand(len(group) == int(x[field]), (model, stage, field))
        demand(x["packets_unknown"] == "0" and int(x["stock_excess_packets"]) == sum(x["total"] < 0 for x in group)
               and int(x["name_excess_packets"]) == sum(x["name"] < 0 for x in group)
               and int(x["issue_packet_excesses"]) == sum(sum(v < 0 for v in x["individual"].values()) for x in group),
               (model, stage, "published summary"))
    demand(not read("stops.csv"), "no dependent stops in pinned scope")
    demand(len(read("cash_events.csv")) == 28 and len(read("decomposition.csv")) == 36, "published bridges")
    print("PASS nine published files and serialized orders, stages, issue deltas, transitions, summary and cash")

def run(repo, src):
    raw = sources(repo)
    peers, original_orders = compute(raw)
    sys.path.insert(0, str(src))
    from cash_a25 import ledger_evidence
    from inputs_a25 import archived_packets, calendar, market_scope, read_inputs
    from market_inputs import load_market
    from math_a25 import evaluate, observed_metrics, replay_transitions
    auth, _ = read_inputs(repo)
    demand(auth == raw, "input bytes before parsing")
    sessions, next_day, clearing = calendar(raw)
    packets, books, _ = archived_packets(raw, sessions, next_day)
    selected, dates, held = market_scope(packets, books, sessions)
    admitted, closes, facts = load_market(raw, selected, dates, held)
    evidence = {k: ledger_evidence(b, facts, sessions, clearing, set(next_day) | set(next_day.values()))
                for k, b in books.items()}
    given = {(m, sig, session, sid): (held, q, filled, mark, limit, price, fee)
             for m, sig, session, sid, held, q, filled, mark, limit, price, fee in original_orders}
    transitions, issues, stage_rows, order_rows = 0, 0, 0, 0
    close_event_count = Counter()
    for p in packets:
        ref = peers[f"{p.model} {p.signal}"]
        result, opening, marks, positions, events, delta = evaluate(p, admitted, closes, evidence[p.model])
        for t in p.trades:
            row = (t.held, t.submitted, t.qty, t.mark, t.limit, t.price, t.fee)
            demand(row == given.pop((p.model, p.signal, p.execution, t.sid)), (p.model, p.signal, t.sid, "trade"))
            order_rows += t.submitted != 0
        for stage, x in result.items():
            r = ref["stages"][STAGES[stage]]
            demand(x["status"] == "exact", (p.model, p.signal, stage, x["reason"]))
            for a, b in (("nav_usd", "nav"), ("stocks_usd", "equity"),
                         ("risk_slack_usd", "total"), ("name_slack_usd", "name")):
                equal(x[a], r[b], (p.model, p.signal, stage, a))
            demand(all(F(x["name_slacks"].get(sid, F(x["nav_usd"]) / 10)) == value
                       for sid, value in r["individual"].items()), (p.model, p.signal, stage, "all issue margins"))
            demand(len(x["name_slacks"]) == len(r["individual"]) if stage != "close" else
                   len(x["name_slacks"]) == sum(s != r["nav"] / 10 for s in r["individual"].values()),
                   (p.model, p.signal, stage, "individual support"))
            if x["stocks_usd"]:
                demand(x["worst_issue"] == r["worst"], (p.model, p.signal, stage, "worst fixed key"))
            issues += len(r["individual"])
            stage_rows += 1
        for key, v in (("settled_usd", 0), ("pending_sales_usd", 1), ("rights_usd", 2)):
            equal(result["close"][key], ref["close_accounts"][v], (p.model, p.signal, key))
        for key, v in (("new_claim_usd", "accrual"), ("dividends_paid_usd", "payments"),
                       ("released_old_sales_usd", "settlements"), ("close_mark_effect_usd", "marked_change"),
                       ("actual_commission_usd", "fee"), ("execution_price_effect_usd", "trade_price_effect"),
                       ("actual_buy_cost_usd", "buys"), ("actual_sale_net_usd", "sale_net")):
            equal(delta[key], ref[v], (p.model, p.signal, key))
        observed = {(row["type"], row["security_id"], row["original_date"], row["payable_or_release"]):
                    F(row["amount_usd"]) for row in events}
        expected = {(kind, sid, source, payable): value
                    for kind, field in (("dividend_entitlement", "ex_rows"), ("dividend_payment", "payment_rows"),
                                        ("sale_settlement", "settlement_rows"))
                    for source, sid, value, payable in ref[field]}
        demand(observed == expected and len(observed) == len(events), (p.model, p.signal, "dated movements"))
        close_event_count.update(row["type"] for row in events)
        ts = replay_transitions(p, result, delta)
        assert_transitions(ts, ref)
        transitions += len(ts)
    demand(not given and stage_rows == 216 and order_rows == 465, "final coverage")
    print("PASS independent comparison", order_rows, "submissions", stage_rows, "stages", issues,
          "fixed-key margins", transitions, "threshold records")
    print("PASS dated movements", dict(sorted(close_event_count.items())))

    p = next(p for p in packets if p.model == "B" and p.signal == "2020-02-28")
    active = next(t for t in p.trades if t.qty > 0 and t.held + t.qty > 0)
    key = p.execution, active.sid
    loss = {**closes}
    loss.pop(key)
    evaluation, _, _, _, _, info = evaluate(p, admitted, loss, evidence[p.model])
    demand(evaluation["trade_price_fee"]["status"] == "exact" and evaluation["close"]["status"] == "UNKNOWN"
           and active.sid in evaluation["close"]["reason"] and info["missing_close_positions"] == 1,
           ("missing mark", key, evaluation["close"]))
    replacement = {**closes, key: {**closes[key], "price": active.price, "source": "archived_fill", "reason": "review"}}
    evaluation, _, _, _, _, info = evaluate(p, admitted, replacement, evidence[p.model])
    demand(evaluation["close"]["status"] == "UNKNOWN" and active.sid in evaluation["close"]["reason"],
           ("fill cannot stand for independent close", key))
    wrong = {**closes, key: {**closes[key], "price": closes[key]["price"] + 1}}
    evaluation, _, _, _, _, info = evaluate(p, admitted, wrong, evidence[p.model])
    demand(evaluation["close"]["status"] == "UNKNOWN"
           and F(info["close_stocks_diff_usd"]) == active.held + active.qty
           and F(info["close_nav_diff_usd"]) == active.held + active.qty, ("wrong date quote", key, info))
    print("PASS one missing held quote, price-of-fill provenance and a wrong dated close")

    idle = next(t for t in p.trades if not (t.held or t.qty or t.submitted))
    missing_idle = {**admitted}
    missing_idle.pop((p.signal, idle.sid))
    evaluation, opened, marked, left, _, info = evaluate(p, missing_idle, closes, evidence[p.model])
    demand(all(x["status"] == "exact" for x in evaluation.values()) and opened[idle.sid]["reason"] and
           not info["opening_reason"], "idle unsubmitted issue has no dependency")
    from verify import issue_rows
    serialized = issue_rows(p, evaluation, opened, marked, left)
    demand(any(x["security_id"] == idle.sid and x["signal_mark_reason"] for x in serialized),
           "idle missing quote survives serialization")

    old = next(t for t in p.trades if t.held and t.held + t.qty > 0)
    missing_signal = {**closes}
    missing_signal.pop((p.signal, old.sid))
    evaluation, opened, marked, left, _, info = evaluate(p, admitted, missing_signal, evidence[p.model])
    demand(all(x["status"] == "UNKNOWN" for k, x in evaluation.items() if k != "close") and
           evaluation["close"]["status"] == "exact" and info["opening_reason"],
           "dependent UNKNOWN with independent closing valuation")
    serialized = issue_rows(p, evaluation, opened, marked, left)
    demand(all(x["close_change_in_slack_usd"] is None for x in serialized) and
           not replay_transitions(p, evaluation, info), "no transition claimed across UNKNOWN")
    print("PASS idle and active missing signal quotes stay local, closing cash and NAV independently exact")
    compare_files(src, peers, original_orders)


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
