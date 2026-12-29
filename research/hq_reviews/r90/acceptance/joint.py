"""Общий расчет по 33 периодам на известных величинах, без восстановления пропусков"""

import csv
import sys
from collections import defaultdict
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction as F
from itertools import combinations
from pathlib import Path

R = Path(__file__).resolve().parents[1]
K = "year period signal start end"
PAIR = K + " pair"
ACCOUNT = K + " model"
BOOKS = "HBM"
PAIRS = ("B-H", "H-M", "B-M")


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def table(path, fields):
    rows = read(path)
    data = {tuple(row[name] for name in fields.split()): row for row in rows}
    assert len(data) == len(rows)
    return data


def part(role, name, key):
    return table(R / "results" / role / "output" / (name + ".csv"), key)


def check(row, **values):
    for field, v in values.items():
        raw = row[field]
        assert (v is None and not raw) or (raw and F(raw) == v), (row["year"], row["period"], field, raw, v)


def avg(r):
    return sum(r, F(0)) / len(r)


def write(out, name, header, rows):
    with (out / (name + ".csv")).open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header.split())
        writer.writerows(rows)


def fmt(v):
    return "" if v is None else f"{v:.9f}"


def log_bp(v):
    with localcontext() as ctx:
        ctx.prec = 50
        return D(10000) * (D(v.numerator) / v.denominator).ln()


def dot(w, y):
    if any(c and r is None for c, r in zip(w, y, strict=True)):
        return None
    return sum((c * r for c, r in zip(w, y, strict=True) if c), F(0))


def signals():
    base = R / "shared"
    accounts = table(base / "accounts.csv", ACCOUNT)
    assets = table(base / "positions.csv", K + " ordinal")
    assert len(accounts) == 99 and len(assets) == 528 and not read(base / "outside.csv")
    days = sorted({k[:-1] for k in accounts}, key=lambda k: (k[0], int(k[1])))
    assert len(days) == 33
    for day in days:
        yield day, {m: accounts[day + (m,)] for m in BOOKS}, [assets[day + (str(i),)] for i in range(1, 17)]


def values(row, pp, m):
    n = F(row["nav_start_usd"])
    last = F(row["nav_end_usd"])
    fees = F(row["exit_fee_usd"])
    e = [F(t["entry_cents"]) / 100 for t in pp]
    x = [F(t["exit_cents"]) / 100 for t in pp]
    q = [int(t["q_" + m]) for t in pp]
    d = [F(t["accrued_usd"]) if t["accrued_usd"] else None for t in pp]
    w = [a * b / n for a, b in zip(q, e)]
    assert sum(c > 0 for c in q) == int(row["positions"])
    y = [F(t["outcome"]) if t["status"] == "CONDITIONAL" else None for t in pp]
    project = dot(w, y)
    price = dot(q, x) - dot(q, e)
    income = dot(q, d)
    fixed = sum((c * v for c, v in zip(q, d) if v is not None), F(0))
    unknown = sum(c > 0 and v is None for c, v in zip(q, d))
    gap = last - n + fees - price - fixed
    if project is not None:
        assert project * n == price + income
    return dict(
        n=n,
        last=last,
        fees=fees,
        r=last / n - 1,
        w=w,
        y=y,
        project=project,
        price=price,
        income=income,
        fixed=fixed,
        unknown=unknown,
        gap=gap,
        entry=dot(q, e),
        exit=dot(q, x),
    )


def pair_values(left, right):
    assert left["y"] == right["y"]
    y = left["y"]
    obs = left["r"] - right["r"]
    fees = left["fees"] / left["n"] - right["fees"] / right["n"]
    d = [a - b for a, b in zip(left["w"], right["w"])]
    level = avg(d)
    overall = dot(d, y)
    exposure = dot([level] * 16, y)
    choice = dot([k - level for k in d], y)
    if exposure is not None and choice is not None:
        assert exposure + choice == overall
    known = strict = wins = 0
    for i, j in combinations(range(16), 2):
        if y[i] is None or y[j] is None:
            continue
        known += 1
        z = (d[i] - d[j]) * (y[i] - y[j])
        strict += int(z != 0)
        wins += int(z > 0)
    return (
        dict(
            observed_diff=obs,
            fee_diff=fees,
            projected_diff=overall,
            residual=None if overall is None else obs + fees - overall,
        ),
        exposure,
        choice,
        known,
        strict,
        wins,
    )


