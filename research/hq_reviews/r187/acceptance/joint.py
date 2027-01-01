"""Граница цены на сигнале и отдельный разбор исходов трех задержек."""

from collections import Counter, defaultdict
from fractions import Fraction as Q
import argparse
import csv
import io
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r187 import feed
from r187.results.astra.api import guard
from r187.results.sol_1.api import verdict
from r187.results.sol_2.api import residual
from r187.results.sol_3.api import cash
from r187.results.sol_4.api import capacity


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def protect():
    """Заполнить все решения до чтения исходов."""
    return {s["signal_id"]: (s, guard(s)) for s in feed.signals()}


def group_tasks():
    groups = defaultdict(list)
    for task in feed.tasks():
        groups[task["signal"]["signal_id"]].append(task)
    return groups


def combine(t, choice):
    name = t["task_id"]
    n = t["shares"]
    s = t["signal"]
    v = verdict(t)
    gap = residual(t)
    ledger = cash(t)
    require(
        v["task_id"] == gap["task_id"] == ledger["task_id"] == name
        and choice["signal_id"] == s["signal_id"],
        name,
    )
    pick = choice["chosen_offset"]
    record = dict(
        task_id=name,
        signal_id=s["signal_id"],
        side=s["side"],
        symbol=s["symbol"],
        shares=n,
        mid_usd=s["mid_usd"],
        safe_tick_usd=choice["tick_usd"],
        chosen_bp=pick,
        guarded=v["by_offset"][str(pick)] if pick is not None else "NO_LIMIT",
        fixed=v["fixed"],
        adaptive=v["adaptive"],
        price_only=v["price_only"],
        best_lo=gap["best_lo"],
        best_hi=gap["best_hi"],
    )
    checks = {}
    previous = {}
    for b in feed.OFFSETS:
        tag = str(b)
        state = v["by_offset"][tag]
        g = gap["by_offset"][tag]
        money = ledger["by_offset"][tag]
        record[f"status_{b}"] = state
        record[f"worst_lo_{b}"] = g["worst_lo"]
        record[f"worst_hi_{b}"] = g["worst_hi"]
        record[f"reserve_usd_{b}"] = money["reserve_usd"]
        entries = []
        for r in t["orders"][b]:
            ms = r["delay_ms"]
            c = money["cases"][str(ms)]
            key = r["case_id"]
            require((c["case_id"], c["scope"]) == (key, r["scope"]), key)
            require(
                Q(c["available_usd"]) == r["final_settled_usd"]
                and Q(c["pending_usd"]) == r["final_unsettled_usd"],
                key,
            )
            if b in choice["safe_offsets"] and r["q_lo"]:
                require(r["total_bps_signal"] <= 10, key)
            # Уровни до уже полного количества не меняются при расширении лимита
            if ms in previous:
                require(previous[ms] == (r["q_lo"], r["q_hi"], r["gross_usd"]), key)
            if r["status"] == "FULL":
                previous[ms] = (r["q_lo"], r["q_hi"], r["gross_usd"])
            entries.append(
                dict(
                    case_id=key,
                    delay_ms=ms,
                    status=r["status"],
                    scope=r["scope"],
                    q_lo=r["q_lo"],
                    q_hi=r["q_hi"],
                    t_bp=r["total_bps_signal"],
                    available_usd=c["available_usd"],
                    pending_usd=c["pending_usd"],
                    paid_usd=c["paid_usd"],
                    gap=g["by_delay"][str(ms)],
                )
            )
        checks[b] = dict(
            status=state,
            limit=s["limits"][b],
            reserve=money["reserve_usd"],
            lo=g["worst_lo"],
            hi=g["worst_hi"],
            rows=entries,
        )
        require(state != feed.PASS or g["worst_hi"] == 0, name)
    require(record["guarded"] != feed.PASS or record["fixed"] == feed.PASS, name)
    return record, checks


def maximum(rows, field, accepted):
    return max((r["shares"] for r in rows if r[field] in accepted), default=None)


def build():
    plans = protect()
    tasks = group_tasks()
    require(len(plans) == 72 and plans.keys() == tasks.keys(), "grid")
    rows = []
    sizes = []
    for key, group in tasks.items():
        s, decision = plans[key]
        require(all(t["signal"] == s for t in group), key)
        result = capacity(group)
        case_rows = [combine(t, decision)[0] for t in group]
        require(
            result["by_size"] == {str(r["shares"]): r["fixed"] for r in case_rows}, key
        )
        sizes.append(
            dict(
                signal_id=key,
                chosen_bp=decision["chosen_offset"],
                safe_tick_usd=decision["tick_usd"],
                guarded_max=maximum(case_rows, "guarded", {feed.PASS}),
                guarded_possible_max=maximum(
                    case_rows, "guarded", {feed.PASS, feed.UNKNOWN}
                ),
                fixed_max=result["verified_shares"],
                fixed_possible_max=result["possible_shares"],
            )
        )
        rows.extend(case_rows)
    return rows, sizes


