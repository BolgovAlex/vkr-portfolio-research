"""Сводка старых стартов, закрытая сверка версий. Новых решений нет"""
import csv
import sys
from collections import defaultdict
from decimal import Decimal as D, getcontext
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "r70"
RES = OLD / "results"
YEARS = ("2019", "2020", "2021")
PAIRS = ("B-M", "B-H", "H-M")
getcontext().prec = 48


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def role(name, report):
    return read(RES / name / "output" / (report + ".csv"))


def need(ok, *key):
    if not ok:
        raise ValueError(key)


def index(rows, *cols):
    out = {}
    for r in rows:
        k = tuple(r[c] for c in cols)
        need(k not in out, "duplicate", k)
        out[k] = r
    return out


def close(got, expected):
    need(abs(D(got) - expected) < D("1e-10"), got, expected)


def fmt(v):
    if isinstance(v, F):
        v = D(v.numerator) / D(v.denominator)
    return f"{v:.9f}"


def save(out, name, rows):
    with (out / (name + ".csv")).open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def books():
    book = index(read(OLD / "archive/books.csv"), "year", "model")
    growth = index(role("astra", "books"), "year", "model")
    account = index(role("sol_2", "accounts"), "year", "model")
    cash = index(role("sol_3", "claims"), "year", "model")
    annual = index((r for r in role("sol_1", "annual") if r["version"] == "ARCHIVE"), "year", "model")
    target = {(y, m) for y in YEARS for m in "HBM"}
    for table in (book, growth, account, cash, annual):
        need(set(table) == target, "scope")
    daily, trades = defaultdict(list), defaultdict(list)
    for r in read(OLD / "archive/daily.csv"):
        daily[r["year"], r["model"]].append(r)
    for r in role("sol_4", "execution"):
        trades[r["year"], r["model"]].append(r)
    need(set(daily) == set(trades) == target, "calendar")
    limits = role("sol_4", "year_limits")
    rows = []
    for k in sorted(target):
        b, g, a, c, t = (tab[k] for tab in (book, growth, account, cash, annual))
        vals, orders = daily[k], trades[k]
        nav = [D(r["nav_usd"]) for r in vals]
        need(len(vals) == int(g["observations"]) == int(a["marks"]) == int(t["marks"])
             == (254 if k[0] == "2020" else 253), k)
        need(g["source_status"] == b["status"] == c["source_status"] == t["source_status"]
             == a["archive_source_status"], k)
        need(g["start"] == vals[0]["date"] == a["first_date"] == c["start"] == t["start"]
             and g["end"] == vals[-1]["date"] == a["last_date"] == c["end"] == t["end"], k)
        need(nav[0] == 100000 and g["archive_nav"] == a["status"] == "OK", k)
        for day in vals:
            need(sum(D(day[f + "_usd"]) for f in ("settled_cash", "unsettled_sales",
                 "dividend_receivables", "marked_positions")) == D(day["nav_usd"]), k, day["date"])
        need(nav[-1] == D(a["end_nav_usd"]) == D(g["end_usd"]) == D(b["accounting_terminal_nav_usd"]), k)
        rights = D(c["end_rights_usd"])
        need(rights == D(a["end_rights_usd"]) == D(vals[-1]["dividend_receivables_usd"])
             == D(b["accounting_ending_receivables_usd"]), k)
        dd = D(b["accounting_maximum_drawdown"]) * 100
        close(a["drawdown_pct"], dd)
        need((a["peak_date"], a["trough_date"]) == (b["drawdown_peak_date"], b["drawdown_trough_date"]), k)
        fills = [r for r in orders if r["fill_record"] == "PRESENT"]
        need(len(orders) == int(t["submitted_lines"]) == int(b["summary_submitted_lines"])
             and len(fills) == int(g["fills"]) == int(t["filled_lines"]) == int(b["summary_filled_lines"]), k)
        gross = sum(F(r["nominal_usd"]) for r in fills)
        fee = sum(F(r["fee_usd"]) for r in fills)
        need(fee == F(t["fees_usd"]) == F(b["accounting_fees_usd"]) == gross * F(3, 10000)
             and gross == F(t["gross_usd"]) == F(b["accounting_traded_notional_usd"]), k)
        need(gross * len(nav) / F(sum(nav)) == F(t["mean_with_start_ratio"]), k)
        bound = min(F(r["headroom_bp"]) for r in fills)
        need(bound >= 0 and t["strict_s01_status"] == "UNKNOWN", k)
        rows.append(dict(year=k[0], model=k[1], start=g["start"], end=g["end"], marks=len(vals),
                         source=b["status"], terminal_usd=nav[-1], net_pct=fmt(nav[-1] / 1000 - 100),
                         rights_usd=rights, drawdown_pct=fmt(dd), peak=a["peak_date"], trough=a["trough_date"],
                         recovery=a["recovery_date"] or a["recovery_status"], orders=len(orders), fills=len(fills),
                         unmatched=len(orders) - len(fills), fees_usd=fmt(fee), gross_usd=fmt(gross),
                         turnover_pct=fmt(100 * F(t["mean_with_start_ratio"])), strict_turnover="UNKNOWN",
                         price_room_bp=fmt(bound), price_room_pct=fmt(bound / 100)))
    for y in YEARS:
        limiting = min(F(r["headroom_bp"]) for k in target if k[0] == y for r in trades[k]
                       if r["fill_record"] == "PRESENT")
        need({F(r["first_common_boundary_bp"]) for r in limits if r["year"] == y} == {limiting}, y)
    return rows, daily


