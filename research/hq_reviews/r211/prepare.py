"""Единая связка R133 и R134. Первый отрезок 2019 года заканчивается в июне"""

import argparse, csv, json, sys
from decimal import Decimal as D, localcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r211 import feed as f
from r211.feed import require

FIELDS = "total fee equity_share selection q_first r_second r_first q_second".split()


def read(i, fields):
    out = {}
    with (f.ROOT / f.INPUTS[i]).open(newline="", encoding="utf-8") as src:
        for r in csv.DictReader(src):
            if r.get("group", "ALL") != "ALL" or r.get("period") == "LATE":
                continue
            k = tuple(r[t] for t in fields.split())
            require(k not in out, "повтор ключа")
            out[k] = r
    return out


def validate(case):
    years = case["years"]
    months, end, ready = f.WINDOWS[case["period"]]
    require(
        case["id"] == case["period"] + "/" + case["pair"] and case["pair"] in f.PAIRS,
        "пара",
    )
    require(
        sum(y["months"] for y in years) == months
        and sum(y["ready"] for y in years) == ready,
        "размер окна",
    )
    prev = "1996-12-31"
    assets = {"left": f.START, "right": f.START}
    spent = {"left": D(0), "right": D(0)}
    for j, y in enumerate(years):
        yr = str(1997 + j)
        require(
            y["start"] == prev
            and y["end"][:4] == yr
            and y["year"] == int(yr)
            and y["start"] < y["end"] <= end,
            "дата закрытия",
        )
        require(
            0
            <= y["ready"]
            <= y["months"]
            == (6 if end == "2019-06-28" and yr == "2019" else 12),
            "длина отрезка",
        )
        for k in assets:
            row = y[k]
            require(
                D(row["open"]) == assets[k]
                and D(row["close"]) > 0
                and D(row["fees"]) >= 0,
                "связность счета",
            )
            assets[k] = D(row["close"])
            spent[k] += D(row["fees"])
        x, z = f.factors(y)
        total = D(y["log_bp"]["total"]) / f.BP
        require(abs((x / z).ln() - total) < D("1e-10"), "расхождение с капиталом")
        for mode in f.MODES:
            require(
                abs(sum(f.components(y, mode).values()) - total) < D("1e-10"),
                "разложение " + mode,
            )
        prev = y["end"]
    require(prev == end, "граница периода")
    for k in assets:
        r = case[k]
        require(
            D(r["nav_usd"]) == assets[k]
            and abs(spent[k] - D(r["fees_usd"])) < D("0.00001"),
            "итог денег",
        )
        require(
            abs((D(r["buy_usd"]) + D(r["sell_usd"])) * f.RATE - spent[k])
            < D("0.00001"),
            "база комиссии",
        )
    for field in FIELDS:
        require(
            abs(sum(D(y["log_bp"][field]) for y in years) - D(case["log_bp"][field]))
            < D("0.000001"),
            "сумма " + field,
        )
    require(
        abs((assets["left"] / assets["right"]).ln() * f.BP - D(case["log_bp"]["total"]))
        < D("0.000001"),
        "итог сравнения",
    )


def prepare():
    annual = read(0, "year book")
    books = read(1, "scope book")
    parts = read(2, "period pair year")
    totals = read(3, "period pair")
    result = []
    for period, (months, end, ready) in f.WINDOWS.items():
        for pair in f.PAIRS:
            slash = pair.replace("-", "/")
            total = totals[period, slash]
            require(
                total["status"] == period
                and total["last_end"] == end
                and int(total["months"]) == months,
                "горизонт",
            )
            who = dict(zip(("left", "right"), pair.split("-")))
            case = dict(
                id=period + "/" + pair,
                period=period,
                pair=pair,
                months=months,
                end=end,
                ready=ready,
                log_bp={t: total[t + "_bps"] for t in FIELDS},
                years=[],
            )
            for k, b in who.items():
                ref = books[period, b]
                require(
                    ref["end"] == end
                    and int(ref["months"]) == months
                    and int(ref["ready_months"]) == ready
                    and int(total[k + "_substitutions"]) == int(ref["substitutions"]),
                    "книга",
                )
                require(
                    abs(D(total[k + "_end_usd"]) - D(ref["nav_usd"])) < D("0.00001"),
                    "стык итогов",
                )
                case[k] = {
                    name: ref[name]
                    for name in "book nav_usd fees_usd turnover buy_usd sell_usd exit_usd max_drawdown drawdown_peak drawdown_trough substitutions".split()
                }
            for year in range(1997, int(end[:4]) + 1):
                p = parts[period, slash, str(year)]
                require(p["status"] == "OK", "нет вклада")
                y = dict(
                    year=year,
                    months=int(p["months"]),
                    end=p["last_end"],
                    log_bp={t: p["year_" + t + "_bps"] for t in FIELDS},
                )
                for k, b in who.items():
                    r = annual[str(year), b]
                    ref = books[period, b]
                    if p["last_end"] == r["end"]:
                        require(
                            int(r["months"]) == y["months"]
                            and r["status"] == ("STRICT" if year < 2019 else "FLAT"),
                            "граница года",
                        )
                        close, fees, n = (
                            r["nav_usd"],
                            r["fees_usd"],
                            int(r["ready_months"]),
                        )
                    else:
                        require(
                            year == 2019
                            and period == "STRICT"
                            and y["months"] == 6
                            and p["last_end"] == end,
                            "первое полугодие",
                        )
                        close = ref["nav_usd"]
                        fees = str(
                            D(ref["fees_usd"])
                            - D(annual["2018", b]["cumulative_fees_usd"])
                        )
                        n = ready - sum(t["ready"] for t in case["years"])
                    require(
                        y.setdefault("ready", n) == n
                        and y.setdefault("start", r["start"]) == r["start"],
                        "общие даты",
                    )
                    y[k] = dict(open=r["nav_open_usd"], close=close, fees=fees)
                case["years"].append(y)
            validate(case)
            result.append(case)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    with localcontext() as ctx:
        ctx.prec = 45
        data = prepare()
    dest = f.HERE / "shared/years.json"
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if p.parse_args().write:
        with dest.open("x", encoding="utf-8") as out:
            out.write(text)
    else:
        require(text.encode() == dest.read_bytes(), "общий вход")
    print(
        "MATCH R211",
        len(data),
        "pairs and windows,",
        sum(len(c["years"]) for c in data),
        "segments",
    )
