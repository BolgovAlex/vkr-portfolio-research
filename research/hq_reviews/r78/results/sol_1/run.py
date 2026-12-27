"""Оборот архивных стартов R78 и чувствительность к знаменателю"""

import argparse
import csv
import hashlib
import io
import json
import sys
from fractions import Fraction as F
from pathlib import Path
from typing import Any


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from archive import YEARS, ArchiveIssue, read_batches, require
from chapter import section
from turnover import (
    ISOLATION_WIDTH, LINKS, PAIRS, REFERENCE_RADIUS, THRESHOLD,
    at_bound, contact, envelope, polynomial, witness,
)


BASE = "a8f9e38b6b6ebd6d7553b0bf5209d1171d1f83b0"
R78 = Path("research/hq_reviews/r78")
BATCHES, PERIODS = (R78 / "shared" / name for name in ("batches.csv", "periods.csv"))
INPUTS = (
    BATCHES, PERIODS, R78 / "HQ_REVIEW_R78.md", R78 / "CONTRACT.md", R78 / "REFERENCE_PROTOCOL.md",
    R78 / "REFERENCE_ADMISSION.md", Path("research/stage_close/s01/README.md"),
)


def load_bytes(root):
    try:
        manifest = (ROLE / "inputs.sha256").read_text(encoding="utf-8")
    except OSError as error:
        raise ArchiveIssue("STOP", "inputs.sha256", "Недоступна опись роли") from error
    entries = [line.split(maxsplit=1) for line in manifest.splitlines()]
    expected = {Path(key): sha for sha, key in entries}
    require(expected.keys() == set(INPUTS) and len(entries) == len(INPUTS), "inputs.sha256", "Опись расходится с выдачей")
    data, hashes, issues = {}, {}, []
    for path in INPUTS:
        key = path.as_posix()
        try:
            raw = (root / path).read_bytes()
        except OSError:
            issues.append(dict(status="UNKNOWN", key=key, reason="Недоступен закрепленный вход"))
            continue
        sha = hashlib.sha256(raw).hexdigest()
        if sha != expected[path]:
            issues.append(dict(status="STOP", key=key, reason="Расходится хеш закрепленного входа", observed=sha))
            continue
        data[path], hashes[key] = raw, sha
    return data, hashes, issues


def boundary_certificate(box, answer):
    side, lo, hi = answer.side, answer.lower, answer.upper
    limit = box.limit(side)
    if limit is None:
        limit = "-INF" if side == "lower" else "+INF"
    proof: dict[str, Any] = dict(
        bound=side, e_lower=lo, e_upper=hi, polynomial=list(answer.poly), limit_pp=limit,
        limit_attained=box.positive_pp + box.negative_pp == 0,
        strict_other_side_possible=answer.strict_possible,
    )
    if lo is None or hi is None:
        proof["type"] = "NO_CONTACT"
        return proof

    before, after = at_bound(box, lo, side), at_bound(box, hi, side)
    sign_before, sign_after = polynomial(answer.poly, lo), polynomial(answer.poly, hi)
    proof.update(type="EXACT" if lo == hi else "ISOLATED",
                 bound_at_e_lower_pp=before, bound_at_e_upper_pp=after,
                 polynomial_at_e_lower=sign_before, polynomial_at_e_upper=sign_after)
    if lo == hi:
        require(before == after == THRESHOLD and sign_before == sign_after == 0,
                "contact", "Точная граница не подтверждена")
    else:
        direction = 1 if side == "lower" else -1
        require(0 <= lo < hi < 1 and hi - lo <= ISOLATION_WIDTH
                and direction * (before - THRESHOLD) > 0 > direction * (after - THRESHOLD)
                and direction * sign_before > 0 > direction * sign_after,
                "contact", "Интервал не изолирует единственный корень")
    return proof


def confirmed_witnesses(terms, link, box, answer):
    lo, hi = answer.lower, answer.upper
    if lo is None or hi is None:
        plans = [("reference", REFERENCE_RADIUS)]
    elif lo == hi:
        plans = [("contact", lo)]
        if answer.strict_possible:
            plans.append(("strict", lo + min(ISOLATION_WIDTH, (1 - lo) / 2)))
    else:
        plans = [("strict", hi)]
    result = []
    for kind, radius in plans:
        endpoint = at_bound(box, radius, answer.side)
        if kind == "strict":
            crosses = endpoint < THRESHOLD if answer.side == "lower" else endpoint > THRESHOLD
            require(crosses, "witness", "Набор ошибок не дает строгий переход")
        for row in witness(terms, link, box, radius, answer.side):
            result.append(dict(probe=kind, radius=radius, bound=answer.side, difference_pp=endpoint, **row))
    return result


def reductions(terms, box, link, error):
    moves = witness(terms, link, box, error, "lower")
    grouped = {}
    for row in moves:
        grouped.setdefault(row["execution"], {})[row["model"]] = row
    ranked = []
    for day, by_model in grouped.items():
        b, m = by_model["B"], by_model["M"]
        ranked.append(dict(execution=day, radius=error, net_reduction_pp=b["reduction_pp"] + m["reduction_pp"],
                           B_reduction_pp=b["reduction_pp"], M_reduction_pp=m["reduction_pp"],
                           B_error=b["relative_error"], M_error=m["relative_error"]))
    ranked.sort(key=lambda row: (-row["net_reduction_pp"], row["execution"]))
    strongest = max(moves, key=lambda row: row["reduction_pp"])
    return ranked, dict(model=strongest["model"], execution=strongest["execution"], reduction_pp=strongest["reduction_pp"])


