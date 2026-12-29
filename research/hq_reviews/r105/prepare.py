"""Причины ограничения набора и переходы по уже опубликованным маскам"""

import hashlib
import importlib.util
import itertools
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = HERE.parent / "r103"
spec = importlib.util.spec_from_file_location("prepare103", BASE / "prepare.py")
old = importlib.util.module_from_spec(spec)
spec.loader.exec_module(old)
need = old.need


def eligible(today, spells, history):
    need(len(spells) == len(history), "depth")
    current = old.common(today, history)
    if current is None:
        return None, None
    continuous = today.intersection(*spells[-61:])
    need(current <= continuous <= today, "spell coverage")
    return continuous, current


def transition(previous, members, prices, pool):
    month, prior, missing, exits = previous
    base = {
        "signal": month,
        "h60": len(prior),
        "no_close": len(missing),
        "exits": len(exits),
    }
    if pool is None:
        groups = {k: None for k in ("exit", "lost_p", "lost_h", "kept")}
        incoming = None
    else:
        need(prior - members == exits, month + " end mask")
        groups = {
            "exit": exits,
            "lost_p": (prior & members) - prices,
            "lost_h": (prior & prices) - pool,
            "kept": prior & pool,
        }
        incoming = pool - prior
        need(
            sum(map(len, groups.values())) == len(prior)
            and set.union(*groups.values()) == prior,
            month,
        )
    for reason, group in groups.items():
        base[reason] = "" if group is None else len(group)
        base[reason + "_no_close"] = "" if group is None else len(group & missing)
    base["incoming"] = "" if incoming is None else len(incoming)
    return base


def project():
    calendar = [
        r["signal"] for r in old.rows(BASE / "reference/calendar.csv") if r["intervals"]
    ]
    need(
        [d[:7] for d in calendar]
        == [f"{year}-{m:02}" for year in range(1970, 2022) for m in range(1, 13)],
        "calendar",
    )
    archive = list(old.rows(BASE / "acceptance/output/months.csv"))
    gaps = list(old.rows(HERE.parent / "r104/shared/gaps.csv"))
    need(len(archive) == 600 and len(gaps) == 300, "archive")
    signals = old.blocks(BASE / "reference/series.csv.gz")
    outcomes = old.blocks(BASE / "reference/after.csv.gz")
    certified = old.blocks(BASE / "results/sol_1/output/pool.csv.gz")
    funnel = []
    flows = []
    history = []
    spells = []
    previous = None
    for date, end in itertools.pairwise(calendar):
        block = old.take(signals, date)
        members = {(key, r["spell"]) for key, r in block.items()}
        current = old.pset(block)
        prices = {(key, block[key]["spell"]) for key in current}
        continuous, pool = eligible(prices, spells, history)
        if date >= "1971-12":
            ref = archive[len(funnel)]
            cnt = "" if pool is None else str(len(pool))
            need(
                (date, end[:7], str(len(block)), str(len(prices)), cnt)
                == tuple(
                    ref[k] for k in ("signal", "return_month", "rows", "p", "h60")
                ),
                date + " membership",
            )
            if pool is not None:
                rows = old.take(certified, date)
                need(pool == {(k, r["spell"]) for k, r in rows.items()}, date + " H60")
            funnel.append(
                {
                    "signal": date,
                    "return_month": end[:7],
                    "members": len(members),
                    "p": len(prices),
                    "continuous": len(continuous) if continuous is not None else "",
                    "h60": cnt,
                    "mask": ref["ready_mask"],
                }
            )
        if previous is not None:
            need(pool is not None, date + " missing pool")
            flows.append(transition(previous, members, prices, pool))
        # Исход текущего месяца не участвует в построении его списка
        after = old.take(outcomes, date)
        spells.append(members)
        history.append(old.mature(block, after, end, current))
        if pool is None:
            continue
        missing = {key for key in pool if after[key[0]]["close_end"] == "0"}
        exits = {key for key in pool if after[key[0]]["member_end"] == "0"}
        counts = tuple(map(str, (len(missing), len(exits), len(missing & exits))))
        need(
            counts
            == tuple(ref[k] for k in ("h60_no_end", "h60_exits", "h60_exit_no_end")),
            date + " R103",
        )
        if end >= "1997-01":
            g = gaps[len(funnel) - 301]
            need(
                (date, cnt, counts[0], counts[2])
                == tuple(g[k] for k in ("signal", "h60", "missing", "exit_missing")),
                date + " R104",
            )
        previous = (date, pool, missing, exits)
    need(previous is not None and len(funnel) == 600, "terminal")
    flows.append(transition(previous, None, None, None))
    need(next(outcomes, None) is None and next(certified, None) is None, "extra months")
    need(
        len(old.take(signals, calendar[-1])) > 0 and next(signals, None) is None,
        "last snapshot",
    )
    return funnel, flows


def main(dest):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        need(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == sha, name)
    funnel, flows = project()
    dest.mkdir()
    old.emit(dest / "funnel.csv", funnel)
    old.emit(dest / "flows.csv", flows)
    print("R105", len(funnel), len(flows), sum(row["no_close"] for row in flows[-300:]))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
