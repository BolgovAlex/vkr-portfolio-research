"""Совместный повтор на ленте TEST и отдельная сверка состава R105"""

import csv
import gzip
import importlib.util
import io
import json
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
P = HERE.parent
spec = importlib.util.spec_from_file_location("demo", HERE / "demo.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)
CENT = d.CENT
BASE = d.tape.initial()["cash"]


def need(valid, key):
    if not valid:
        raise ValueError(f"STOP {key}")


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def emit(path, rows):
    with path.open("x", encoding="utf-8", newline="") as dst:
        table(dst, rows)


def table(file, rows):
    writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)


def continuous(t):
    old = t["old"]
    marks = t["marks"]
    nav = t["nav_before"]
    chosen = t["selected"]
    rule = d.markowitz if t["model"] == "M" else d.kelly
    weights = rule.weights(nav, old, marks, chosen)
    need(set(weights) == set(chosen) and len(weights) == 8, "selection")
    turnover = 0
    for k in sorted(old.keys() | weights.keys()):
        u = Fraction(old.get(k, 0) * CENT * marks[k], nav)
        w = weights.get(k, Fraction())
        need(
            isinstance(w, Fraction)
            and w >= 0
            and w * nav // (CENT * marks[k]) == t["target"].get(k, 0),
            "lot",
        )
        if rule is d.markowitz and k in weights:
            need(
                w == min(Fraction(9, 100), max(u, Fraction(85, 1000))), "hold interval"
            )
        turnover += abs(w - u)
    net = 1 - Fraction(3, 10_000) * turnover
    need(
        net > 0
        and max(weights.values()) * 10 <= net
        and sum(weights.values()) * 10 <= 8 * net,
        "continuous",
    )
    if rule is d.kelly:
        need(all(w * 10 == net for w in weights.values()), "Kelly boundary")


def caps(quantities, marks, nav):
    values = [q * marks[k] * CENT for k, q in quantities.items()]
    return 8 * nav - 10 * sum(values), nav - 10 * max(values, default=0)


