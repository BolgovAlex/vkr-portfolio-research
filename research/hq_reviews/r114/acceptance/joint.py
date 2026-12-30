"""Cверка дат доступности истории, оценки на закрытии и поздней диагностики"""

import csv
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
GROUPS = ("all", "p60", "q60", "p72", "q72")


def api(name):
    spec = importlib.util.spec_from_file_location(
        name, BASE / "results" / name / "api.py"
    )
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


astra, selection, ledger, rights, prices = map(
    api, ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
)


def need(valid, key):
    if not valid:
        raise ValueError(f"STOP {key}")


def read(path):
    with (BASE / path).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def ref(role, filename, fields):
    rows = read(f"results/{role}/output/{filename}.csv")
    result = {tuple(row[k] for k in fields): row for row in rows}
    need(len(result) == len(rows), filename)
    return result


def write(path, rows):
    with path.open("x", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def prior(month, venues, labels):
    # Последнее изменение s+1 должно завершиться не позже t−1
    pairs = {k: astra.training(month, labels, k) for k in ("p", "q")}
    widths = {g: selection.width(venues, g) for g in GROUPS}
    return widths, pairs


def at_close(row):
    # Для счета доступна только категория цены. Единичный масштаб проверяет
    # выбор режима при наличии отметки, денежная сумма не восстанавливается
    visible = {k: v for k, v in row.items() if k not in ("follow", "next_positive")}
    evidence = rights.evidence(visible)
    price = visible["price"]
    unit = {"quote": 1, "zero": 0, "blank": None, "absent": None}[price]
    category = ledger.mark(price, 1, unit, True)["status"]
    need(
        ledger.mark(price, 1, unit, None) == {"status": "UNKNOWN", "value": None},
        "единица",
    )
    need(
        evidence["cash"] == "UNKNOWN" and category in {"QUOTE", "UNKNOWN"}, "зачисление"
    )
    return category, evidence["chain"], evidence["action"]


def gap_counts(groups):
    counts = Counter()
    for r in groups:
        category, chain, action = at_close(r)
        n = int(r["n"])
        need(n > 0 and int(r["q_lag"]) <= int(r["p_lag"]), "разрыв")
        for key in ["gap", category, chain, action, r["price"]]:
            counts[key] += n
        outcome = prices.revisit(r, 21)
        counts[outcome] += n
        if outcome == "RETURNED":
            counts["later_" + category] += n
    return counts


def forecast_checks(month, hist, train, roles):
    widths, pairs = prior(month, hist, train)
    for group, width in widths.items():
        col = roles["width"][month, "ALL"][group]
        need(width == (int(col) if col else None), (month, group))
    for mode, values in pairs.items():
        accepted = roles["fit"][month, mode]
        need(values["status"] == accepted["status"], month)
        for k in ("features", "labels", "left", "minimum"):
            need(
                values[k] == (int(accepted[k]) if accepted[k] else None),
                (month, mode, k),
            )
    return widths, pairs


def check_month(row, details, roles, width):
    month, g = row["month"], row["group"]
    key = (month, g)
    s2 = roles["book"][key]
    s3 = roles["event"][key]
    n = int(row["n"])
    mark = int(row["positive"])
    c = gap_counts(details)
    need(n == width == int(s2["n"]) == int(s3["n"]), (key, "численность"))
    need(n - mark == c["gap"] == int(s3["unknown_cash"]), (key, "права"))
    for price in ("absent", "blank", "zero", "quote"):
        need(c[price] == int(row[price]), (key, price))
    need(
        mark == int(s2["mark"])
        and c["QUOTE"] == int(s2["quote"])
        and c["UNKNOWN"] == int(s2["unknown"]),
        (key, "учет"),
    )
    for field in (
        "QUOTE_COMPLETE",
        "RET_FRAGMENT",
        "NO_RET_AFTER_BREAK",
        "CHECK_MARK",
        "FIND_EVENT",
        "VERIFY_ID",
    ):
        need(c[field] == int(s3[field.lower()]), (key, field))
    if month >= "1997-01" and g in GROUPS[:3]:
        s4 = roles["later"][key]
        need(c["gap"] == int(s4["pairs"]), (key, "возвраты"))
        for state in ("RETURNED", "NOT_SEEN", "CENSORED"):
            need(c[state] == int(s4[state.lower() + "_21"]), (key, state))
    return dict(
        month=month,
        group=g,
        full=n,
        mark=mark,
        quote=c["QUOTE"],
        unknown=c["UNKNOWN"],
        gap=c["gap"],
        find_event=c["FIND_EVENT"],
        verify_id=c["VERIFY_ID"],
        check_mark=c["CHECK_MARK"],
        quote_complete=c["QUOTE_COMPLETE"],
        fragment=c["RET_FRAGMENT"],
        no_later_ret_in_month=c["NO_RET_AFTER_BREAK"],
        returned_quote=c["later_QUOTE"],
        returned_unmarked=c["later_UNKNOWN"],
        no_return=c["NOT_SEEN"],
        censored=c["CENSORED"],
    )


def combine():
    hist = defaultdict(list)
    for r in read("shared/history.csv"):
        hist[r["month"]].append(r)
    train = read("shared/labels.csv")
    months = list(hist)
    need(len(months) == 600 and months == [r["month"] for r in train], "месяцы")
    roles = {
        "width": ref("sol_1", "widths", ("month", "venue")),
        "fit": ref("astra", "windows", ("month", "mode")),
        "book": ref("sol_2", "by_month", ("month", "group")),
        "event": ref("sol_3", "monthly", ("month", "group")),
        "later": ref("sol_4", "monthly", ("month", "cohort")),
    }
    available = {}
    for t, month in enumerate(months):
        # Обрезанная таблица заканчивается на s=t−2
        allowed = train[: max(t - 1, 0)]
        widths, fit = forecast_checks(month, hist[month], allowed, roles)
        for g, n in widths.items():
            if n is not None:
                available[month, g] = n
        if t >= 70:
            window = allowed[-60:]
            for mode in ("p", "q"):
                expected = [int(r[mode + "_label"]) for r in window]
                need(
                    len(expected) == 60
                    and sum(expected) == fit[mode]["labels"]
                    and min(expected) == fit[mode]["minimum"],
                    (month, "граница обучения"),
                )
    # Будущие условия здесь влияют только на последующий учет
    gap_rows = defaultdict(list)
    for r in read("shared/gaps.csv"):
        for g in GROUPS:
            if g == "all" or r[g] == "1":
                gap_rows[r["month"], g].append(r)
    monthly = []
    for row in read("shared/outcomes.csv"):
        key = row["month"], row["group"]
        need(key in available, key)
        monthly.append(
            check_month(row, gap_rows.pop(key, []), roles, available.pop(key))
        )
    need(not available and not gap_rows, "неразобранные группы")
    result = {}
    for g in GROUPS:
        part = [r for r in monthly if r["group"] == g and r["month"] >= "1997-01"]
        need(len(part) == 300 and part[-1]["month"] == "2021-12", g)

        def totals(rows):
            return {
                k: sum(r[k] for r in rows)
                for k in part[0]
                if k not in ("month", "group")
            }

        result[g] = {
            "first299": totals(part[:-1]),
            "dec2021": totals(part[-1:]),
            "full300": totals(part),
        }
    need(
        result["all"]["first299"]["gap"] == 6512
        and result["all"]["full300"]["full"] == 968556,
        "контроль",
    )
    return monthly, result


def main(output):
    rows, summary = combine()
    output.mkdir()
    write(output / "joint.csv", rows)
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
