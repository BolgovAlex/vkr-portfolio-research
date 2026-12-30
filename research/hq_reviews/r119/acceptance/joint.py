"""Связать потребность двух задач, доступность исходов и восстановление допуска"""

import csv
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
SHARED = PROJECT / "shared"
RESULTS = PROJECT / "results"


def api(role):
    spec = importlib.util.spec_from_file_location(
        role + "_api", RESULTS / role / "api.py"
    )
    lib = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = lib
    spec.loader.exec_module(lib)
    return lib


training, selection, holding, rights, market = map(
    api, ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
)


def read(name, role=None):
    folder = SHARED if not role else RESULTS / role / "output"
    with (folder / (name + ".csv")).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, strict=True))


def require(test, reason):
    if not test:
        raise ValueError(reason)


def index(records, *cols):
    out = {}
    for row in records:
        k = tuple(row[c] for c in cols)
        require(k not in out, "повтор " + str(k))
        out[k] = row
    return out


def windows(months):
    outputs = index(read("windows", "astra"), "month")
    result = {}
    for t, r in enumerate(months):
        m = r["month"]
        # Передаем только физически отсеченный календарь
        x = training.window(months[: max(0, t - 1)], m)
        if t < 70:
            require(x is None, "короткий календарь")
            continue
        require(all(int(outputs[m,][k]) == v for k, v in x.items()), "окно обучения")
        require(
            outputs[m,]["last_s"] == months[t - 2]["month"]
            and outputs[m,]["first_s"] == months[t - 61]["month"],
            "даты",
        )
        result[t] = x
    require(len(outputs) == len(result) == 530, "покрытие")
    return result


def by_month(months):
    groups = defaultdict(list)
    for r in read("gaps"):
        groups[r["month"], r["band"]].append(r)
    result = []
    for i, r in enumerate(months):
        by_band = {k: market.split(groups[r["month"], k]) for k in ("9", "60")}
        p9 = Counter(by_band["9"])
        p9.update(by_band["60"])
        for group, c in (("9", p9), ("60", by_band["60"])):
            if i >= int(group):
                require(
                    int(r["p" + group]) - int(r["strict" + group]) == c["total"]
                    and int(r["p" + group]) - int(r["quoted" + group]) == c["residual"],
                    "итоги месяца",
                )
        result.append((p9, by_band["60"]))
    return result


def goals(hist, witness):
    fields = ("train_pairs", "train_uses", "current", "common", "same")
    keys = index(hist, *fields)
    selected = index(witness, *fields)
    require(set(selected) <= set(keys), "свидетель не в гистограмме")
    uses = []
    total = current = chosen = train_hits = selected_now = 0
    for k, r in keys.items():
        w, n, c = map(int, (r["train_uses"], r["issues"], r["current"]))
        uses.extend([w] * n)
        total += w * n
        current += c * n
        if k not in selected:
            continue
        row = selected[k]
        j = int(row["selected_issues"])
        require(
            0 <= j <= n == int(row["issues"])
            and w * j == int(row["selected_train_uses"])
            and c * j == int(row["selected_current"]),
            "недопустимый класс",
        )
        chosen += j
        train_hits += w * j
        selected_now += c * j
    require(
        5 * train_hits >= 4 * total and 5 * selected_now >= 4 * current,
        "не покрыты обе цели",
    )
    require(
        chosen > 0 and 5 * sum(sorted(uses, reverse=True)[: chosen - 1]) < 4 * total,
        "минимальность не доказана",
    )
    require(selection.joint(hist, 80) == chosen, "размер покрытия")
    return total, current, len(uses), chosen, train_hits, selected_now