def figure(out, summary):
    data = {(r[1], r[2]): D(r[4]) for r in summary if r[0] == "ALL"}
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="492" viewBox="0 0 1000 492" role="img" aria-labelledby="t d">',
        '<title id="t">Влияние отбора периодов на сравнение счетов</title>',
        '<desc id="d">На 22 периодах с известным вкладом всех трех счетов B опережает H и M. На всех 33 периодах B уступает им по среднему логарифмическому росту</desc>',
        '<rect width="1000" height="492" fill="white"/>',
        '<g font-family="Arial, sans-serif" fill="#192d3e">',
    ]

    def label(x, y, size, text, weight=400, color="#192d3e", anchor="start"):
        svg.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-weight="{weight}" font-size="{size}" fill="{color}">{text}</text>'
        )

    def line(x1, x2, y1, y2, color, width=1):
        svg.append(f'<path d="M{x1} {y1} L{x2} {y2}" stroke="{color}" stroke-width="{width}"/>')

    teal, rust = "#00665f", "#a54316"
    label(30, 40, 28, "Отбор периодов меняет вывод о бустинге", 700)
    label(30, 76, 20, "Средняя разность логарифмического роста за интервал, б.п.", 400, "#42576c")
    svg.append(f'<circle cx="40" cy="112" r="8" fill="{teal}"/>')
    label(58, 119, 19, "Все 33 периода", 700, teal)
    svg.append(f'<rect x="295" y="104" width="16" height="16" fill="{rust}"/>')
    label(323, 119, 19, "22 периода с известным вкладом акций у всех трех счетов", 700, rust)
    for n in range(-4, 9, 2):
        x = 420 + 64 * n
        line(x, x, 148, 393, "#8594a4" if n == 0 else "#d7dfe4", 2 if n == 0 else 1)
        label(x, 418, 18, str(n), 500, "#42576c", "middle")
    for j, k in enumerate(("B-H", "B-M", "H-M")):
        y = 189 + j * 81
        label(30, y + 7, 22, k, 700)
        x1, x2 = [int(420 + 64 * data[k, t]) for t in ("ALL", "THREE")]
        line(x1, x2, y, y, "#a4b5c3", 4)
        svg.append(f'<circle cx="{x1}" cy="{y}" r="8" fill="{teal}"/>')
        svg.append(f'<rect x="{x2 - 8}" y="{y - 8}" width="16" height="16" fill="{rust}"/>')
        for x, t, color in ((x1, "ALL", teal), (x2, "THREE", rust)):
            side = 1 if x == max(x1, x2) else -1
            label(
                x + side * 16,
                y + 7,
                20,
                f"{data[k, t]:+.2f}".replace(".", ","),
                700,
                color,
                "start" if side == 1 else "end",
            )
    label(30, 468, 18, "Архив США, 2019-2021 годы. Положительный знак означает преимущество первого счета")
    (out / "selection.svg").write_text("\n".join([*svg, "</g></svg>", ""]), encoding="utf-8")


