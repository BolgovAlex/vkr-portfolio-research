"""Recalculate one scenario regime from the frozen 2021 and tax input packages."""

import argparse
from contextlib import ExitStack
from datetime import date
from decimal import Decimal, localcontext
import sys
from pathlib import Path
from unittest.mock import patch

from .verify import SCOPES


def weight_limit_hook(default_hook, native_grid):
    def factory(profile, config, sessions, _cache):
        hooks = {
            tuple(native_grid[index:]): default_hook(profile, config, sessions, {})
            for index in range(len(native_grid))
        }

        def choose(context, profile_arg, config_arg, method, held, prices, nav, cash, fee, band, grid, seed):
            raw = context[4][method]
            allowed = tuple(
                alpha
                for alpha in grid
                if sum(Decimal(str(alpha * weight)) for weight in raw) <= Decimal("0.20")
            )
            assert allowed and allowed[-1] == 0
            return hooks[allowed](
                context,
                profile_arg,
                config_arg,
                method,
                held,
                prices,
                nav,
                cash,
                fee,
                band,
                allowed,
                seed,
            )

        return choose

    return factory


def run(package, output, scope, fee_bps, regime):
    sys.path.insert(0, str(package))
    from commission import digest, fee_settings, joint_runner, read, write
    from taxes.fiscal import explain, net_tape, result_at_year_end

    settings = read(package / "protocol.json")
    tax_file = package / "tax_model_protocol.json"
    tax = read(tax_file)
    dividend, coupon, gain = (
        Decimal(tax[name]) for name in ("dividend_rate", "coupon_rate", "capital_gains_rate")
    )
    initial = Decimal(settings["capital_usd"])
    origin = date.fromisoformat(settings["m05"]["calendar"])
    name = f"{origin}-{regime}.json.gz"
    gross = read(package / "fees" / "m05" / str(fee_bps) / name)
    engine = joint_runner(settings)
    plan = engine.load_plan()
    source, fingerprint = engine.benchmark(plan)
    calibration = read(engine.HERE / "calibration.json")
    assert fingerprint == calibration["benchmark_sha256"]
    unadjusted_market = engine.replace_market
    original_tapes = {}

    def with_net_cash_rights(*args, **kwargs):
        markets, windows, receipt = unadjusted_market(*args, **kwargs)
        original_tapes.update(markets)
        return {key: net_tape(tape, dividend, coupon) for key, tape in markets.items()}, windows, receipt

    if scope == "selected_scale":
        cases = list(engine.choices(plan, str(origin)))
    else:
        scale = 0.2 if scope == "scale_at_most_20_percent" else 1.0
        cases = [("conservative", method, scale) for method in ("markowitz", "kelly")]
    cash_dir = output / "accounts"
    cash_dir.mkdir(parents=True, exist_ok=True)
    fees = fee_settings(engine.STRESS.annual.execution_settings, fee_bps)
    with ExitStack() as hooks:
        hooks.enter_context(patch.object(engine.STRESS.annual, "execution_settings", fees))
        hooks.enter_context(patch.object(engine, "replace_market", with_net_cash_rights))
        hooks.enter_context(patch.object(engine, "OUT", cash_dir))
        if scope == "target_weights_at_most_20_percent":
            native_grid = fees(engine.paired.load_json(engine.STRESS.PROTOCOL))[3]["grid"]
            hooks.enter_context(
                patch.object(
                    engine.DEVELOPMENT,
                    "schedule_hook",
                    weight_limit_hook(engine.DEVELOPMENT.schedule_hook, native_grid),
                )
            )
        net = engine.archive_outcome((plan, source, calibration, cases), origin, regime)
    for key in ("market", "rolls", "frozen_caps_sha256"):
        assert net[key] == gross[key], key
    accounts = {}
    with localcontext() as money:
        money.prec = 40
        for key, book in net["outcomes"].items():
            row = {
                "withholding_only_loss_usd": book["terminal_loss_usd"],
                "complete": book["complete"],
                "stop": book["trace"]["stop"],
            }
            if scope == "selected_scale":
                before = gross["outcomes"][key]
                row["original_tax_free_loss_usd"] = before["terminal_loss_usd"]
            if row["complete"]:
                financials = explain(book, original_tapes[key.split("/")[0]], fee_bps, dividend, coupon)
                terminal = result_at_year_end(financials, gain, fee_bps)
                row.update(
                    after_tax_loss_usd=str(initial - terminal["nav_after_capital_tax"]),
                    year_end_realized_net_usd=str(terminal["realized_net"]),
                    year_end_capital_tax_usd=str(terminal["capital_tax"]),
                    cash_tax_withheld_usd=str(
                        sum(
                            (item["withholding"] for item in financials["cash_rights_paid"]),
                            Decimal(0),
                        )
                    ),
                    pending_rights_withholding_usd=str(
                        sum(
                            (item["withholding"] for item in financials["cash_rights_open"]),
                            Decimal(0),
                        )
                    ),
                    marks=financials["daily_marks"],
                    fees_usd=str(financials["fees"]),
                    fills=financials["fills"],
                )
                if scope == "selected_scale":
                    row["fills_equal"] = book["trace"]["fills_common"] == before["trace"]["fills_common"]
            accounts[key] = row
    write(
        output / f"{regime}.json.gz",
        {
            "scope": scope,
            "commission_bps_per_side": fee_bps,
            "regime": regime,
            "tax_protocol_sha256": digest(tax_file),
            "net_cash_account_sha256": digest(cash_dir / name),
            "outcomes": accounts,
        },
    )


def main():
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("--package", type=Path, required=True)
    command.add_argument("--output", type=Path, required=True)
    command.add_argument("--scope", choices=SCOPES, required=True)
    command.add_argument("--rate", type=int, required=True)
    command.add_argument("--regime", type=int, choices=range(3), required=True)
    args = command.parse_args()
    if args.rate not in SCOPES[args.scope]:
        command.error("The commission is outside the tested grid")
    run(args.package.resolve(), args.output.resolve(), args.scope, args.rate, args.regime)


if __name__ == "__main__":
    main()
