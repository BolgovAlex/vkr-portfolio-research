"""R109 Astra. Анализ готовых оценок на входе и закрытии каждого шага"""

import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
REVIEW = Path("research/hq_reviews/r109")
REVISION = "d042b073f8d306273fe76b5fc277120c8381c998"
DIGEST = "34f134edef50d366c8e3157830fa3d14cbef77376769d13450141deea9f77c38"
MODELS = ("H", "B", "M")
BUDGETS = ("0", "1", "2", "ALL")
OLD = "PREVIOUS"
WIDTH = 12
COUNT = 50
START = 100_000_000_000


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def checked(path, expected):
    if not path.is_file():
        raise ValueError(f"UNKNOWN {path.name}")
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"STOP sha256/{path.name}")
    return data


def verify(root):
    manifest = checked(root / REVIEW / "astra.sha256", DIGEST)
    for line in manifest.decode("utf-8").splitlines():
        digest, name = line.split("  ", 1)
        checked(root / name, digest)


def value(row, field):
    if row.get(field) in ("", None):
        raise ValueError(f"UNKNOWN {field}")
    try:
        return int(row[field])
    except ValueError as exc:
        raise ValueError(f"STOP {field}") from exc


def chains(root):
    result = {}
    for filename, old in (("ledger.csv", False), ("previous.csv", True)):
        with (root / REVIEW / "shared" / filename).open(encoding="utf-8", newline="") as file:
            for row in csv.DictReader(file):
                model = row["model"]
                budget = OLD if old else row["budget"]
                if model not in MODELS or (old and row["mode"] != "NEXT") or (
                        not old and budget not in BUDGETS):
                    raise ValueError("STOP chain key")
                step = value(row, "step")
                series = result.setdefault((model, budget), {})
                if not 0 <= step < WIDTH * COUNT or step in series:
                    raise ValueError("STOP step")
                nav, close = value(row, "nav"), value(row, "nav_after")
                if close != (nav + value(row, "revaluation") + value(row, "earned")
                             - value(row, "slippage") - value(row, "fee")):
                    raise ValueError("STOP nav_after")
                series[step] = nav, close

    for model in MODELS:
        for budget in (*BUDGETS, OLD):
            series = result.get((model, budget), {})
            if len(series) != WIDTH * COUNT:
                raise ValueError(f"UNKNOWN steps/{model}/{budget}")
            points = [START]
            for step in range(WIDTH * COUNT):
                nav, close = series[step]
                if nav != points[-1]:
                    raise ValueError(f"STOP discontinuity/{model}/{budget}/{step}")
                points.append(close)
            yield (model, budget), points


