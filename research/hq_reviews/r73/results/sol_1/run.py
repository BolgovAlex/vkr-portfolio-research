"""Повторить аналитические и изолированные проверки комиссии R73"""

import argparse
import csv
import json
import sys
import tempfile
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
from typing import Any

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))  # Локальные модули для запуска с -I

from adapter import CENT_MICRO, FEES, GAMMA, cap_bounds, process, two_moments
from chapter import section
from experiments import (
    BASE_CASH, CAPITAL, DESIRED, DOWN, MARK, RIGHT, SOL_R58, UP, Issue, cash_rows, joint_cash_intervals,
    load_dependencies, load_module, multi_packet, neighbor_rows, one_packet, packet_request, require, target_checks, target_request,
)


R73 = Path("research/hq_reviews/r73")
BASE = "2e37827873a9844e8678d87b75c321373ab1b54d"
SOURCE = "c2162facf06821a7fe9de02d1195776b2c275dd9"


def verify_inputs(root: Path) -> dict[str, str]:
    checked = {}
    for line in (ROLE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, key = line.split(maxsplit=1)
        path = root / key
        if not path.is_file():
            raise Issue("UNKNOWN", key, "закрепленный файл отсутствует")
        observed = sha256(path.read_bytes()).hexdigest()
        require(expected == observed, key, "SHA-256 отличается от закрепленной версии")
        checked[key] = observed
    return checked


def inventory(dest):
    return {path.relative_to(dest).as_posix(): sha256(path.read_bytes()).hexdigest()
            for path in sorted(dest.rglob("*")) if path.is_file()}


def mismatched_reserve(assembly, directory):
    dest = assembly.build(directory, 3)
    target = dest / SOL_R58
    old, new = assembly.CHANGES[SOL_R58]
    original = target.read_bytes()
    require(original.count(old) == 1, "mixed/R58", "нет однозначного определения ставки")
    target.write_bytes(original.replace(old, new))
    outcome = {}
    for rate in FEES:
        try:
            assembly.verify(dest, rate)
        except ValueError:
            outcome[str(rate)] = "STOP"
        else:
            raise Issue("STOP", "mixed/verify", "принята сборка с подменой только ставки R58")
    return dict(scope="SYNTHETIC_ONLY", changed_file=SOL_R58, target_bp=3, reservation_bp=10, verification=outcome)


def layer(case, rate, raw, target, sent):
    return dict(
        scope="SYNTHETIC_ONLY", case=case, bp=rate, continuous_shares=raw, target_shares=target,
        round_residual_shares=target-raw, cash_clipped_shares=target-sent, sent_shares=sent,
    )


def exact_thresholds(cash):
    price_micro = MARK * CENT_MICRO
    step = F(price_micro, CAPITAL)
    _, variance = two_moments(UP, DOWN)
    shift_bp = 10_000 * GAMMA * variance * step
    require(all(step <= min(cap_bounds(F(rate, 10_000))) for rate in FEES),
            "target/one_share", "общий пример расходится с условием положительного лота")
    by_case = {(row["case"], row["bp"]): row for row in cash}
    old = by_case["base", 3]
    new = by_case["base", 10]
    claimed_sent = old["sent"]
    new_limiting_reserve = claimed_sent * new["limit_cents"] * (CENT_MICRO + 10)
    new_paid_if_executed_at_mark = claimed_sent * MARK * (CENT_MICRO + 10)
    require(claimed_sent == 10 and new["sent"] == 9 and new_paid_if_executed_at_mark <= BASE_CASH < new_limiting_reserve,
            "counterexample", "нет разницы между поздней оплатой и лимитным допуском")
    return dict(
        mean_continuous_lower_bp=3, mean_continuous_upper_bp=10,
        mean_lot_lower_bp=3+shift_bp, mean_lot_upper_bp=10+shift_bp,
        one_lot_step=step, counterexample=dict(
            scope="SYNTHETIC_ONLY", old_sent=claimed_sent, correct_sent_10=new["sent"], initial_micro=CAPITAL,
            cash_micro=BASE_CASH, old_reserve_micro=old["reserve_micro"], new_reserve_if_kept_micro=new_limiting_reserve,
            reserve_shortfall_micro=new_limiting_reserve-BASE_CASH, shortfall_over_initial=F(new_limiting_reserve-BASE_CASH, CAPITAL),
            hypothetical_total_at_mark_micro=new_paid_if_executed_at_mark, right_micro=RIGHT,
            hypothetical_fee_at_mark_3_micro=claimed_sent*MARK*3, hypothetical_fee_at_mark_10_micro=claimed_sent*MARK*10,
            hypothetical_fee_difference_over_initial=F(claimed_sent*MARK*7, CAPITAL),
        ),
    )


def study(root: Path):
    assembly = load_module("_r73_sol1_assembly", root / R73 / "assemble.py")
    targets, neighbors, cash, intervals, multi, orders, layers = [], [], [], joint_cash_intervals(), [], [], []
    builds = {}
    controls = []
    with tempfile.TemporaryDirectory() as work:
        for rate in FEES:
            dest = assembly.build(Path(work) / str(rate), rate)
            verified = assembly.verify(dest, rate)
            builds[rate] = dict(verified_files=verified, hashes=inventory(dest))
            r58, certificate, account = load_dependencies(dest)
            require(r58.FEE_BP == rate and r58.FEE == F(rate, 10_000), "R58/rate", "неверная ставка загруженной сборки")
            target = target_checks(rate, certificate, account)
            targets.append(target)
            neighbors.extend(neighbor_rows(target))
            cash.extend(cash_rows(r58, rate))
            case, details = multi_packet(r58, rate)
            multi.append(case)
            orders.extend(details)
            q = target["shares"]
            sent_target = one_packet(r58, rate, CAPITAL, q)["sent"]
            layers.append(layer("analytic_target", rate, target["real_shares"], q, sent_target))
            layers.append(layer("fixed_desired", rate, F(DESIRED), DESIRED, one_packet(r58, rate, BASE_CASH)["sent"]))
            controls.append(dict(
                bp=rate, zero_both=process(target_request(rate, 600, -600)),
                capped_both=process(target_request(rate, 700, -500)),
                packet_zero=one_packet(r58, rate, BASE_CASH, 0), packet_exactly_at_right=one_packet(r58, rate, BASE_CASH+RIGHT),
            ))
        mixed = mismatched_reserve(assembly, Path(work) / "mixed")
    left, right = (builds[rate]["hashes"] for rate in FEES)
    changed = {key for key in left if left[key] != right[key]}
    require(left.keys() == right.keys() and changed == set(assembly.CHANGES) | {assembly.PROGRAM},
            "assembly/diff", "у сборок меняются поля вне оговоренных определений и описи")
    return builds, sorted(changed), dict(
        target=targets, neighbors=neighbors, cash=cash, cash_intervals=intervals, multi=multi, multi_orders=orders, layers=layers,
        example=dict(request=target_request(3), response=process(target_request(3))),
        checks=dict(
            scope="SYNTHETIC_ONLY", unchanged_action_controls=controls, mixed_reserve=mixed,
            packet_example=dict(request=packet_request(10, BASE_CASH), response=process(packet_request(10, BASE_CASH))),
            unknown_target=process(dict(target_request(3), price_cents=None)),
            invalid_packet=process(dict(packet_request(10, BASE_CASH), cash_micro=True)),
            **exact_thresholds(cash),
        ),
    )


def calculate(root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    root = root.resolve()
    receipt: dict[str, Any] = dict(
        role="sol_1", base_revision=BASE, source_revision=SOURCE, scope="SYNTHETIC_ONLY",
        solver_calls=0, trade_paths=0, new_market_run="STOP", configuration_budget="UNKNOWN", annual_result_at_10bp="UNKNOWN",
    )
    try:
        receipt["inputs_sha256"] = verify_inputs(root)
        builds, changed, output = study(root)
    except Issue as error:
        return dict(receipt, status=error.status, issues=[dict(key=error.key, reason=str(error))]), {}
    except ValueError:
        return dict(receipt, status="STOP", issues=[dict(key="assemble.py", reason="закрепленная сборка отклонена")]), {}
    receipt.update(status="OK", issues=[], verified_builds=builds, changed_source_files=changed, fee_definitions_changed=7)
    return receipt, output


def scalar(value):
    return str(value) if isinstance(value, F) else value


def write(destination: Path, receipt, output):
    destination.mkdir(parents=True, exist_ok=False)
    for name in ("target", "neighbors", "cash", "cash_intervals", "multi", "multi_orders", "layers"):
        if rows := output.get(name):
            with (destination / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows({key: scalar(value) for key, value in row.items()} for row in rows)
    objects = {"receipt": receipt, **{name: output[name] for name in ("example", "checks") if name in output}}
    for name, value in objects.items():
        (destination / f"{name}.json").write_text(
            json.dumps(value, default=scalar, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    (destination / "section.md").write_text(section(receipt, output), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    receipt, output = calculate(args.root)
    write(args.destination, receipt, output)
    return 0 if receipt["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