def summary(rows):
    groups = {"all": rows}
    for key, values in (
        ("shares", feed.SIZES),
        ("side", ("BUY", "SELL")),
        ("symbol", ("AMZN", "INTC", "MSFT")),
    ):
        for v in values:
            groups[f"{key}={v}"] = [r for r in rows if r[key] == v]
    result = []
    for label, items in groups.items():
        for metric in (
            "guarded",
            "status_0",
            "status_10",
            "status_100",
            "fixed",
            "adaptive",
            "price_only",
        ):
            tally = Counter(r[metric] for r in items)
            result.append(
                dict(
                    group=label,
                    criterion=metric,
                    n=len(items),
                    success=tally["PASS"],
                    failure=tally["FAIL"],
                    unknown=tally["UNKNOWN"],
                    no_limit=tally["NO_LIMIT"],
                )
            )
    return result


def csv_data(rows):
    buf = io.StringIO()
    out = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    return buf.getvalue().encode()


def fmt(n, places=2):
    if n is None:
        return "н/д"
    return format(Q(n), f".{places}f").replace(".", ",")


def interval(lo, hi):
    return str(lo) if lo == hi else f"[{lo}, {hi}]"


def display_signal(s, p):
    lines = [
        f"{s['signal_id']} | Nasdaq 21.06.2012 | только сигнал",
        f"Середина {fmt(s['mid_usd'], 4)} USD, лучшая встречная цена {fmt(s['best_usd'])} USD",
        "Расход до 10 б.п. от сигнала, включая 3 б.п. от оборота",
        ("Покупать не дороже " if s["side"] == "BUY" else "Продавать не дешевле ")
        + fmt(p["tick_usd"])
        + " USD для защиты цены",
    ]
    pick = p["chosen_offset"]
    lines.append(
        "Нет защищенного лимита в сетке"
        if pick is None
        else f"Защищенный отступ {pick} б.п., лимит {fmt(s['limits'][pick])} USD"
    )
    lines.append("Защита цены не гарантирует получение объема")
    return "\n".join(lines)


def lookup(signal=None, task=None):
    plans = protect()
    if signal is not None:
        require(signal in plans, "signal_id")
        return display_signal(*plans[signal])
    key = task.rsplit("-", 1)[0]
    require(key in plans, "task_id")
    s, p = plans[key]
    group = group_tasks()[key]
    target = next((t for t in group if t["task_id"] == task), None)
    require(target is not None, "task_id")
    r, checks = combine(target, p)
    lines = [
        display_signal(s, p),
        f"\nИсходы R23 | {task} | запрос {r['shares']} акций",
        f"С защитой цены {r['guarded']}, наличие единого лимита по известным исходам {r['fixed']}",
        "Варианты альтернативны. При UNKNOWN деньги и ставки только для видимой части",
    ]
    for b, c in checks.items():
        lines.append(
            f"\nОтступ {b} б.п., лимит {fmt(c['limit'])} USD, резерв {fmt(c['reserve'], 6)} USD, {c['status']}"
        )
        lines.append(
            f"Наибольший недобор {interval(c['lo'], c['hi'])} акций, от {fmt(c['lo'] * s['mid_usd'])} до {fmt(c['hi'] * s['mid_usd'])} USD по цене сигнала"
        )
        for x in c["rows"]:
            prefix = (
                "условно при отмене остатка"
                if x["scope"] == "VISIBLE_ONLY"
                else "по счету"
            )
            gap = x["gap"]
            qty = interval(gap["lo"], gap["hi"])
            amount = interval(fmt(gap["lo_usd"], 4), fmt(gap["hi_usd"], 4))
            lines.extend(
                [
                    f"{x['delay_ms']:4} мс  {x['status']}  исполнено {interval(x['q_lo'], x['q_hi'])} акц.  T {fmt(x['t_bp'], 4)} б.п.",
                    f"     Остаток заказа {qty} акц. или {amount} USD по цене сигнала",
                    f"     Суммы в USD {prefix} - списано {fmt(x['paid_usd'], 6)}, доступно {fmt(x['available_usd'], 6)}, к расчету {fmt(x['pending_usd'], 6)}",
                ]
            )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--signal", help="пример MSFT-36000-BUY")
    mode.add_argument("--task", help="пример MSFT-36000-BUY-10000")
    mode.add_argument("--out", type=Path, help="новый каталог для таблиц")
    args = parser.parse_args()
    if args.signal or args.task:
        print(lookup(args.signal, args.task))
        return
    rows, sizes = build()
    tables = {"tasks.csv": rows, "capacity.csv": sizes, "summary.csv": summary(rows)}
    if args.out:
        args.out.mkdir()
    for name, items in tables.items():
        data = csv_data(items)
        if args.out:
            (args.out / name).write_bytes(data)
        else:
            require(data == (HERE / "output" / name).read_bytes(), name)
    if not args.out:
        print(
            "MATCH R187",
            len(rows),
            "tasks",
            len(sizes),
            "signals",
            len(tables),
            "tables",
        )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        sys.exit(str(exc) if isinstance(exc, ValueError) else "STOP IO")
