"""Три политики и три ответа о продажах, все суммы в миллионных USD"""

import csv
from fractions import Fraction
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import app
from app import feed


def respond(state, data):
    request = app.template(state)
    request["data"] = data
    return app.advance(state, request)


def total(side):
    return sum(abs(q) for q, p in side.values())


def run():
    initial = app.analyze(feed.initial())
    cases = []
    lines = []
    later = {}
    history = None
    for model in app.MODELS:
        first = app.begin(initial, model)
        plan = app.selected(first)
        ctx = feed.snapshot(first["book"])
        ticket = plan["ticket"]
        for mode in ("full", "half", "none"):
            sold = respond(first, app.simulate(app.requested(first), mode))
            traded = respond(sold, app.simulate(app.requested(sold), "full"))
            closed = respond(traded, feed.closing())
            gate = sold["sales"]["guard"]
            sales = sold["sales"]["sales"]
            buys = traded["buys"]["buys"]
            payments = closed["close"]["payments"]
            result = closed["close"]["result"]
            with TemporaryDirectory() as work:
                name = Path(work) / "next.json"
                app.save(name, result["book"])
                b = app.load(name)
            if history is None:
                history = b["history"]
                scores = app.forecast(b)
            feed.require(b["history"] == history, "следующий сигнал")
            new = app.with_scores(b, scores)["choices"][model]
            later[f"{model}_{mode}"] = dict(old=b["old"], claims=b["claims"], plan=new)
            turn = 0
            error = 0
            for key in sorted(set(plan["target"]) | ctx["old"].keys()):
                mark = ctx["marks"][key]
                line = sales.get(key, buys.get(key))
                q = line["qty"] if line else 0
                turn += abs(q) * mark * feed.CENT
                held = b["old"].get(key, 0)
                feed.require(ctx["old"].get(key, 0) + q == held, "количество")
                target = plan["target"].get(key, 0)
                error += abs(target - held) * mark * feed.CENT
                lines.append(
                    dict(
                        model=model,
                        sales_mode=mode,
                        issue=key,
                        old=ctx["old"].get(key, 0),
                        mark=mark,
                        target=target,
                        proposed=ticket["sells"].get(key, ticket["buys"].get(key, [0]))[
                            0
                        ],
                        sent=ticket["sells"].get(key, gate["buys"].get(key, [0]))[0],
                        filled=q,
                        price=line["price"] if line else None,
                        fee=line["fee"] if line else 0,
                        held=held,
                        closing=b["history"][-1]["marks"][key],
                        breach10=10 * held * b["history"][-1]["marks"][key] * feed.CENT
                        > result["nav"],
                    )
                )
            feed.require(
                result["residual"] == 0 and gate["reserve"] <= ctx["cash"],
                "сверка денег",
            )
            feed.require(
                gate["status"] == "BREACH"
                or min(gate["margin10_x10"], gate["margin80_x10"]) >= 0,
                "сигнальные лимиты",
            )
            cases.append(
                dict(
                    model=model,
                    sales_mode=mode,
                    sold=-sum(x["qty"] for x in sales.values()),
                    status=gate["status"],
                    buy_requested=total(ticket["buys"]),
                    buy_allowed=total(gate["buys"]),
                    reserve=gate["reserve"],
                    margin10_x10=gate["margin10_x10"],
                    margin80_x10=gate["margin80_x10"],
                    sales_net=payments["sales_net"],
                    earned=payments["earned"],
                    credited=payments["credited"],
                    cash=b["cash"],
                    claims=sum(b["claims"].values()),
                    turnover=turn,
                    missed_nominal=error,
                    slippage_bp=f"{Fraction(result['slippage'] * 10000, turn):.6f}"
                    if turn
                    else None,
                    **{k: v for k, v in result.items() if k != "book"},
                    next_sell=total(new["ticket"]["sells"]),
                    next_buy_proposed=total(new["ticket"]["buys"]),
                )
            )
    return (
        cases,
        lines,
        dict(
            forecast=initial["scores"],
            plans=initial["choices"],
            next_forecast=scores,
            next=later,
        ),
    )


def table(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=rows[0].keys(), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def main():
    feed.require(sys.argv[1:] in ([], ["--write"]), "режим")
    rows, lines, plans = run()
    out = HERE / "output"
    if sys.argv[1:]:
        out.mkdir(exist_ok=True)
    for name, value in {
        "paths.csv": table(rows),
        "positions.csv": table(lines),
        "decisions.json": json.dumps(
            plans, ensure_ascii=False, indent=2, sort_keys=True
        )
        + "\n",
    }.items():
        if sys.argv[1:]:
            with (out / name).open("xb") as f:
                f.write(value.encode())
        else:
            feed.require((out / name).read_bytes() == value.encode(), name)
    print("MATCH TEST-184", len(rows), len(lines), len(plans["next"]))


if __name__ == "__main__":
    main()
