"""R113 Astra. Статический расчет по четырем опубликованным таблицам TEST"""

from collections import Counter, defaultdict
import csv
from fractions import Fraction as F
import gzip
from hashlib import sha256
import importlib.util
from itertools import groupby
import json
from math import lcm
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
REVIEW = Path("research/hq_reviews/r113")
BASE = "3459660cb51494863ab2e47e34324144c61f16c9"
MANIFEST = "fc67a47f429aefeb21f4be8f06d3b6ba197779fd94b8fe44dd69ce6f76083779"
STEPS = range(72, 600)
MODELS = ("H", "B")
SCOPES = ("ALL", "H8", "B8")


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP {reason}")


def verify(root):
    path = root / REVIEW / "astra.sha256"
    require(sha256(path.read_bytes()).hexdigest() == MANIFEST, "manifest")
    for line in path.read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        require(sha256((root / name).read_bytes()).hexdigest() == digest, name)


def read(folder, table):
    with gzip.open(folder / f"{table}.csv.gz", "rt", encoding="utf-8", newline="") as file:
        yield from csv.DictReader(file)


def sign(x):
    return int(x > 0) - int(x < 0)


def total(values):
    """Попарное суммирование дробей с разными знаменателями между шагами"""
    items = list(values)
    while len(items) > 1:
        items = [a+b for a, b in zip(items[::2], items[1::2])] + (items[-1:] if len(items) % 2 else [])
    return items[0] if items else 0


def mean(items, field):
    return total(x[field] for x in items) / len(items)