def vulnerability(case_rows):
    result = {}
    for link in LINKS:
        cases = [row for row in case_rows if row["pair"] == "B-M" and row["link"] == link]
        feasible = sorted((row for row in cases if row["contact"]["e_lower"] is not None),
                          key=lambda row: row["contact"]["e_lower"])
        if feasible:
            require(all(left["contact"]["e_upper"] < right["contact"]["e_lower"] for left, right in zip(feasible, feasible[1:])),
                    f"B-M/{link}", "Интервалы порога не позволяют упорядочить старты")
            result[link] = dict(first_year=feasible[0]["year"], by_increasing_radius=[row["year"] for row in feasible],
                                no_contact=[row["year"] for row in cases if row["contact"]["e_lower"] is None])
        else:
            nearest = min(cases, key=lambda row: row["contact"]["limit_pp"])
            result[link] = dict(first_year=None, no_contact=[row["year"] for row in cases],
                                closest_limit_year=nearest["year"], closest_limit_pp=nearest["contact"]["limit_pp"])
    return result


def measure(batches) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    annual = [
        dict(year=year, model=model, batches=len(items), gross_usd=sum(item.gross for item in items),
             proxy_turnover_pct=sum(item.turnover_pct for item in items), strict_status="UNKNOWN")
        for (year, model), items in sorted(batches.items())
    ]
    cases, witnesses, drivers = [], [], []
    for year in YEARS:
        for x, y in PAIRS:
            pair = f"{x}-{y}"
            terms = [(batch, sign) for model, sign in ((x, 1), (y, -1)) for batch in batches[year, model]]
            for link in LINKS:
                box = envelope(terms, link)
                nominal, _ = box.bounds(F())
                lower, upper = box.bounds(REFERENCE_RADIUS)
                answer = contact(box)
                cert = boundary_certificate(box, answer)
                item = dict(year=year, pair=pair, link=link, fixed_pp=box.fixed_pp, positive_pp=box.positive_pp,
                            negative_pp=box.negative_pp, proxy_pp=nominal, lower_at_reference_pp=lower,
                            upper_at_reference_pp=upper, contact=cert)
                cases.append(item)
                reports = confirmed_witnesses(terms, link, box, answer)
                witnesses.extend(dict(pair=pair, link=link, **row) for row in reports)
                if pair == "B-M":
                    error = answer.upper if answer.upper is not None else REFERENCE_RADIUS
                    ranked, strongest = reductions(terms, box, link, error)
                    item.update(driver_radius=error, largest_date_reduction=ranked[0], largest_batch_reduction=strongest)
                    drivers.extend(dict(year=year, link=link, rank=i, **row) for i, row in enumerate(ranked, 1))
    summary = dict(
        base=BASE, status="OK", result_scope="ARCHIVE_R70_US_DEVELOPMENT",
        strict_s01_status="UNKNOWN", reason="В архиве отсутствуют 99 точных предторговых знаменателей и верхняя оценка ошибки",
        units=dict(capital="USD", turnover="percent", differences="percentage points", error="relative to proxy"),
        threshold_pp=THRESHOLD, reference_error=REFERENCE_RADIUS,
        batches=sum(len(items) for items in batches.values()), fixed=sum(item.fixed for items in batches.values() for item in items),
        archive_fee_bp=3, s01_fee_bp=10, new_trade_commands=0,
        annual=annual, cases=cases, vulnerability_b_minus_m=vulnerability(cases),
    )
    return summary, witnesses, drivers


def csv_body(table):
    file = io.StringIO(newline="")
    writer = csv.DictWriter(file, fieldnames=list(table[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(table)
    return file.getvalue()


def build(root: Path) -> dict[str, Any]:
    try:
        data, hashes, issues = load_bytes(root)
        if issues:
            status = "STOP" if any(item["status"] == "STOP" for item in issues) else "UNKNOWN"
            return {"summary.json": dict(base=BASE, status=status, inputs_sha256=hashes, issues=issues)}
        summary, witnesses, drivers = measure(read_batches(data[BATCHES], data[PERIODS]))
    except ArchiveIssue as error:
        return {"summary.json": dict(base=BASE, status=error.status, key=error.key, reason=str(error))}
    except (ValueError, KeyError, TypeError, ArithmeticError) as error:
        return {"summary.json": dict(base=BASE, status="STOP", reason=str(error))}
    summary["inputs_sha256"] = hashes
    return {"summary.json": summary, "witnesses.csv": csv_body(witnesses), "drivers.csv": csv_body(drivers),
            "section.md": section(summary)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    files = build(args.root)
    args.output.mkdir(parents=True, exist_ok=False)
    for name, value in files.items():
        if name.endswith(".json"):
            value = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n"
        (args.output / name).write_text(value, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
