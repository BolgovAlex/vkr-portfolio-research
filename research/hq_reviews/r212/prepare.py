"""Общий вход R212. Агрегаты четырех счетов, контрольные точки и исходные интервалы"""

import sys, csv, json, argparse
from pathlib import Path
from decimal import Decimal as D, localcontext

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r212 import feed as f
from r212.feed import require


def table(i, keys, valid):
    result = {}
    with (f.ROOT / f.INPUTS[i]).open(newline="", encoding="utf-8") as src:
        for r in csv.DictReader(src):
            if not valid(r):
                continue
            k = tuple(r[t] for t in keys.split())
            require(k not in result, "ключ")
            result[k] = r
    return result


def account(r, ref, n, end, ready):
    require(
        int(r["months"]) == n
        and int(r["ready_months"]) == ready
        and r["start"] == "1996-12-31"
        and r["end"] == end
        and D(r["nav_open_usd"]) == 100000,
        "даты",
    )
    data = dict(
        book=r["book"],
        nav=r["nav_usd"],
        turnover=r["turnover"],
        drawdown=r["max_drawdown"],
        fees=r["fees_usd"],
        substitutions=int(r["substitutions"]),
        archive={},
    )
    for key in ["FREE", 0, 1, 5, 10, 25, 50, 100]:
        code = key if key == "FREE" else "FEE_3_S" + str(key)
        z = ref[r["scope"].lower(), r["book"], code]
        require(
            z["end"] == end
            and z["status"] == "OK"
            and int(z["months"]) == n
            and int(z["substitutions"]) == data["substitutions"],
            "расчет издержек",
        )
        require(
            int(z["fee_bp"]) == (0 if key == "FREE" else 3)
            and int(z["slip_bp"]) == (0 if key == "FREE" else key),
            "ставки",
        )
        data["archive"][str(key)] = dict(
            nav=z["nav"],
            turnover=z["turnover_nav"],
            drawdown=z["drawdown"],
            fee_bp=int(z["fee_bp"]),
            slip_bp=int(z["slip_bp"]),
        )
    for field in ("nav", "turnover", "drawdown"):
        require(
            abs(D(data[field]) - D(data["archive"]["0"][field]))
            <= f.PAD * max(D(1), D(data[field])),
            "стык " + field,
        )
    z = data["archive"]["FREE"]
    limits = f.band(data, n, 0)
    require(
        limits["nav_lo"] <= D(z["nav"]) <= limits["nav_hi"]
        and limits["turn_lo"] <= D(z["turnover"]) <= limits["turn_hi"],
        "контроль без расходов",
    )
    data["bands"] = {
        str(bp): {k: str(v) for k, v in f.band(data, n, bp).items()} for bp in f.RATES
    }
    return data


def prepare():
    base = table(0, "scope book", lambda r: True)
    check = table(1, "horizon book case", lambda r: True)
    intervals = table(2, "period pair block_months", lambda r: r["period"] in f.PERIODS)
    require((len(base), len(check), len(intervals)) == (8, 64, 18), "охват")
    result = []
    for period, (n, end, ready) in f.PERIODS.items():
        books = {k: account(base[period, k], check, n, end, ready) for k in "HBME"}
        for pair in f.PAIRS:
            x, z = map(books.get, pair.split("-"))
            cell = dict(
                id=period + "/" + pair,
                pair=pair,
                period=period,
                months=n,
                end=end,
                ready=ready,
                left=x,
                right=z,
                blocks={},
            )
            for size in ("6", "3", "12"):
                r = intervals[period, pair.replace("-", "/"), size]
                require(
                    int(r["observed_months"]) == int(r["expected_months"]) == n
                    and int(r["seed"]) == 1729
                    and int(r["repeats"]) == 10000,
                    "интервал",
                )
                require(
                    abs((D(x["nav"]) / D(z["nav"])).ln() * f.BP / n - D(r["mean_bps"]))
                    < D("1e-7")
                    and abs(f.DELTA - D(r["threshold_bps"])) < D("1e-10"),
                    "метрика",
                )
                cell["blocks"][size] = {
                    k: r[k]
                    for k in ("mean_bps", "lower_bps", "upper_bps", "growth_rule")
                }
            result.append(cell)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    with localcontext() as ctx:
        ctx.prec = 55
        s = json.dumps(prepare(), ensure_ascii=False, indent=2) + "\n"
    dest = f.HERE / "shared/fee.json"
    if p.parse_args().write:
        with dest.open("x", encoding="utf-8") as out:
            out.write(s)
    else:
        require(dest.read_bytes() == s.encode(), "вход")
    print("MATCH R212 8 accounts, 64 saved cost cases, 18 intervals")
