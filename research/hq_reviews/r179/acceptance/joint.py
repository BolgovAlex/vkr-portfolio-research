"""Единая выгрузка решений, движений и вкладов в разность роста"""

import csv
import io
import json
import sys
from pathlib import Path
from fractions import Fraction as Q
from decimal import Decimal, localcontext

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import feed, annual, report, compare


def csv_data(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def transition(prev, p):
    current = {x.security: x.held for x in p.snap.positions if x.held}
    if prev is None:
        feed.require(not current and p.snap.opening.nav == 100000, "начало")
        return
    feed.require(prev["positions_after_fills"] == current, "перенос количества")
    feed.require(
        prev["end"] == p.signal
        and Q(prev["account"]["closing"]["nav_usd"]) == p.snap.opening.nav,
        "перенос капитала",
    )


def reconcile(record, left, right):
    with localcontext() as c:
        c.prec = 48

        def amounts(r):
            b = r["account"]
            return Decimal(b["opening"]["nav_usd"]), Decimal(b["closing"]["nav_usd"])

        l0, l1 = amounts(left)
        r0, r1 = amounts(right)
        usd = l1 - l0 - (r1 - r0)
        diff = ((l1 / l0) / (r1 / r0)).ln() * 10000
        feed.require(
            usd
            == Decimal(record["change_usd"])
            == sum(map(Decimal, record["usd"].values())),
            "изменение капитала",
        )
        feed.require(
            abs(Decimal(record["log_bp"]) - diff) <= Decimal("0.000000005")
            and abs(sum(map(Decimal, record["bp"].values())) - diff)
            <= Decimal("0.00000002"),
            "логарифмическая разность",
        )


def flatten(record):
    return {
        **{
            k: record[k]
            for k in ("pair", "start", "end", "phase", "change_usd", "log_bp")
        },
        **{
            k + "_" + unit: v for unit in ("usd", "bp") for k, v in record[unit].items()
        },
    }


def files():
    summary = annual()
    paths = {}
    periods = []
    decisions = []
    journal = []
    pairs = []
    for p in feed.cases():
        r = report(p)
        transition(paths.get(p.book), p)
        paths[p.book] = r
        plan = r["plan"]
        account = r["account"]
        f = r["execution"]["all"]
        info = dict(book=p.book, signal=p.signal, end=r["end"], phase=r["phase"])
        periods.append(
            dict(
                **info,
                transitions=account["transitions"],
                start_usd=account["opening"]["nav_usd"],
                end_usd=account["closing"]["nav_usd"],
                reserve_usd=plan["reserve_usd"],
                slack_usd=plan["slack_usd"],
                submitted=f["submitted"],
                filled=f["filled"],
                rejected=f["rejected"],
                gap_usd=f["gap_usd"],
                gap_bp=f["gap_bp"],
                fee_usd=f["fee_usd"],
                earned_usd=r["cash"]["earned_usd"],
                cash_residual_usd=r["cash"]["cash_residual_usd"],
                drawdown_bp=account["drawdown_bp"],
            )
        )
        trades = {t["security"]: t for t in r["execution"]["rows"]}
        for x in plan["rows"]:
            t = trades.get(x["security"], {})
            decisions.append(
                dict(
                    book=p.book,
                    signal=p.signal,
                    signal_phase=plan["phase"],
                    security=x["security"],
                    held=x["held"],
                    target=x["target"],
                    sent=x["sent"],
                    mark_usd=x["mark_usd"],
                    limit_usd=x["limit_usd"],
                    execution=t.get("execution"),
                    execution_phase=t.get("phase"),
                    fill=t.get("fill"),
                    price_usd=t.get("price_usd"),
                    fee_usd=t.get("fee_usd"),
                    after_fill=r["positions_after_fills"].get(x["security"], 0),
                )
            )
        for d, nav, flow in zip(
            p.days, account["rows"], r["cash"]["rows"], strict=True
        ):
            journal.append(
                dict(
                    book=p.book,
                    signal=p.signal,
                    **nav,
                    price_change_usd=feed.fmt(d.price),
                    earned_usd=feed.fmt(d.earned),
                    fee_usd=feed.fmt(d.commission),
                    unexplained_usd=feed.fmt(d.unexplained),
                    **{
                        k: flow[k]
                        for k in (
                            "paid_net_usd",
                            "settled_sales_net_usd",
                            "buy_debit_usd",
                            "cash_change_usd",
                            "cash_residual_usd",
                        )
                    },
                )
            )
        if p.book == feed.BOOKS[-1]:
            for pair in feed.PAIRS:
                result = compare(pair, p.signal)
                reconcile(result, *(paths[b] for b in pair.split("-")))
                pairs.append(flatten(result))
    for pair, result in summary["pairs"].items():
        reconcile(result, *(summary["books"][b] for b in pair.split("-")))
    feed.require(
        (len(periods), len(decisions), len(journal), len(pairs)) == (36, 666, 756, 36),
        "полнота отчета",
    )
    return {
        "periods.csv": csv_data(periods),
        "positions.csv": csv_data(decisions),
        "journal.csv": csv_data(journal),
        "pairs.csv": csv_data(pairs),
        "year.json": json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
        + "\n",
    }


if __name__ == "__main__":
    for name, value in files().items():
        target = HERE / "output" / name
        if sys.argv[1:] == ["--write"]:
            target.write_bytes(value.encode())
        else:
            feed.require(
                not sys.argv[1:] and target.read_bytes() == value.encode(), name
            )
    print("MATCH 36 пакетов, 666 позиций, 756 переходов, 36 парных итогов и год")
