"""Статическая чувствительность закрытий R68 к пересмотру одной общей цены"""

import csv
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import combinations
from pathlib import Path


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = load("api")
MODELS = "HBM"
PAIRS = tuple(x+y for x, y in combinations(MODELS, 2))
BASE = "e85363a606d573c6b65d4d3251a2648af7edb4e8"
SHARED = Path("research/hq_reviews/r117/shared")
FIELDS = ("old_1", "old_2", "main", "cta_first")


def read(folder, name):
    with (folder / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def index(rows, *fields):
    result = {}
    for row in rows:
        key = tuple(row[f] for f in fields)
        if key in result:
            raise ValueError(f"Дублирован ключ {key}")
        result[key] = row
    return result


def complete_sum(values):
    total = 0
    for value in values:
        if value is None:
            return None
        total += value
    return total


def difference(left, right):
    return None if left is None or right is None else left - right


def verify_batches(batches, dates):
    batch = index(batches, "model", "execution")
    index(batches, "model", "signal")
    previous = dict(zip(dates[1:], dates))
    for (m, day), b in batch.items():
        if m not in MODELS or previous.get(day) != b["signal"] or int(b["lines"]) < 0:
            raise ValueError("Нарушена связь пакета с календарем счета")
    for day in {k[1] for k in batch}:
        if any((m, day) not in batch for m in MODELS):
            raise ValueError("Не хватает пакета книги")
    return batch


def closing_data(folder):
    lots = index(read(folder, "r68_lots"), "model", "date", "issue")
    accounts = index(read(folder, "r68_accounts"), "model", "date")
    prices = index(read(folder, "session"), "issue", "date")
    dates = sorted({d for _, d in accounts})
    if set(accounts) != {(m, d) for m in MODELS for d in dates}:
        raise ValueError("Неполная дата сравнения")
    batch = verify_batches(read(folder, "r68_batches"), dates)
    positions = defaultdict(dict)
    for (m, day, i), row in lots.items():
        if (m, day) not in accounts or (i, day) not in prices:
            raise ValueError("Нет обязательного ключа счета или сессии")
        positions[m, day][i] = row

    days, packages, cases = [], [], []
    states = Counter()
    seen_issues = set()
    prior = {m: {} for m in MODELS}
    blocked = {m: set() for m in MODELS}
    for day in dates:
        daily = {"date": day}
        nav = {}
        quantities = defaultdict(dict)
        bases = defaultdict(set)
        invalid = set()
        for m in MODELS:
            account = accounts[m, day]
            nav[m] = Fraction(int(account["nav_micro"]), 1000000)
            rows = positions[m, day]
            carried = {i: (r["prior"], r["prior_cents"]) for i, r in rows.items()
                       if int(r["prior"]) > 0}
            if carried != prior[m]:
                raise ValueError("Расхождение количества или цены между соседними записями")
            prior[m] = {i: (r["current"], r["close_cents"]) for i, r in rows.items()
                        if int(r["current"]) > 0}
            changed = 0
            values = []
            for i, lot in rows.items():
                mark = prices[i, day]
                e = api.exposure(lot, mark)
                qty = e["qty"]
                changed += qty != int(lot["prior"])
                if qty == 0:
                    states[e["status"]] += 1
                    blocked[m].discard(i)
                    continue
                # Не возобновляем перенос через неподтвержденную единицу или разрыв
                if e["status"] in ("OUTSIDE", "UNKNOWN_UNIT"):
                    blocked[m].add(i)
                elif i in blocked[m]:
                    e.update(status="UNKNOWN_UNIT", main_delta=None, cta_delta=None)
                if e["status"] in ("OUTSIDE", "UNKNOWN_UNIT"):
                    invalid.add(i)
                states[e["status"]] += 1
                states["entries"] += int(lot["prior"]) == 0
                states["two_paths"] += mark["paths"] == "2"
                seen_issues.add(i)
                values.append(e)
                quantities[i][m] = qty
                bases[i].add(None if e["baseline"] is None else e["baseline"] / qty)

            total = complete_sum(v["baseline"] for v in values)
            if total is not None and total * 1000000 != int(account["stock_micro"]):
                raise ValueError("Остатки не объясняют stock_micro")
            states["stock_checks"] += total is not None
            if (m, day) in batch:
                b = batch[m, day]
                if changed > int(b["lines"]):
                    raise ValueError("Изменений больше числа строк в пакете")
                packages.append(dict(model=m, signal=b["signal"], execution=day,
                                     lines=int(b["lines"]), changed=changed))
            elif changed:
                raise ValueError("Изменение без пакета")
            daily[m + "_count"] = len(values)
            for name in ("main", "cta"):
                daily[m + "_" + name] = complete_sum(v[name + "_delta"] for v in values)

        daily["unique"] = len(quantities)
        daily["both_or_more"] = sum(len(d) >= 2 for d in quantities.values())
        daily["all_three"] = sum(len(d) == 3 for d in quantities.values())
        daily["status"] = "COMPLETE" if quantities else "EMPTY"
        for pair in PAIRS:
            x, y = pair
            daily[pair + "_gap"] = nav[x] - nav[y]
            for name in ("main", "cta"):
                delta = difference(daily[x + "_" + name], daily[y + "_" + name])
                daily[pair + "_" + name] = delta
                if delta is None:
                    daily["status"] = "UNKNOWN"
        for i in sorted(quantities, key=int):
            if len(bases[i]) != 1 or None in bases[i] or i in invalid:
                daily["status"] = "UNKNOWN"
                states["incomparable"] += 1
                continue
            p = next(iter(bases[i]))
            src = prices[i, day]
            alternatives = [api.positive(src[f]) for f in FIELDS]
            disputed = any(v is not None and v != p for v in alternatives)
            states["disputed"] += disputed
            states["double_keys"] += src["paths"] == "2"
            qty = {m: quantities[i].get(m, 0) for m in MODELS}
            for pair in PAIRS:
                x, y = pair
                info = api.boundary(nav[x] - nav[y], qty[x] - qty[y], p, alternatives)
                cases.append(dict(date=day, issue=i, pair=pair, **qty, **info))
        days.append(daily)
    return days, packages, cases, states, len(seen_issues)


def control(cases):
    """Три вложенные области, во всех отбор по точным величинам с сохранением равенств"""
    selection = defaultdict(list)
    bounds = []
    for pair in PAIRS:
        rows = [r for r in cases if r["pair"] == pair]
        for scope in ("EITHER", "BOTH", "ALL3"):
            if scope == "EITHER":
                group = [r for r in rows if any(r[m] for m in pair)]
            else:
                required = pair if scope == "BOTH" else MODELS
                group = [r for r in rows if all(r[m] for m in required)]
            valid = [r for r in group if r["admissible"] and r["gap"]]
            constant = [r for r in group if r["dq"] == 0]
            outside = [r for r in group if r["admissible"] is False]
            summary: dict = dict(pair=pair, scope=scope, keys=len(group), equal_qty=len(constant),
                           nonpositive=len(outside), positive=len(valid),
                           tied_at_base=sum(r["dq"] != 0 and not r["gap"] for r in group),
                           flip_one_cent=sum(r["cent_move"] in (-1, 1) for r in group),
                           dates_one_cent=len({r["date"] for r in group if r["cent_move"] in (-1, 1)}))
            for metric, field, pool, extreme in (
                ("max_per_usd", "dq", group, max),
                ("max_per_bp", "usd_per_bp", group, max),
                ("min_usd", "move", valid, min),
                ("min_bp", "bp", valid, min),
            ):
                target = extreme((abs(r[field]) for r in pool), default=None)
                summary[metric] = target
                ties = [r for r in pool if abs(r[field]) == target]
                summary[metric + "_n"] = len(ties)
                for r in ties:
                    selection[r["date"], r["issue"], pair].append(scope + "_" + metric)
            if scope == "ALL3":
                for pool, label in ((constant, "constant_example"), (outside, "impossible_example")):
                    if pool:
                        selection[pool[0]["date"], pool[0]["issue"], pair].append(label)
            bounds.append(summary)
    for r in cases:
        k = r["date"], r["issue"], r["pair"]
        if r["moves"]:
            selection[k].append("direct")
        if r["cent_move"] in (-1, 1):
            selection[k].append("one_cent")
    return bounds, selection


def sign(x):
    return int(x > 0) - int(x < 0)


def ranking(signs):
    # При строгом сравнении старшая книга выигрывает у двух других
    wins = dict.fromkeys(MODELS, 0)
    for pair, s in signs.items():
        wins[pair[0]] += s
        wins[pair[1]] -= s
    ranks = sorted(set(wins.values()), reverse=True)
    return ">".join("=".join(m for m in MODELS if wins[m] == t) for t in ranks)


def joint_order(rows):
    """Все положительные цены одной бумаги, включая каждое точное равенство"""
    first = rows[0]
    price = first["price"]
    cuts = sorted({r["move"] for r in rows if r["admissible"]})
    left = -price
    out = []
    for right in [*cuts, "INF"]:
        # Знак сразу справа от левой границы, включая случай нуля в ней
        signs = {r["pair"]: sign(r["gap"] + r["dq"] * left) or sign(r["dq"]) for r in rows}
        out.append(dict(date=first["date"], issue=first["issue"], kind="OPEN",
                        lower=left, upper=right, order=ranking(signs)))
        if right != "INF":
            signs = {r["pair"]: sign(r["gap"] + r["dq"] * right) for r in rows}
            out.append(dict(date=first["date"], issue=first["issue"], kind="POINT",
                            lower=right, upper=right, order=ranking(signs)))
            left = right
    return out


def analyze(folder):
    days, packages, cases, states, issues = closing_data(folder)
    bounds, tags = control(cases)
    candidates = [r for r in cases if all(r[m] for m in MODELS) and r["admissible"] and r["gap"]]
    closest = min(candidates, key=lambda r: (abs(r["bp"]), r["date"], int(r["issue"]), r["pair"]))
    joint = [r for r in cases if (r["date"], r["issue"]) == (closest["date"], closest["issue"])]
    for r in joint:
        tags[r["date"], r["issue"], r["pair"]].append("joint")
    selected_keys = {(day, i) for day, i, _ in tags}
    witnesses = []
    for r in cases:
        if (r["date"], r["issue"]) in selected_keys:
            labels = tags.get((r["date"], r["issue"], r["pair"]), ["same_price"])
            witnesses.append(dict(**r, selection="|".join(labels)))
    calls = {m: sum(d[m + "_count"] for d in days) for m in MODELS}
    total = sum(d["unique"] for d in days)
    one_cent = {(r["date"], r["issue"]) for r in cases
                if all(r[m] for m in MODELS) and r["cent_move"] in (-1, 1)}
    counts = Counter(d["status"] for d in days)
    status = {name: states[name] for name in
              ("OK", "CLOSED", "FLAT", "OUTSIDE", "UNKNOWN_UNIT", "UNKNOWN_PRICE", "UNKNOWN_QTY")}
    summary = {
        "source_sha": BASE, "scope": "R68_US_CLOSE_ONLY",
        "dates": dict(first=days[0]["date"], last=days[-1]["date"], total=len(days),
                      empty=counts["EMPTY"], comparable=counts["COMPLETE"],
                      unknown=counts["UNKNOWN"], stock_checks=states["stock_checks"]),
        "link": dict(batches=len(packages), lines=sum(b["lines"] for b in packages),
                     changes=sum(b["changed"] for b in packages),
                     batches_with_fewer_changes=sum(b["changed"] < b["lines"] for b in packages)),
        "positions": dict(rows=sum(status.values()), positive=sum(calls.values()), by_book=calls,
                          status=status, entries=states["entries"], unique_issues=issues,
                          keys=total, both_or_more=sum(d["both_or_more"] for d in days),
                          all_three=sum(d["all_three"] for d in days),
                          equal_three=sum(r["H"] == r["B"] == r["M"] and r["pair"] == "HB"
                                          for r in cases),
                          overlap_calls=states["two_paths"], overlap_keys=states["double_keys"]),
        "direct": dict(disputed_keys=states["disputed"], incomparable_keys=states["incomparable"],
                       changed_pair_dates={name: sum(d[p+"_"+name] not in (0, None)
                                           for d in days for p in PAIRS) for name in ("main", "cta")},
                       observed_reversals=sum(r["observed_reversal"] for r in cases),
                       extra_price_requests=0 if not counts["UNKNOWN"] and not states["disputed"]
                       else "UNKNOWN"),
        "cent_control": dict(shared_keys=len(one_cent), dates=len({d for d, _ in one_cent})),
        "closest_shared": dict(date=closest["date"], issue=closest["issue"], pair=closest["pair"],
                               move_usd=str(closest["move"]), shift_bp=str(closest["bp"])),
        "limits": dict(trading="STOP", strict_FE="STOP", actual_execution="UNKNOWN",
                       source_availability="UNKNOWN", influence_on_selection="UNKNOWN",
                       annual_risk="UNKNOWN", broad_market_25_years="UNKNOWN"),
    }
    tables = dict(dates=days, batches=packages, bounds=bounds, witnesses=witnesses,
                  joint=joint_order(joint))
    return summary, tables


def cell(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, bool):
        return int(value)
    return value


def write(root, out):
    summary, tables = analyze(root / SHARED)
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: cell(v) for k, v in row.items()})
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(load("chapter").render(summary, tables), encoding="utf-8")


if __name__ == "__main__":
    write(Path(sys.argv[1]), Path(sys.argv[2]))