def reconstruct(rows, trees):
    """Все оценки данного шага в целых единицах общего знаменателя d"""
    require([int(r["round"]) for r in trees] == [1, 2, 3, 4], "tree order")
    start = F(trees[0]["start"])
    require(all(F(v["start"]) == start for v in trees), "intercept")
    changes = [(F(t["a"])/2, F(t["b"])/2) for t in trees]
    d = lcm(60, start.denominator, *(v.denominator for pair in changes for v in pair))
    h = {r["key"]: int(r["h_sum"])*(d//60) for r in rows}
    initial = start.numerator * (d//start.denominator)
    stages = [dict.fromkeys(h, initial)]
    leaves = []
    for tree, (a, b) in zip(trees, changes, strict=True):
        lag, cut, train = (int(tree[k]) for k in ("lag", "cut", "left"))
        require(lag in (1, 3, 6, 9) and cut in (0, 25, 50, 100, 200, 500), "split")
        require(0 < train < 30000 and a*train + b*(30000-train) == 0, "leaf means")
        left = {r["key"] for r in rows if int(r[f"x{lag}"]) <= cut}
        inc_l, inc_r = (v.numerator*(d//v.denominator) for v in (a, b))
        stages.append({k: v + (inc_l if k in left else inc_r) for k, v in stages[-1].items()})
        leaves.append((lag, cut, train, a, b, left))
    return d, h, stages, leaves


def edge(model, scores, order, d):
    eighth, ninth = scores[order[7]], scores[order[8]]
    higher = sum(v > eighth for v in scores.values())
    tied = sum(v == eighth for v in scores.values())
    return dict(model=model, keys=" ".join(order[:8]), key8=order[7], key9=order[8],
                score8=str(F(eighth, d)), score9=str(F(ninth, d)), gap=F(eighth-ninth, d),
                distinct=len(set(scores.values())), higher=higher, at_boundary=tied,
                taken=8-higher, tie=int(eighth == ninth))


def errors(scores, y, keys, d):
    residuals = [scores[k]-d*y[k] for k in keys]
    return (F(sum(map(abs, residuals)), d*len(keys)),
            F(sum(e*e for e in residuals), d*d*len(keys)))


def outcomes(rows, h8, b8):
    """Последующие поля и контрольные флаги доступны только после отбора"""
    y = {}
    for r in rows:
        k, mark, close = r["key"], int(r["mark"]), int(r["close"])
        require(int(r["in_h"]) == int(k in h8) and int(r["in_b"]) == int(k in b8), "flags")
        require(mark > 0 and close > 0 and int(r["y"]) == 10000*(close-mark)//mark, "label")
        y[k] = int(r["y"])
    return y


def leaf_effects(t, stages, leaves, y, d, tables):
    changes = {}
    for j, (lag, cut, train, a, b, left) in enumerate(leaves, 1):
        changes[j] = 0
        for side, part, change, count in (("L", left, a, train), ("R", y.keys()-left, b, 30000-train)):
            n = len(part)
            # Изменение квадрата ошибки от прибавки c равно 2c(f-y)+c²
            prior = sum(stages[j-1][k] for k in part)
            realized = sum(y[k] for k in part)
            delta = 2*change*(F(prior, d)-realized) + change**2*n
            changes[j] += delta/len(y)
            tables["leaves"].append(dict(step=t, round=j, lag=lag, cut=cut, side=side,
                                         training=count, contribution=str(change), n=n, y_sum=realized,
                                         mean_y=F(realized, n) if n else None,
                                         reason="" if n else "NO_CURRENT_KEYS", delta_sse=delta,
                                         delta_mse_all=delta/len(y)))
    return changes


def regimes(rows, leaves, y, hs, bs, groups):
    """Два повторяющихся разбиения деревьев, один ключ на шаг без повторного веса"""
    require({(9, 0), (3, 500)} <= {(v[0], v[1]) for v in leaves}, "shared splits")
    for row in rows:
        k = row["key"]
        cell = int(int(row["x9"]) <= 0), int(int(row["x3"]) > 500)
        for group, include in (("ALL", True), ("H8", k in hs), ("B8", k in bs)):
            if include:
                counts = groups[group, *cell]
                counts["n"] += 1
                counts["y_sum"] += y[k]
                counts["negative"] += int(y[k] < 0)


def process_step(module, t, rows, trees, out, groups):
    chosen_h, chosen_b = module.top(rows)
    d, h, stages, leaves = reconstruct(rows, trees)
    _, published = module.scores(rows)
    require(all(v.numerator*d == v.denominator*stages[4][k] for k, v in published.items()),
            "reconstruction")
    orders = {name: module.ordered(scores)
              for name, scores in [("H", h), *((f"B{j}", v) for j, v in enumerate(stages))]}
    require((chosen_h, chosen_b) == (orders["H"][:8], orders["B4"][:8]), "reconstructed ranks")
    hs, bs = set(chosen_h), set(chosen_b)
    common = hs & bs
    y = outcomes(rows, hs, bs)
    regimes(rows, leaves, y, hs, bs, groups)
    block = (t-72)//12
    ident = dict(step=t, block=block)
    leaf_changes = leaf_effects(t, stages, leaves, y, d, out)
    b = stages[4]
    boundaries = dict(step=t, block=block)
    for model, chosen, scores in (("H", chosen_h, h), ("B", chosen_b, b)):
        cut = scores[chosen[-1]]
        tied = {k for k in scores if scores[k] == cut}
        taken = tied.intersection(chosen)
        included = sum(y[k] for k in taken)
        full = sum(y[k] for k in tied)
        boundaries[model+"_tied"] = len(tied)
        boundaries[model+"_taken"] = len(taken)
        boundaries[model+"_selected_sum"] = included
        boundaries[model+"_tied_sum"] = full
        boundaries[model+"_key_term"] = (included-F(full*len(taken), len(tied)))/8
    out["boundary"].append(boundaries)
    matched = {}
    for scope, keys in zip(SCOPES, (y.keys(), hs, bs), strict=True):
        for model, scores in (("H", h), ("B", b)):
            mae, mse = errors(scores, y, keys, d)
            matched[scope, model] = (mae, mse)
    for model, selected in (("H", hs), ("B", bs)):
        mae, mse = matched["ALL", model]
        out["forecast"].append(dict(step=t, model=model, n=len(y), mae=mae, mse=mse,
                                    selected_mean=F(sum(y[k] for k in selected), 8), overlap=len(common)))
    for scope in SCOPES:
        ah, sh = matched[scope, "H"]
        ab, sb = matched[scope, "B"]
        out["errors"].append(dict(**ident, scope=scope, n=500 if scope == "ALL" else 8,
                                  mae_h=ah, mae_b=ab, mae_diff=ab-ah, mse_h=sh, mse_b=sb, mse_diff=sb-sh))

    ah, sh = matched["ALL", "H"]
    ab, sb = matched["ALL", "B"]
    h_sum, b_sum = sum(y[k] for k in hs), sum(y[k] for k in bs)
    ranks = {m: {key: i for i, key in enumerate(orders[m], 1)} for m in ("H", "B4")}
    for k in sorted(hs | bs):
        side = "COMMON" if k in common else "H_ONLY" if k in hs else "B_ONLY"
        weight = int(k in bs)-int(k in hs)
        out["components"].append(dict(**ident, key=k, side=side, rank_h=ranks["H"][k],
                                      rank_b=ranks["B4"][k], h=F(h[k], d), b=F(b[k], d), y=y[k],
                                      gap_contribution=F(weight*y[k], 8),
                                      mse_diff_contribution=F((b[k]-d*y[k])**2-(h[k]-d*y[k])**2, d*d*500)))
    shared = sum(y[k] for k in common)
    boundaries["score_groups_term"] = F(b_sum-h_sum, 8)-boundaries["B_key_term"]+boundaries["H_key_term"]
    out["selection"].append(dict(**ident, overlap=len(common), common_sum=shared,
                                 h_only_sum=h_sum-shared, b_only_sum=b_sum-shared,
                                 h_mean=F(h_sum, 8), b_mean=F(b_sum, 8), diff=F(b_sum-h_sum, 8),
                                 mse_diff=sb-sh, mae_diff=ab-ah,
                                 reversal=int(sign(sb-sh)*sign(b_sum-h_sum) == 1)))
    out["ranks"].append(dict(**ident, **edge("H", h, orders["H"], d)))
    prior = None
    for j, scores in enumerate(stages):
        name = f"B{j}"
        selected = set(orders[name][:8])
        rank = edge(name, scores, orders[name], d)
        out["ranks"].append(dict(**ident, **rank))
        mae, mse = errors(scores, y, y.keys(), d) if j < 4 else (ab, sb)
        realized = F(sum(y[k] for k in selected), 8)
        row: dict = dict(**ident, round=j, mae=mae, mse=mse, mean_y=realized, overlap_h=len(selected & hs),
                   mae_vs_h=mae-ah, mse_vs_h=mse-sh, mean_y_vs_h=realized-F(h_sum, 8), tie=rank["tie"])
        previous = set(orders[f"B{j-1}"][:8]) if j else set()
        row["replacements"] = len(selected-previous) if j else None
        row["reason"] = "" if j else "INITIAL_CONSTANT"
        for field in ("mae", "mse", "mean_y"):
            diff = field + "_vs_h"
            row["delta_"+field] = row[field]-prior[field] if prior else None
            row["flip_"+field] = int(row[diff]*prior[diff] < 0) if prior else None
        if prior:
            require(row["delta_mse"] == leaf_changes[j], "leaf decomposition")
        out["stages"].append(row)
        prior = row


def compute(root):
    verify(root)
    folder = root / REVIEW / "shared"
    fits = defaultdict(list)
    for tree in read(folder, "fit"):
        fits[int(tree["step"])].append(tree)
    require(set(fits) == set(STEPS), "tree coverage")
    tables = defaultdict(list)
    cells = defaultdict(Counter)
    module = load("ranking")
    groups = groupby(read(folder, "predict"), lambda row: int(row["step"]))
    for step, (t, group) in zip(STEPS, groups, strict=True):
        require(step == t, "step coverage")
        process_step(module, t, list(group), fits[t], tables, cells)
    for scope in SCOPES:
        for i in (0, 1):
            for j in (0, 1):
                cell = cells[scope, i, j]
                n = cell["n"]
                tables["regimes"].append(dict(scope=scope, x9_le_0=i, x3_gt_500=j, n=n,
                    negative=cell["negative"], y_sum=cell["y_sum"], mean_y=F(cell["y_sum"], n) if n else None,
                    reason="" if n else "NO_KEYS"))
    return tables


def ledger(folder):
    books = {m: {} for m in MODELS}
    for r in read(folder, "ledger"):
        model, t = r["model"], int(r["step"])
        if model not in books:
            continue
        require(r["budget"] == "1" and t not in books[model], "ledger key")
        books[model][t] = {k: int(r[k]) for k in ("nav", "nav_after", "gross")} | {"gate": r["gate"]}
    status = json.loads((folder / "status.json").read_text(encoding="utf-8"))
    require(status["stopped"] == [], "technical stop")
    for m, book in books.items():
        require(set(book) == set(STEPS), "ledger dates")
        end = 100000 * 10**6
        for t in STEPS:
            require(book[t]["nav"] == end and end > 0, "NAV continuity")
            end = book[t]["nav_after"]
        require(Counter(row["gate"] for row in book.values()) == status["gates"][m], "gates")
    return books


def block_row(i, panel, selected, books):
    first = 72+12*i
    steps = range(first, first+12)
    values = dict(block=i, first=first, last=first+11)
    require(len(panel) == 12 and len(selected) == 12, "block size")
    for field in ("mae_h", "mae_b", "mse_h", "mse_b", "mse_diff", "mae_diff"):
        values[field] = mean(panel, field)
    for m, field in (("H", "h_mean"), ("B", "b_mean")):
        v = books[m]
        start, end = v[first]["nav"], v[first+11]["nav_after"]
        values[m+"_y"] = mean(selected, field)
        values[m+"_start"] = start
        values[m+"_end"] = end
        values[m+"_change"] = end-start
        values[m+"_loss"] = F(start-end, start)
        values[m+"_turnover"] = F(12*sum(v[t]["gross"] for t in steps), sum(v[t]["nav"] for t in steps))
        values[m+"_admitted"] = sum(v[t]["gate"] == "ADMITTED" for t in steps)
    values["y_diff"] = values["B_y"]-values["H_y"]
    values["change_diff"] = values["B_change"]-values["H_change"]
    values["growth_diff"] = values["H_loss"]-values["B_loss"]
    values["reversal_steps"] = sum(r["reversal"] for r in selected)
    values["opposite_growth"] = int(values["y_diff"]*values["growth_diff"] < 0)
    values["opposite_change"] = int(values["y_diff"]*values["change_diff"] < 0)
    return values


def compare(tables, books):
    metrics = ("mae_h", "mae_b", "mse_h", "mse_b")
    for i in [*range(44), "ALL"]:
        for scope in SCOPES:
            rows = [r for r in tables["errors"] if r["scope"] == scope and (i == "ALL" or r["block"] == i)]
            avg = {name: mean(rows, name) for name in metrics}
            tables["matched"].append(dict(block=i, scope=scope, steps=len(rows), n=sum(v["n"] for v in rows),
                                          **avg, mae_diff=avg["mae_b"]-avg["mae_h"],
                                          mse_diff=avg["mse_b"]-avg["mse_h"],
                                          b_lower_mse=sum(v["mse_diff"] < 0 for v in rows),
                                          b_lower_mae=sum(v["mae_diff"] < 0 for v in rows)))
            if i != "ALL" and scope == "ALL":
                selected = [r for r in tables["selection"] if r["block"] == i]
                tables["blocks"].append(block_row(i, rows, selected, books))


def by_stage(tables):
    previous = None
    for j in range(5):
        rows = [r for r in tables["stages"] if r["round"] == j]
        summary: dict = dict(round=j, steps=len(rows), ties=sum(r["tie"] for r in rows),
                       overlap_h=sum(r["overlap_h"] for r in rows),
                       sets_changed=sum(r["replacements"] > 0 for r in rows) if j else None,
                       replaced=sum(r["replacements"] for r in rows) if j else None,
                       reason="" if j else "INITIAL_CONSTANT")
        for field in ("mae", "mse", "mean_y"):
            diff = field + "_vs_h"
            summary[field] = mean(rows, field)
            summary[diff] = mean(rows, diff)
            summary["delta_"+field] = summary[field]-previous[field] if previous else None
            summary["flips_"+field] = sum(v["flip_"+field] for v in rows) if j else None
            summary["equal_"+field] = sum(v[diff] == 0 for v in rows)
            direction = 1 if field == "mean_y" else -1
            summary["better_"+field] = sum(direction*v[diff] > 0 for v in rows)
            summary["improved_"+field] = sum(direction*v["delta_"+field] > 0 for v in rows) if j else None
        tables["progress"].append(summary)
        previous = summary

    groups = defaultdict(list)
    for leaf in tables["leaves"]:
        groups[leaf["lag"], leaf["cut"], leaf["side"]].append(leaf)
    for (lag, cut, side), rows in sorted(groups.items()):
        n = sum(r["n"] for r in rows)
        tables["splits"].append(dict(lag=lag, cut=cut, side=side, trees=len(rows),
                                     steps=len({r["step"] for r in rows}), n=n,
                                     empty=sum(v["n"] == 0 for v in rows),
                                     mean_y=F(sum(r["y_sum"] for r in rows), n) if n else None,
                                     mean_increment=total(F(r["contribution"])*r["n"] for r in rows)/n if n else None,
                                     reason="" if n else "NO_CURRENT_KEYS",
                                     mse_contribution=total(r["delta_mse_all"] for r in rows)/len(STEPS)))
    stages = tables["progress"]
    require(total(r["mse_contribution"] for r in tables["splits"]) == stages[4]["mse"]-stages[0]["mse"],
            "MSE contributions")


def summarize(tables):
    selected, blocks = tables["selection"], tables["blocks"]
    boundary = tables["boundary"]
    best = [v for v in tables["matched"] if v["block"] == "ALL"]
    stages = tables["progress"]
    summary: dict = dict(role="astra", revision=BASE, manifest_sha256=MANIFEST, sample="TEST",
                   steps=len(selected), rows=best[0]["n"], trees=len(tables["leaves"])//2,
                   reconstructed=best[0]["n"], error_units={"mae": "bp", "mse": "bp^2", "y": "bp"},
                   differences="B minus H", matched=best, stages=stages, splits=tables["splits"],
                   overlap=sum(v["overlap"] for v in selected),
                   overlap_histogram=dict(sorted(Counter(v["overlap"] for v in selected).items())),
                   common_y_sum=sum(v["common_sum"] for v in selected),
                   mse_reversals=sum(v["reversal"] for v in selected),
                   mse_equal=sum(v["mse_diff"] == 0 for v in selected),
                   y_equal=sum(v["diff"] == 0 for v in selected),
                   y_diff=mean(selected, "diff"), score_groups_term=mean(boundary, "score_groups_term"),
                   regimes=tables["regimes"],
                   opposite_key_term=sum(v["diff"]*c["score_groups_term"] < 0
                                         for v, c in zip(selected, boundary, strict=True)),
                   fourth_mse_down_y_down=sum(v["round"] == 4 and v["delta_mse"] < 0 and v["delta_mean_y"] < 0
                                              for v in tables["stages"]),
                   fourth_flips={field: [r["step"] for r in tables["stages"]
                                         if r["round"] == 4 and r["flip_"+field]]
                                 for field in ("mse", "mae", "mean_y")},
                   models={}, blocks=len(blocks), block_counts={},
                   training_by_role="STOP", market_run="STOP", market_performance="UNKNOWN",
                   causal_effect="UNKNOWN", scope="TEST_ONLY", technical_stops=[])
    for model in MODELS:
        ranks = [v for v in tables["ranks"] if v["model"] == ("B4" if model == "B" else "H")]
        picks = [v for v in tables["components"] if v["side"] in ("COMMON", model+"_ONLY")]
        losses = [v["y"] for v in picks if v["y"] < 0]
        summary["models"][model] = dict(n=len(picks), y_sum=sum(v["y"] for v in picks),
            selected_mean=F(sum(v["y"] for v in picks), len(picks)),
            only_sum=sum(v["y"] for v in picks if v["side"] != "COMMON"),
            negative=len(losses), negative_sum=sum(losses),
            distinct_min=min(v["distinct"] for v in ranks), distinct_max=max(v["distinct"] for v in ranks),
            ties=sum(v["tie"] for v in ranks), key_term=mean(boundary, model+"_key_term"),
            key_places=sum(v["taken"] for v in ranks if v["tie"]),
            start=blocks[0][model+"_start"], end=blocks[-1][model+"_end"],
            nav_up=sum(r[model+"_change"] > 0 for r in blocks), nav_flat=sum(r[model+"_change"] == 0 for r in blocks),
            admitted=sum(r[model+"_admitted"] for r in blocks))
    for field in ("mae_diff", "mse_diff", "y_diff", "growth_diff", "change_diff"):
        summary["block_counts"][field] = {name: sum(sign(v[field]) == s for v in blocks)
                                         for name, s in (("negative", -1), ("zero", 0), ("positive", 1))}
    for field in ("opposite_growth", "opposite_change"):
        summary["block_counts"][field] = sum(v[field] for v in blocks)
    require(summary["y_diff"] == summary["score_groups_term"] + summary["models"]["B"]["key_term"]
            - summary["models"]["H"]["key_term"], "boundary decomposition")
    return summary


def analyze(root):
    tables = compute(root)
    compare(tables, ledger(root / REVIEW / "shared"))
    by_stage(tables)
    return tables, summarize(tables)


def number(value):
    return float(value) if isinstance(value, F) else value


def main(root, out):
    tables, summary = analyze(root)
    text = load("chapter").render(tables, summary)
    out.mkdir(exist_ok=True, parents=True)
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows({k: number(x) for k, x in row.items()} for row in rows)
    payload = json.dumps(summary, default=number, allow_nan=False, sort_keys=True,
                         ensure_ascii=False, indent=2)
    (out / "summary.json").write_text(payload + "\n", encoding="utf-8", newline="\n")
    (out / "section.md").write_text(text.rstrip() + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT OUTPUT")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
