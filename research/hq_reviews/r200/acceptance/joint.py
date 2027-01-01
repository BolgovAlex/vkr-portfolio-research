"""Одна сборка разделов, три парных сравнения и два отчета для владельца"""

import argparse, csv, io, sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r200 import feed
from r200.feed import require, CENT
from r200.acceptance import dashboard


def compare(m, before, after):
    a = before["account"]
    b = after["account"]

    def facts(screen, role):
        return screen["panels"][role]["facts"]

    def delta(k):
        return b[k] - a[k]

    old = feed.sample(m, "full", "close")
    new = feed.sample(m, "guard", "close")
    require(
        old["sales"] == new["sales"]
        and old["close"]["reply"]["data"] == new["close"]["reply"]["data"],
        "разные условия",
    )
    require(
        old["close"]["payments"] == new["close"]["payments"]
        and delta("claims_total") == 0,
        "требования",
    )
    initial = old["book"]["history"][-1]["marks"]
    final = new["close"]["reply"]["data"]["next"]["marks"]
    base = old["buys"]["buys"]
    guarded = new["buys"]["buys"]
    scores = facts(before, "astra")["score_bp"]
    require(scores == facts(after, "astra")["score_bp"], "изменен сигнал")
    details = []
    for name in sorted(base):
        q = base[name]["qty"] - guarded[name]["qty"]
        require(q >= 0, "увеличение")
        if not q:
            continue
        p = base[name]["price"]
        impact = q * (initial[name] - final[name]) * CENT
        slip = q * (p - initial[name]) * CENT
        fee = base[name]["fee"] - guarded[name]["fee"]
        details.append(
            dict(
                model=m,
                name=name,
                removed=q,
                signal_cents=initial[name],
                limit_cents=p,
                closing_cents=final[name],
                score_bp=scores[name],
                movement=impact,
                slippage=slip,
                fee=fee,
                net=impact + slip + fee,
            )
        )

    def total(k):
        return sum(u[k] for u in details)

    for k in ("fee", "slippage"):
        require(
            total(k)
            == facts(before, "sol_4")["actual"][k] - facts(after, "sol_4")["actual"][k],
            "расходы",
        )
    require(
        total("net") == delta("nav") == delta("cash") + delta("equity"),
        "разложение NAV",
    )
    require(
        facts(after, "sol_2")["handoff_verified"]
        and facts(after, "sol_3")["cash"] == b["cash"],
        "перенос",
    )
    require(
        delta("cash")
        == facts(before, "sol_3")["spent"] - facts(after, "sol_3")["spent"],
        "списание",
    )
    caps = facts(after, "sol_1")
    moves = caps["repricing"]
    pair = dict(
        model=m,
        base_nav=a["nav"],
        guard_nav=b["nav"],
        cash_delta=delta("cash"),
        equity_delta=delta("equity"),
        claims_delta=delta("claims_total"),
        movement=total("movement"),
        slippage=total("slippage"),
        fee=total("fee"),
        nav_delta=delta("nav"),
        positive_score=sum(u["net"] for u in details if Fraction(u["score_bp"]) > 0),
        removed=total("removed"),
        margin10_before_x10=facts(before, "sol_1")["margin10_x10"],
        margin10_after_x10=caps["margin10_x10"],
        outside=len(moves["out_of_range"]),
        held=len(moves["moves"]),
    )
    return pair, details


def build():
    steps = []
    rows = []
    orders = []
    screens = {}
    for key, state, context in feed.cases():
        screen = dashboard.screen(state, context)
        screens[key] = screen
        p = screen["panels"]
        steps.append(
            dict(
                case=key,
                action=screen["action"],
                **screen["account"],
                **{n: p[n]["status"] for n in feed.ROLES},
            )
        )
    require(len(screens) == 36, "число срезов")
    for m in feed.MODELS:
        row, records = compare(
            m, screens[f"{m}/full/close"], screens[f"{m}/guard/close"]
        )
        rows.append(row)
        orders.extend(records)
    return {
        "summary.csv": csv_bytes(rows),
        "states.csv": csv_bytes(steps),
        "effects.csv": csv_bytes(orders),
        "orders.html": dashboard.render(screens["B/full/sales"]).encode(),
        "report.html": dashboard.render(screens["B/guard/close"]).encode(),
    }


def csv_bytes(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    target = parser.parse_args().out
    files = build()
    if target:
        target.mkdir()
    for name, value in files.items():
        if target:
            (target / name).write_bytes(value)
        else:
            require((HERE / "output" / name).read_bytes() == value, name)
    if not target:
        print("MATCH R200", len(files), "files, 36 stages, 3 paired paths")