def describe(stats, key, values):
    parts = stats.split(values, WIDTH)
    factors = [b.factor for b in parts]
    losses = [1 - f for f in factors]
    worst = stats.tail(losses)
    records = []
    for part in parts:
        start_step = WIDTH * part.number
        dd = part.draw
        record = dict(model=key[0], budget=key[1], block=part.number,
                      nav_start=part.start, nav_end=part.end, peak_step=dd.peak,
                      trough_step=dd.trough, drawdown=dd.depth, first_step=start_step,
                      last_step=start_step + WIDTH - 1, peak_nav=values[dd.peak + 1],
                      trough_nav=values[dd.trough + 1], peak_is_base=int(dd.peak == start_step - 1),
                      drawdown_no_base=part.no_base.depth,
                      base_effect=dd.depth - part.no_base.depth,
                      loss=losses[part.number], log_return=stats.log_rate(part.factor),
                      in_worst_five=int(part.number in worst.indices))
        record["return"] = part.factor - 1
        records.append(record)

    total = Fraction(values[-1], values[0])
    full = stats.drawdown(values)
    inner = max(parts, key=lambda b: b.draw.depth)
    impact = max(records, key=lambda r: r["base_effect"])
    negatives = sum(x > 0 for x in losses)
    summary = dict(model=key[0], budget=key[1], nav_start=values[0], nav_end=values[-1],
                   path_return=total - 1, path_log=stats.log_rate(total),
                   mean_log=stats.log_rate(total, COUNT), mean_return=-sum(losses) / COUNT,
                   negative_blocks=negatives, negative_share=Fraction(negatives, COUNT),
                   loss_p90=worst.next_loss, tail_loss=worst.mean,
                   worst_loss=max(losses), worst_blocks=worst.indices,
                   worst_drawdown_block=inner.number, max_block_drawdown=inner.draw.depth,
                   max_no_base=max(b.no_base.depth for b in parts),
                   base_changes=sum(b.draw.depth > b.no_base.depth for b in parts),
                   largest_base_effect=impact["base_effect"], base_block=impact["block"],
                   path_drawdown=full.depth, peak_step=full.peak, trough_step=full.trough,
                   path_no_base=stats.drawdown(values, include_base=False).depth,
                   cross_block=int(full.peak < WIDTH * (full.trough // WIDTH) - 1))
    return records, summary, factors


def comparisons():
    for k in (*BUDGETS, OLD):
        for left, right in (("B", "H"), ("H", "M"), ("B", "M")):
            yield (left, k), (right, k)
    for model in MODELS:
        for k in BUDGETS:
            yield (model, k), (model, OLD)


def calculate(root):
    verify(root)
    stats = load("blocks")
    blocks, paths, pairs, omissions = [], [], [], []
    factors = {}
    for key, values in chains(root):
        records, summary, factors[key] = describe(stats, key, values)
        blocks.extend(records)
        paths.append(summary)
    for left, right in comparisons():
        key = dict(left=left[0], left_budget=left[1], right=right[0], right_budget=right[1])
        result, removed = stats.compare(factors[left], factors[right])
        pairs.append(dict(**key, **result))
        omissions.extend(dict(**key, **row) for row in removed)
    return blocks, paths, pairs, omissions


def format_value(v):
    if isinstance(v, (Fraction, Decimal)):
        with localcontext() as ctx:
            ctx.prec = 70
            number = Decimal(v.numerator) / Decimal(v.denominator) if isinstance(v, Fraction) else v
            return format(number, ".18f")
    if isinstance(v, tuple):
        return json.dumps(v, separators=(",", ":"))
    return v


def write_csv(out, name, rows):
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: format_value(v) for k, v in row.items()})


def contributions(blocks, pairs):
    index = {(b["model"], b["budget"], b["block"]): b for b in blocks}
    rows = []
    for p in pairs:
        identity = {k: p[k] for k in ("left", "left_budget", "right", "right_budget")}
        for rank, i in enumerate(p["paired_blocks"], 1):
            left = index[p["left"], p["left_budget"], i]
            right = index[p["right"], p["right_budget"], i]
            rows.append(dict(**identity, rank=rank, block=i,
                             left_return=left["return"], right_return=right["return"],
                             paired_loss=left["loss"] - right["loss"],
                             both_gained=int(left["return"] > 0 and right["return"] > 0),
                             left_in_tail=left["in_worst_five"], right_in_tail=right["in_worst_five"]))
    return rows


def summary(blocks, paths, pairs, omissions):
    def group(part):
        return dict(pairs=len(part),
                    opposite_signs=sum(p["gap_sign"] * p["paired_sign"] < 0 for p in part),
                    paired_both_gained=sum(p["both_gained"] for p in part),
                    **{label: dict(changed_pairs=sum(p[label + "_count"] > 0 for p in part),
                                   changed_deletions=sum(p[label + "_count"] for p in part))
                       for label in ("log", "gap", "paired")})

    current = [p for p in pairs if p["right_budget"] != OLD]
    previous = [p for p in pairs if p["left_budget"] == OLD]
    versus = [p for p in pairs if p["right_budget"] == OLD and p["left_budget"] != OLD]
    return dict(
        role="astra", revision=REVISION, manifest_sha256=DIGEST,
        runtime="CPython 3.13", inputs=["shared/ledger.csv", "shared/previous.csv"],
        status="TEST_ONLY", market_run="STOP", market_risk="UNKNOWN", verified_market_years=0,
        units=dict(nav="micro USD", step="TEST", rates="unscaled", log="natural"),
        transitions_per_chain=COUNT * WIDTH, chains=len(paths), blocks=len(blocks),
        block_width=WIDTH, negative_blocks=sum(p["negative_blocks"] for p in paths),
        base_changed=sum(p["base_changes"] for p in paths),
        base_changed_current=sum(p["base_changes"] for p in paths if p["budget"] != OLD),
        path_exceeds_worst_block=sum(p["path_drawdown"] > p["max_block_drawdown"] for p in paths),
        worst_five="5/50", after_deletion="5/49", deletions=len(omissions),
        all_pairs=group(pairs), current_pairs=group(current), previous_pairs=group(previous),
        versus_previous=group(versus), lower_log_than_previous=sum(p["log_sign"] < 0 for p in versus),
        min_paired_tail_49=format_value(min(v["paired_tail"] for v in omissions)),
        paths=[{k: list(v) if isinstance(v, tuple) else format_value(v) for k, v in p.items()}
               for p in paths])


def main(root, out):
    blocks, paths, pairs, omissions = calculate(root)
    extra = contributions(blocks, pairs)
    info = summary(blocks, paths, pairs, omissions)
    section = load("chapter").render(blocks, paths, pairs, omissions, info)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in [("blocks", blocks), ("paths", paths), ("pairs", pairs),
                       ("omissions", omissions), ("paired_tail", extra)]:
        write_csv(out, name, rows)
    (out / "summary.json").write_text(json.dumps(info, ensure_ascii=False, indent=2,
                                                sort_keys=True) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
