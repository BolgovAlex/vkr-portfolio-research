"""Воспроизведение вымышленных результатов R76 Sol 2."""

import argparse
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
from fractions import Fraction


sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapter import DATES, FIELDS, MICRO, START_NAV, fixed, log_days, process
from report import figure, section, usd
from synthetic import pair, terminal_loss_bounds, zero_then_positive


SOURCE_COMMIT = "ceceda5ab2e20e6132dc6ae6d36cf548f5961aba"
INPUTS = (
    (
        "research/hq_reviews/r71/layout/sessions.csv",
        "9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b",
    ),
    (
        "research/hq_reviews/r76/role.sha256",
        "53872455ad20d34abc923d92f0bbc54c92c373befa063ceec41e5aa1f166e079",
    ),
)
LOG_COLUMNS = ("log_daily_bp", "log_price_bp", "log_earned_bp", "log_fee_effect_bp")


def verify_inputs(repo):
    for relative, expected in INPUTS:
        path = repo / relative
        source = path.read_bytes()
        if sha256(source).hexdigest() != expected:
            raise ValueError(f"SHA-256 differs for {relative}")
        if relative == INPUTS[0][0]:
            calendar = csv.DictReader(StringIO(source.decode("utf-8")))
            if tuple(row["date"] for row in calendar) != DATES:
                raise ValueError("fixed adapter dates differ from the pinned calendar")


def daily(requests):
    for series, request in zip(("A", "B"), requests):
        rows = request["rows"]
        nav = [START_NAV, *(row["nav_micro"] for row in rows)]
        movements = [tuple(row[field] for field in FIELDS) for row in rows]
        _, logs = log_days(nav, movements)
        for row, log in zip(rows, logs, strict=True):
            yield {
                "series": series,
                "regime": request["regime"],
                **row,
                **dict(zip(LOG_COLUMNS, (fixed(value) for value in log))),
                "log_residual_exact_bp": str(sum(log[1:]) - log[0]),
            }


def episode_rows(results):
    for series, result in zip(("A", "B"), results):
        episode = result["episode"]
        for field in ("fall", "rebound_observed"):
            leg = episode[field]
            yield {
                "series": series,
                "leg": field,
                "from_date": leg["from_date"],
                "to_date": leg["to_date"],
                "transitions": leg["transitions"],
                "peak_nav_usd": fixed(Fraction(episode["peak_nav_micro"], MICRO)),
                **{
                    name.removesuffix("_micro") + "_usd": fixed(Fraction(amount, MICRO))
                    for name, amount in leg["signed_micro"].items()
                },
                **{f"{name}_fraction_of_peak": ratio for name, ratio in leg["fraction_of_peak"].items()},
                "recovery_right_censored": int(episode["recovery_right_censored"]),
            }


def risk_rows(results):
    terminal_a, terminal_b = (result["terminal_micro"] for result in results)
    for case, terminal_c in (("full", 106_000 * MICRO), ("missing_regime_2", None)):
        for threshold in (0, 10_000, 25_000):
            terminals = (terminal_a, terminal_b, terminal_c)
            lower, upper = terminal_loss_bounds(terminals, threshold)
            yield {
                "case": case,
                "status": "UNKNOWN" if terminal_c is None else "OK",
                "threshold_usd": threshold,
                "terminal_0_micro": terminal_a,
                "terminal_1_micro": terminal_b,
                "terminal_2_micro": terminal_c,
                "probability_lower": lower,
                "probability_upper": upper,
            }


def diagnostics(example):
    rows = example["rows"]
    prefix_end = "2020-02-03"
    prefix = rows[: DATES.index(prefix_end) + 1]
    return {
        "source_commit": SOURCE_COMMIT,
        "provenance": "SYNTHETIC_ONLY",
        "market_budget": "NOT_GRANTED",
        "prefix_end": prefix_end,
        "prefix_transitions": len(prefix),
        "incomplete": process(example | {"complete": False, "rows": prefix}),
        "missing_date": process(example | {"rows": rows[:-1]}),
        "missing_amount": process(example | {"rows": [rows[0] | {"earned_micro": None}, *rows[1:]]}),
        "duplicate_date": process(example | {"rows": [rows[0], *rows[:-1]]}),
        "nav_conflict": process(example | {"rows": [rows[0] | {"nav_micro": START_NAV + 1}, *rows[1:]]}),
        "zero_then_positive": process(zero_then_positive()),
    }


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(repo, out):
    verify_inputs(repo)
    requests = pair()
    results = [process(request) for request in requests]
    if any(result["status"] != "OK" for result in results):
        raise ValueError(f"synthetic fixture rejected: {results}")

    day_rows = list(daily(requests))
    neutral_row = day_rows[24]
    neutral = neutral_row | {
        field.removesuffix("_micro") + "_usd": usd(neutral_row[field])
        for field in ("nav_micro", *FIELDS)
    }
    risks = list(risk_rows(results))
    checks = diagnostics(requests[0])

    out.mkdir(parents=True, exist_ok=False)
    write_json(out / "example.json", {"request": requests[0], "response": results[0]})
    write_json(out / "drawdown.json", dict(zip(("A", "B"), results)))
    write_json(out / "diagnostics.json", checks)
    write_csv(out / "daily.csv", day_rows)
    write_csv(out / "episodes.csv", list(episode_rows(results)))
    write_csv(out / "risk.csv", risks)
    (out / "section.md").write_text(
        section(results, checks["zero_then_positive"], neutral, risks), encoding="utf-8"
    )
    (out / "figure.svg").write_text(figure(requests, results), encoding="utf-8")
    (out / "input.sha256").write_text(
        "".join(f"{digest}  {path}\n" for path, digest in INPUTS), encoding="utf-8"
    )
    output_manifest = [
        f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sorted(out.iterdir())
    ]
    (out / "output.sha256").write_text("".join(output_manifest), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.repo, args.out)