def contrasts(daily):
    growth = index(role("astra", "years"), "year", "pair")
    turnover = index(role("sol_1", "pairs"), "version", "year", "pair")
    account = index(role("sol_2", "pairs"), "year", "pair")
    rights = index(role("sol_3", "pairs"), "version", "year", "pair")
    omit = index(role("astra", "sensitivity"), "pair", "omitted")
    years, means, bridge = [], [], []
    current = index(read(HERE.parent / "r68/shared/accounts.csv"), "model", "date")
    versions = index(role("astra", "comparison_2020"), "pair")
    v2 = index(role("sol_2", "versions"), "model", "field")
    baseline = index(read(HERE.parent / "r69/inputs/comparison.csv"), "pair", "calendar")
    for p in PAIRS:
        x, z = p.split("-")
        logs = {}
        for y in YEARS:
            a, b = daily[y, x], daily[y, z]
            need([i["date"] for i in a] == [i["date"] for i in b], y, p)
            r, t = growth[y, p], turnover["ARCHIVE", y, p]
            k, c = account[y, p], rights["ARCHIVE_FULL", y, p]
            need(r["end"] == t["end"] == k["last_date"] == c["date"] == a[-1]["date"], y, p)
            left, right = D(a[-1]["nav_usd"]), D(b[-1]["nav_usd"])
            delta = left - right
            need(delta == D(r["gap_change_usd"]) == D(k["delta_nav_usd"]) == D(c["nav_gap_usd"]), p, y)
            ex = delta - D(k["delta_rights_usd"])
            need(ex == D(c["gap_without_end_rights_usd"]), y, p)
            logs[y] = (left / right).ln() * 10000
            close(r["log_gap_bp"], logs[y])
            mean, proxy = F(t["mean_with_start_gap_pp"]), F(t["pre_proxy_gap_pp"])
            need((mean <= 25) == (t["mean_with_start_check"] == "PASS") and
                 (proxy <= 25) == (t["pre_proxy_check"] == "PASS") and t["pre_proved_check"] == "UNKNOWN", y, p)
            years.append(dict(year=y, pair=p, end=r["end"], gap_usd=delta, log_gap_bp=fmt(logs[y]),
                              gap_ex_end_rights_usd=ex, turnover_mean_gap_pp=fmt(mean),
                              turnover_proxy_gap_pp=fmt(proxy), proxy_plus25=t["pre_proxy_check"],
                              strict_plus25=t["pre_proved_check"], drawdown_gap_pp=k["drawdown_gap_pp"],
                              drawdown_plus5=k["within_plus_5pp"]))
        for skip in ("NONE", *YEARS):
            values = [v for y, v in logs.items() if y != skip]
            avg = sum(values) / len(values)
            close(omit[p, skip]["mean_log_bp"], avg)
            means.append(dict(pair=p, omit=skip, n=len(values), positive=sum(v > 0 for v in values),
                              mean_log_gap_bp=fmt(avg), min_bp=fmt(min(values)), max_bp=fmt(max(values))))
        v = versions[p,]
        t = turnover["R68", "2020", p]
        ctrl = baseline[p, "calendar_12"]
        end = "2020-12-30"
        old, new = {}, {}
        for m in (x, z):
            series = daily["2020", m]
            need(series[-2]["date"] == end and series[-1]["date"] == "2020-12-31", m)
            need([r["date"] for r in series[:-1]] == [d for model, d in current if model == m], m)
            old[m] = D(series[-2]["nav_usd"])
            new[m] = D(current[m, end]["nav_micro"]) / 1000000
            need(old[m] - new[m] == D(v2[m, "nav"]["last_delta_usd"]), m)
        prev, today = ((d[x] / d[z]).ln() * 10000 for d in (old, new))
        for col, val in (("archive_common_bp", prev), ("archive_dec31_bp", logs["2020"] - prev),
                         ("current_common_bp", today), ("current_minus_archive_bp", today - prev)):
            close(v[col], val)
        close(ctrl["log_total_bp"], today)
        need(t["pre_proved_check"] == ctrl["turnover"], p)
        ratio = F(t["pre_proved_gap_pp"])
        close(ctrl["turnover_gap_pp"], D(ratio.numerator) / D(ratio.denominator))
        for tag, d in (("ARCHIVE_COMMON", old), ("R68_COMMON", new)):
            need(D(rights[tag, "2020", p]["nav_gap_usd"]) == d[x] - d[z], p)
        bridge.append(dict(pair=p, date=end, archive_usd=old[x]-old[z], current_usd=new[x]-new[z],
                           version_change_usd=(new[x]-new[z])-(old[x]-old[z]), archive_bp=fmt(prev),
                           current_bp=fmt(today), version_change_bp=fmt(today-prev),
                           archive_extra_day_bp=fmt(logs["2020"]-prev), current_turnover_pp=ctrl["turnover_gap_pp"],
                           current_drawdown_pp=ctrl["drawdown_gap_pp"]))
    return years, means, bridge


if __name__ == "__main__":
    dest = Path(sys.argv[1])
    accounts, data = books()
    comparisons, samples, boundary = contrasts(data)
    dest.mkdir(parents=True, exist_ok=False)
    for name, result in zip(("books", "pairs", "sensitivity", "bridge"), (accounts, comparisons, samples, boundary)):
        save(dest, name, result)
    print("MATCH 9 books, 9 pair-years, 12 means, 3 comparisons on common dates")