def gather(before, t, signal, later, state, info):
    step = t["step"]
    keys = {"mode": t["mode"], "model": t["model"], "step": step}
    old = t["old"]
    mark = t["marks"]
    nav = t["nav_before"]
    orders = t["package"]["orders"]
    held = {
        k: v
        for k, v in before["claims"].items()
        if t["mode"] == "EVEN"
        and "/D/" in k
        and int(k[-3:]) % 2 == 0
        and int(k[:3]) == step - 1
    }
    need(
        t["pending"] == held
        and t["opening"] + sum(held.values())
        == before["cash"] + sum(before["claims"].values()),
        "opening",
    )
    need(
        old == before["old"]
        and nav
        == t["opening"]
        + sum(held.values())
        + sum(n * CENT * mark[k] for k, n in old.items()),
        "pre",
    )
    reserve = paid = sale = gross = slip = earned = change = turn_target = 0
    end = {}
    claims = dict(held)
    trades = []
    active = set(signal["active"])
    for row in d.package_lines(t, active):
        k = row["key"]
        price = later["prices"][k]
        close = later["close"][k]
        requested = row["target"] - row["old"]
        turn_target += abs(requested) * mark[k]
        threshold = mark[k] + (1 if requested > 0 else -1) * (mark[k] // 1000)
        sent = (
            requested
            if requested <= 0
            else min(requested, (t["opening"] - reserve) // (threshold * 10003))
        )
        need(
            sent == row["sent"] and (threshold if sent else None) == row["limit"],
            "priority",
        )
        reserve += max(0, sent) * threshold * 10003
        fill = sent if sent * (price - threshold) <= 0 else 0
        need(info["filled"].get(k, 0) == fill, "fill")
        amount = -min(0, fill) * price * 9997
        dividend = row["old"] * later["units"][k]
        if amount:
            claims[f"{step:03}/S/{k}"] = amount
        if dividend:
            claims[f"{step:03}/D/{k}"] = dividend
        n = row["old"] + fill
        if n:
            end[k] = n
        paid += max(0, fill) * price * 10003
        sale += amount
        gross += abs(fill) * price
        slip += fill * (price - mark[k]) * CENT
        earned += dividend
        change += n * (close - mark[k]) * CENT
        trades.append(
            {
                **keys,
                **row,
                "active": int(k in active),
                "price": price if sent else None,
                "filled": fill,
                "after": n,
                "close": close,
                "earned": dividend,
            }
        )
    need(
        set(orders) == {r["key"] for r in trades if r["sent"]}
        and paid <= reserve == t["package"]["reserve"] <= t["opening"],
        "reserve",
    )
    need(
        state
        == {
            "step": step,
            "cash": t["opening"] - paid,
            "old": end,
            "claims": claims,
            "marks": {k: later["close"][k] for k in end},
        },
        "post",
    )
    nav_marks = nav - slip - gross * 3 + earned
    final = nav_marks + change
    observed = (
        info["status"],
        info["paid"],
        sum(info["sales"].values()),
        info["fee"],
        info["slippage"],
        info["earned"],
        info["revaluation"],
        info["nav_after"],
    )
    need(
        observed == ("OK", paid, sale, gross * 3, slip, earned, change, final), "flows"
    )
    exposure = d.account.exposure(state)
    need(
        final == exposure["nav"]
        and final
        == state["cash"]
        + sum(claims.values())
        + sum(n * CENT * later["close"][k] for k, n in end.items()),
        "value",
    )
    slack = {
        "old": caps(old, mark, nav),
        "goal": caps(t["target"], mark, nav - 3 * turn_target),
        "trade": caps(end, mark, nav_marks),
        "close": caps(end, later["close"], final),
    }
    need(slack["close"] == (exposure["slack80"], exposure["slack10"]), "risk")
    exits = [r for r in trades if not r["active"] and r["old"]]
    result = {
        **keys,
        "nav": nav,
        "opening": t["opening"],
        "pending": sum(held.values()),
        "reserve": reserve,
        "buy_cut": sum(r["sent"] < r["target"] - r["old"] for r in trades),
        "orders": len(orders),
        "fills": len(info["filled"]),
        "exit_orders": len(exits),
        "carried": sum(r["after"] > 0 for r in exits),
        "carried_qty": sum(r["after"] for r in exits),
        "gross": gross * CENT,
        "fee": gross * 3,
        "slippage": slip,
        "earned": earned,
        "revaluation": change,
        "paid": paid,
        "sales": sale,
        "cash": state["cash"],
        "claims": sum(claims.values()),
        "nav_after": final,
    }
    for stage, (stock, issue) in slack.items():
        result[stage + "80"] = stock
        result[stage + "10"] = issue
    return result, trades


def run(model, mode):
    state = d.tape.initial()
    ledger = []
    lines = []
    for step in range(600):
        signal = d.tape.signal(step)
        ticket = d.plan(state, signal, model, mode)
        continuous(ticket)
        later = d.tape.outcome(step)
        after, detail = d.post(ticket, later)
        stats, entries = gather(state, ticket, signal, later, after, detail)
        ledger.append(stats)
        lines.append(entries)
        state = d.decode(json.dumps(after)) if step % 12 == 11 else after
    return ledger, lines


def summarize(ledger):
    last = ledger[-1]
    result = {"mode": last["mode"], "model": last["model"]}
    for k in (
        "orders",
        "fills",
        "exit_orders",
        "carried",
        "gross",
        "fee",
        "slippage",
        "earned",
        "revaluation",
        "buy_cut",
    ):
        result[k] = sum(r[k] for r in ledger)
    for k in (
        "old80",
        "old10",
        "goal80",
        "goal10",
        "trade80",
        "trade10",
        "close80",
        "close10",
    ):
        result[k] = sum(r[k] < 0 for r in ledger)
    for k in ("cash", "claims", "nav_after"):
        result[k] = last[k]
    need(
        BASE
        + result["revaluation"]
        - result["fee"]
        - result["slippage"]
        + result["earned"]
        == last["nav_after"],
        "terminal",
    )
    return result


def compare(first, second):
    def sent(rows):
        return {r["key"]: r["sent"] for r in rows if r["sent"]}

    diffs = []
    for x, y, a, b in zip(first[0], second[0], first[1], second[1], strict=True):
        need((x["step"], x["model"]) == (y["step"], y["model"]), "pair")
        left, right = sent(a), sent(b)
        diffs.append(
            {
                "model": x["model"],
                "step": x["step"],
                "delayed": y["pending"],
                "opening_delta": y["opening"] - x["opening"],
                "changed": int(left != right),
                "quantity_l1": sum(
                    abs(left.get(k, 0) - right.get(k, 0))
                    for k in left.keys() | right.keys()
                ),
                "nav_delta": y["nav_after"] - x["nav_after"],
            }
        )
    return diffs


def coverage():
    shared = P / "shared"
    funnel = read(shared / "funnel.csv")
    flows = read(shared / "flows.csv")
    size = read(P / "results/sol_1/output/funnel_windows.csv")
    transitions = read(P / "results/sol_4/output/flow_windows.csv")
    boundary = read(P / "results/sol_3/output/archive_boundary.csv")
    need(len(funnel) == 600 and len(flows) == 562 and len(boundary) == 3, "archive")
    output = []
    for years in (25, 35, 40, 50):
        members = [r for r in funnel[-12 * years :] if r["h60"]]
        group = flows[-len(members) :]
        paired = group[:-1]
        need(
            [r["signal"] for r in members] == [r["signal"] for r in group], "alignment"
        )
        need(group[-1]["exit"] == group[-1]["incoming"] == "", "terminal")
        for r, s in zip(paired, group[1:], strict=True):
            need(int(r["kept"]) + int(r["incoming"]) == int(s["h60"]), "next size")
            need(
                sum(int(r[k]) for k in ("kept", "exit", "lost_p", "lost_h"))
                == int(r["h60"]),
                "loss",
            )
        total = {
            k: sum(int(r[k]) for r in members)
            for k in ("members", "p", "continuous", "h60")
        }
        months = len(members)
        (shape,) = [
            r for r in size if not r["mask"] and r["period"] == f"{2022 - years}-2021"
        ]
        need(
            [int(shape[k]) for k in ("members_known", "p_known", "continuous", "h60")]
            == list(total.values()),
            "membership",
        )
        losses = {
            k: sum(int(r[k]) for r in paired)
            for k in (
                "h60",
                "no_close",
                "exit",
                "exit_no_close",
                "lost_p",
                "lost_h",
                "kept",
                "kept_no_close",
                "incoming",
            )
        }
        gaps = sum(int(r["no_close"]) for r in group)
        known = (
            losses["h60"]
            - losses["kept"]
            - losses["no_close"]
            + losses["kept_no_close"]
        )
        (m,) = [r for r in transitions if int(r["years"]) == years]
        need(
            [
                int(m[k])
                for k in (
                    "known_pairs",
                    "h60_pair_denominator",
                    "paired_end_mark_missing",
                    "lost_with_end_mark",
                    "incoming",
                    "end_mark_missing_include_terminal",
                )
            ]
            == [
                len(paired),
                losses["h60"],
                losses["no_close"],
                known,
                losses["incoming"],
                gaps,
            ],
            "transitions",
        )
        if years == 25:
            (row,) = [r for r in boundary if r["scope"] == "ADJACENT_PAIRS"]
            need(
                [int(row[k]) for k in ("h60", "no_close", "exits", "exit_no_close")]
                == [losses[k] for k in ("h60", "no_close", "exit", "exit_no_close")],
                "boundary",
            )
        output.append(
            {
                "years": years,
                "known_months": months,
                **total,
                "no_close": gaps,
                "pairs": len(paired),
                **{"pair_" + k: v for k, v in losses.items()},
                "lost_with_close": known,
            }
        )
    return output


def render(books):
    head = [
        "nav",
        "opening",
        "pending",
        "reserve",
        "orders",
        "fills",
        "fee",
        "slippage",
        "earned",
        "revaluation",
        "cash",
        "claims",
        "nav_after",
        "old80",
        "old10",
        "goal80",
        "goal10",
        "trade80",
        "trade10",
        "close80",
        "close10",
    ]
    fields = [
        "key",
        "old",
        "mark",
        "target",
        "sent",
        "limit",
        "reason",
        "price",
        "filled",
        "after",
        "close",
    ]
    data = {}
    for (model, mode), (ledger, lines) in books.items():
        data[model + mode] = [
            [*[entry[k] for k in head], [[r[k] for k in fields] for r in orders]]
            for entry, orders in zip(ledger, lines, strict=True)
        ]
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    need("<" not in raw, "html")
    return (HERE / "view.html").read_text(encoding="utf-8").replace("__DATA__", raw)


def main(dest):
    dest.mkdir()
    emit(dest / "archive.csv", coverage())
    books = {(model, mode): run(model, mode) for model in d.MODELS for mode in d.MODES}
    (dest / "demo.html").write_text(render(books), encoding="utf-8")
    emit(dest / "ledger.csv", [r for ledger, _ in books.values() for r in ledger])
    emit(dest / "totals.csv", [summarize(ledger) for ledger, _ in books.values()])
    emit(
        dest / "pairs.csv",
        [
            r
            for model in d.MODELS
            for r in compare(books[model, "NEXT"], books[model, "EVEN"])
        ],
    )
    with (
        (dest / "orders.csv.gz").open("xb") as binary,
        gzip.GzipFile(filename="", fileobj=binary, mode="wb", mtime=0) as zipped,
        io.TextIOWrapper(zipped, encoding="utf-8", newline="") as out,
    ):
        table(out, [r for _, parts in books.values() for rows in parts for r in rows])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