def joint(out):
    astra = part("astra", "attribution", PAIR)
    order = part("sol_1", "order", PAIR)
    ledger = part("sol_2", "accounts", ACCOUNT)
    pairs = part("sol_2", "pairs", PAIR)
    rights = part("sol_3", "rights", ACCOUNT)
    prices = part("sol_4", "prices", ACCOUNT)
    assert all(len(tab) == 99 for tab in (astra, order, ledger, pairs, rights, prices))
    eq = part("sol_3", "equations", ACCOUNT)
    compat = part("sol_3", "compatibility", K + " omitted_model")
    rates = part("sol_3", "rate_bounds", K + " omitted_model ordinal")
    marked = part("sol_4", "executions", ACCOUNT + " phase execution security_id")
    entries = table(R.parent / "r70/results/sol_4/output/execution.csv", "year execution model security_id")
    records = set()
    cross = []
    book_rows = []
    rows = []
    series = defaultdict(list)
    for k, item in marked.items():
        ref = k[0], item["execution"], k[5], item["security_id"]
        old = entries[ref]
        records.add(ref)
        assert item["execution"] == k[3 if item["phase"] == "ENTRY" else 4]
        assert old["fill_record"] == item["fill_record"] and old["outcome"] == item["fill_outcome"]
        if item["fill_record"] == "PRESENT":
            assert int(item["filled_signed"]) == int(old["filled"])
            check(item, model_price_usd=F(old["model_price_usd"]))
            if item["mark_usd"]:
                assert item["status"] == "MATCH"
                check(item, mark_usd=F(old["model_price_usd"]))
        else:
            assert item["status"] == "UNKNOWN" and not item["model_price_usd"]
    assert records == entries.keys()
    for day, acc, pp in signals():
        state = {m: values(t, pp, m) for m, t in acc.items()}
        for m, b in state.items():
            k = day + (m,)
            pr = b["project"]
            check(
                ledger[k],
                change_usd=b["last"] - b["n"],
                observed_return=b["r"],
                fee_usd=b["fees"],
                projected_usd=pr * b["n"] if pr is not None else None,
                residual_usd=b["gap"] if pr is not None else None,
            )
            check(
                prices[k], start_value_usd=b["entry"], end_value_usd=b["exit"], price_change_usd=b["price"]
            )
            check(
                rights[k], accrued_usd=b["income"], known_accrued_usd=b["fixed"], unknown_held=b["unknown"]
            )
            book_rows.append(
                [
                    *k,
                    b["last"] - b["n"],
                    b["price"],
                    b["fees"],
                    b["fixed"],
                    b["unknown"],
                    b["gap"],
                    "PARTIAL" if pr is None else "CONDITIONAL",
                ]
            )
            check(eq[k], rhs_usd=b["gap"], exit_fee_usd=b["fees"], known_accrued_usd=b["fixed"])
            check(prices[k], entry_gap_usd=0, exit_gap_usd=0, exit_fee_usd=b["fees"])
        c = compat[day + ("",)]
        assert c["linear_compatible"] == c["nonnegative_compatible"] == "True"
        missing = [r for r in pp if r["status"] == "UNKNOWN"]
        assert len(missing) == int(c["unknown_columns"])
        # Только контроль входов диагностики, ставки не восстанавливают доходность
        for r in missing:
            rate = rates[day + ("", r["ordinal"])]
            assert rate["security_id"] == r["security_id"] and rate["source_status"] == "UNKNOWN"
            assert all(rate["q_" + m] == str(r["q_" + m]) for m in BOOKS)
            assert all(not int(r["q_" + m]) for m in BOOKS) == (rate["column_zero"] == "True")
            cross.append(
                [
                    *day,
                    r["security_id"],
                    rate["bounds_status"],
                    sum(prices[day + (m,)]["exit_price_check"] == "MATCH" for m in BOOKS),
                    r["status"],
                ]
            )
        common = all(b["project"] is not None for b in state.values())
        for label in PAIRS:
            k = day + (label,)
            first, second = label.split("-")
            l, r = state[first], state[second]
            comp, e, s, n, t, c = pair_values(l, r)
            check(astra[k], **comp, exposure=e, selection=s)
            check(pairs[k], **comp)
            check(order[k], pairs=120, known_pairs=n, strict_pairs=t, correct_pairs=c, selection_pairs=s)
            lg = log_bp((1 + l["r"]) / (1 + r["r"]))
            series[label].append(
                [day[0], lg, comp["projected_diff"] is not None, common, n == 120, e, s, comp]
            )
            rows.append(
                [
                    *k,
                    n,
                    t,
                    c,
                    *[
                        fmt(v * 10000) if v is not None else None
                        for v in [comp["observed_diff"], e, s, comp["fee_diff"], comp["residual"]]
                    ],
                    fmt(lg),
                    int(common),
                ]
            )
    write(
        out,
        "accounts",
        ACCOUNT + " change_usd price_usd exit_fee_usd known_rights_usd unknown_held unassigned_usd status",
        book_rows,
    )
    write(
        out,
        "pairs",
        PAIR
        + " known_pairs strict_pairs correct_pairs observed_bp exposure_bp selection_bp fee_diff_bp residual_bp log_bp complete_three",
        rows,
    )
    write(
        out,
        "coverage",
        K + " security_id bounds_status books_with_full_exit_price_check outcome_status",
        cross,
    )
    summary = []
    for year in ("2019", "2020", "2021", "ALL"):
        for key, allrows in series.items():
            window = [r for r in allrows if year == "ALL" or year == r[0]]
            for tag, index in (("ALL", None), ("PAIR", 2), ("THREE", 3), ("FULL_16", 4)):
                block = [r for r in window if index is None or r[index]]
                means = []
                for name in ("observed_diff", "projected_diff", "fee_diff", "residual"):
                    vec = [r[7][name] for r in block]
                    means.append(fmt(10000 * avg(vec)) if vec and None not in vec else None)
                for pos in (5, 6):
                    vec = [r[pos] for r in block]
                    means.append(fmt(10000 * avg(vec)) if vec and None not in vec else None)
                summary.append(
                    [
                        year,
                        key,
                        tag,
                        len(block),
                        fmt(sum(r[1] for r in block) / len(block)) if block else None,
                        *means,
                    ]
                )
    write(
        out,
        "summary",
        "year pair sample periods mean_log_bp mean_return_bp projection_bp fee_diff_bp residual_bp exposure_bp selection_bp",
        summary,
    )
    figure(out, summary)
    print("R90 99 accounts, 99 comparisons, 33 periods")


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Нужны включенные проверки")
    target = Path(sys.argv[1])
    target.mkdir()
    joint(target)