def followup():
    grouped = defaultdict(list)
    for r in read("follow"):
        for scenario in ("P", "Q"):
            if scenario == "P" or r["q"] == "0":
                grouped[
                    r["years"], r["population"], scenario, r["target"], r["horizon"]
                ].append(r)
    ref = index(
        read("rates", "sol_3"),
        "years",
        "population",
        "scenario",
        "horizon",
        "price_class",
    )
    recover = index(
        read("admission", "sol_2"),
        "years",
        "population",
        "scenario",
        "target",
        "horizon",
        "end_price",
    )
    control = index(
        read("price_controls", "sol_2"),
        "years",
        "population",
        "scenario",
        "horizon",
        "end_price",
    )
    sizes = {}
    output = []
    for (y, task, mode, target, h), group in sorted(grouped.items()):
        key = (y, task, mode)
        if target == "price":
            x = rights.absence(group)
            n = x["total"]
            c = control[*key, h, "ALL"]
            require(
                (x["returned"], x["no"], x["censored"])
                == tuple(int(c[f]) for f in ("yes", "no", "censored")),
                "контроль следующей цены",
            )
            for kind in ("absent", "blank", "zero", "quote", "positive", "nonpositive"):
                subset = [
                    r
                    for r in group
                    if (
                        r["end_price"] != "positive"
                        if kind == "nonpositive"
                        else r["end_price"] == kind
                    )
                ]
                obs = rights.absence(subset)
                item = ref[*key, h, kind]
                require(
                    all(int(item[k]) == v for k, v in obs.items())
                    and int(item["full_total"])
                    == int(item["full_returned"]) + obs["no"],
                    "цензура и время",
                )
                if h == "12" and kind in ("absent", "nonpositive"):
                    output.append(
                        {
                            "years": y,
                            "population": task,
                            "scenario": mode,
                            "indicator": kind + "_to_price",
                            "months": h,
                            "n": obs["total"],
                            "found": obs["returned"],
                            "no": obs["no"],
                            "censored": obs["censored"],
                        }
                    )
        else:
            x = holding.delay(group)
            n = x["yes"] + x["no"] + x["censored"]
            c = recover[*key, target, h, "ALL"]
            require(
                n == int(c["n"]) and all(int(c[k]) == v for k, v in x.items()),
                "повторный допуск",
            )
            output.append(
                {
                    "years": y,
                    "population": task,
                    "scenario": mode,
                    "indicator": target,
                    "months": h,
                    "n": n,
                    "found": x["yes"],
                    "no": x["no"],
                    "censored": x["censored"],
                }
            )
        require(sizes.setdefault(key, n) == n, "знаменатели")
    require(len(grouped) == 120 and len(sizes) == 24, "полнота разбиения")
    return sizes, output


def joint():
    months = read("months")
    train = windows(months)
    gaps = by_month(months)
    reference = index(read("levels", "astra"), "years", "rule")
    quotes = index(read("windows", "sol_4"), "years", "measure")
    budget = index(read("joint", "sol_1"), "years", "scenario")
    hist = read("incidence")
    witness = read("witness", "sol_1")
    sizes, out = followup()
    results = []
    for y in ("25", "35", "40", "50"):
        first = 600 - 12 * int(y)
        dates = range(max(first, 70), 600)
        freq = Counter(s for t in dates for s in range(t - 61, t - 1))
        counts = {}
        for job, steps in (
            ("train_pairs", freq.keys()),
            ("train_uses", freq.elements()),
            ("current", range(max(60, first), 600)),
            ("common", dates),
        ):
            c = Counter()
            for s in steps:
                c.update(gaps[s][int(job in ("current", "common"))])
            observed = quotes[y, job]
            for f, g in zip(
                ("total", "q_inside", "q_end", "residual", "absent"),
                ("gaps", "q_inside", "q_end", "residual", "absent"),
                strict=True,
            ):
                require(c[f] == int(observed[g]), "типы разрыва")
            counts[job] = c
        for mode, field in (("P", "total"), ("Q", "residual")):
            key = y, mode

            def select(table, key=key):
                return [r for r in table if (r["years"], r["scenario"]) == key]

            uses, current, issue_count, minimum, reached, now = goals(
                select(hist), select(witness)
            )
            level = reference[key]
            pairs = counts["train_pairs"][field]
            require(
                pairs == int(level["distinct_missing"]) == sizes[y, "train", mode],
                "разные пары",
            )
            require(
                current == counts["current"][field] == sizes[y, "current", mode]
                and counts["common"][field] == sizes[y, "common", mode],
                "текущие даты",
            )
            total = sum(train[t]["total"] for t in dates)
            require(
                uses
                == sum(train[t]["missing_" + mode.lower()] for t in dates)
                == counts["train_uses"][field]
                == int(level["missing"]),
                "повторные включения",
            )
            k = F(uses, total - uses)
            require(
                k == F(level["threshold"])
                and training.interval(total, uses, k)[0] == 0,
                "равенство не дает строгий знак",
            )
            require(int(budget[key]["joint_minimum"]) == minimum, "бюджет")
            results.append(
                {
                    "years": y,
                    "scenario": mode,
                    "months": len(dates),
                    "train_pairs": pairs,
                    "train_uses": uses,
                    "current": current,
                    "common": counts["common"][field],
                    "union_issues": issue_count,
                    "minimum_80": minimum,
                    "witness_uses": reached,
                    "witness_current": now,
                    "threshold": k,
                }
            )
    return results, out


if __name__ == "__main__":
    result, follow = joint()
    target = Path(sys.argv[1])
    target.mkdir(parents=True, exist_ok=False)
    for name, data in [("priorities", result), ("subsequent", follow)]:
        with (target / (name + ".csv")).open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=data[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(data)
    summary = {
        "first_joint_calendar_month": "1977-11",
        "full_common_calendar_years": 44,
        "verified_calendar_windows": 530,
        "portfolios_run": 0,
        "wind_requests": 0,
        "wind_requests_saved": "UNKNOWN",
        "realized_effect": "UNKNOWN",
    }
    (target / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
