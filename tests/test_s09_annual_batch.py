"""Regression comparison of batch and scalar S09 executions."""

from datetime import date, timedelta
from unittest import TestCase
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from tools.s09 import s09_annual_batch as batch
from tools.s09 import dynamic_cushion_stocks as scalar

RULE = {
    "sessions": 252, "initial_usd": 100000., "monthly_payment_usd": 800.,
    "trade_spacing": 21, "fee": 0.0003, "price_limit": 0.05, "defense_weight": 0.1,
    "terminal_goal_usd": 100000., "annual_loss_limit_usd": 10000., "equity_reference_weight": 0.19794,
    "equity_max_multiplier": 1.5,
}
ORIGINAL_EXEC = scalar.execute


def nominal_paths(draws, marks, assets, seed):
    rng = np.random.default_rng(seed)
    common = rng.normal(0.0001, 0.014, size=(draws, marks, 1))
    moves = rng.normal(0, .01, size=(draws, marks, assets)) + common
    moves[:, :, -1] *= .12
    moves[:, 0] = 0.
    prices = np.exp(np.cumsum(moves, axis=1)) * np.linspace(29., 79., assets)
    vol = np.broadcast_to(np.linspace(0.009, 0.034, marks), (draws, marks)).copy()
    lags = np.ones(marks, dtype=np.int64) * 3
    lags[8::11] = 4
    return prices, vol, lags


def make_market(close, vols, lag, *, dates, assets, volume, halted, unresolved, split, dividend, payable, spacing):
    held_marks = {
        day: {key: float(px) for key, px in zip(assets, close[ix], strict=True) if np.isfinite(px) and px > 0}
        for ix, day in enumerate(dates)
    }
    actions = {day: {
        key: SimpleNamespace(cash_failure=bool(unresolved[ix, j]), basis_failure=False,
                             split_ratio=float(split[ix, j]), cash_usd=float(dividend[ix, j]),
                             event_status="unknown")
        for j, key in enumerate(assets) if unresolved[ix, j] or split[ix, j] != 1 or dividend[ix, j] != 0
    } for ix, day in enumerate(dates)}
    regular_volume = {(day, key) for ix, day in enumerate(dates) for j, key in enumerate(assets) if volume[ix, j]}
    halts = {(day, key) for ix, day in enumerate(dates) for j, key in enumerate(assets) if halted[ix, j]}
    sale_release = {day: day + timedelta(days=int(lag[ix])) for ix, day in enumerate(dates)}
    sale_lag = {day: int(lag[ix]) for ix, day in enumerate(dates)}
    distribution_release = {
        (day, key): dates[0] + timedelta(days=int(payable[ix, j]))
        for ix, day in enumerate(dates) for j, key in enumerate(assets) if dividend[ix, j] > 0
    }
    roster = {day: (day, len(assets) - 1, {"test": tuple(assets[:-1])}) for day in dates[::spacing]}
    return scalar.Market(dates, held_marks, actions, regular_volume, halts, sale_release, sale_lag,
                         distribution_release, vols, 0.012, roster)


def parity():
    draws, marks, assets = 5, 64, 10
    prices, vol, lags = nominal_paths(draws, marks, assets, seed=4021)
    prices[0, 19:23, 0] *= .48
    prices[1, 22:25, assets - 1] *= .87
    resolved = np.zeros_like(prices, dtype=bool)
    resolved[2, 38, 0] = True
    prices[3, 38, 1] = np.nan
    split = np.ones_like(prices)
    split[:, 13, 0] = 2.
    prices[:, 13:, 0] *= .5
    dividends = np.zeros_like(prices)
    dividends[:, 16, 0] = 2.5
    dividends[:, 31, 2] = 1.25
    dividends[:, 45, -1] = .25
    dividends[:, 59, 4] = 2.25
    dividends[:, 61, 7] = 1.2
    payable = np.zeros_like(prices, dtype=np.int64)
    payable[:, 16, 0] = 27
    payable[:, 31, 2] = 31
    payable[:, 45, -1] = 49
    payable[:, 59, 4] = 81
    payable[:, 61, 7] = 91
    volume = np.ones_like(prices, dtype=bool)
    volume[:, 3::7, 2::3] = False
    halted = np.zeros_like(prices, dtype=bool)
    halted[:, 24:29, :2] = True
    valuation_only = np.zeros_like(prices, dtype=bool)
    valuation_only[:, 31:35, 2] = True
    dates = tuple(date(2020, 1, 1) + timedelta(days=i) for i in range(marks))
    keys = [f"T{i:02d}" for i in range(assets - 1)] + [scalar.FUND]
    key_index = {key: idx for idx, key in enumerate(keys)}

    def valuation_gate(day, order, amounts, cash, quotes, market, mode, whole, fees):
        available = {key: value for key, value in quotes.items()
                     if not valuation_only[draw, (day - dates[0]).days, key_index[key]]}
        return ORIGINAL_EXEC(day, order, amounts, cash, available, market, mode, whole, fees)

    options = dict(volume=volume, halted=halted, valuation_only=valuation_only, unresolved=resolved,
                   split_ratio=split, dividend=dividends, dividend_pay_day=payable, trace=True)
    comparisons = 0
    for delay in (1, 3):
        for mode in ("confirmed_volume", "archive_close"):
            for whole in (False, True):
                rule = dict(RULE, sessions=marks - 1, baskets={"test": {"whole_shares": whole}})
                for dynamic in (False, True):
                    actual = batch.replay(prices, vol, .012, lags, rule, delay=delay, dynamic=dynamic, whole=whole,
                                          mode=mode, **options)
                    for draw in range(draws):
                        market = make_market(
                            prices[draw], vol[draw], lags, dates=dates, assets=keys, volume=volume[draw],
                            halted=halted[draw], unresolved=resolved[draw], split=split[draw],
                            dividend=dividends[draw], payable=payable[draw], spacing=rule["trade_spacing"],
                        )
                        with patch.object(scalar, "execute", valuation_gate):
                            rows, orders, fills, rejects, blocked = scalar.replay(
                                market, rule, "test", delay, mode, dynamic
                            )
                        count = len(rows)
                        assert bool(actual["completed"][draw]) == (blocked is None)
                        assert actual["stop_day"][draw] == (-1 if blocked is None else count)
                        npt = np.testing
                        for name in actual["daily"]:
                            if name in ("fills", "submitted", "submitted_limit"):
                                continue
                            scalar_name = "equity_fraction" if name == "allocation" else name
                            npt.assert_allclose(
                                actual["daily"][name][draw, :count], rows[scalar_name].to_numpy(),
                                rtol=1e-10, atol=3e-8, err_msg=f"{delay} {mode} {whole} {dynamic} {draw} {name}",
                            )
                        submitted = np.zeros((marks, assets))
                        limit = np.zeros_like(submitted)
                        filled = np.zeros_like(submitted)
                        for signal, day, key, quantity, px in orders:
                            submitted[(signal - dates[0]).days, key_index[key]] = quantity
                            limit[(signal - dates[0]).days, key_index[key]] = px
                        for signal, day, key, quantity, px, fee in fills:
                            filled[(day - dates[0]).days, key_index[key]] = quantity
                        npt.assert_allclose(actual["daily"]["submitted"][draw], submitted, rtol=1e-10, atol=3e-8)
                        npt.assert_allclose(actual["daily"]["submitted_limit"][draw], limit, rtol=1e-10, atol=3e-8)
                        npt.assert_allclose(actual["daily"]["fills"][draw], filled, rtol=1e-10, atol=3e-8)
                        if blocked is None:
                            npt.assert_allclose(actual["terminal_loss"][draw],
                                                rule["initial_usd"] - rows.nav.iloc[-1] - rows.paid.iloc[-1], atol=3e-8)
                        comparisons += 1
    print(f"PASS {comparisons} scenario-policy comparisons: NAV, payments, settlement, orders, limits, fills and stops")


def no_future_repricing():
    prices, vol, lag = nominal_paths(2, 43, 8, seed=193)
    rule = dict(RULE, sessions=prices.shape[1] - 1)
    original = batch.replay(prices, vol, .012, lag, rule, delay=3, dynamic=True, trace=True)["daily"]
    changed = prices.copy()
    changed[:, 3, :] *= 1.7
    mutated = batch.replay(changed, vol, .012, lag, rule, delay=3, dynamic=True, trace=True)["daily"]
    np.testing.assert_array_equal(original["submitted"][:, :3], mutated["submitted"][:, :3])
    np.testing.assert_array_equal(original["submitted_limit"][:, :3], mutated["submitted_limit"][:, :3])
    assert np.count_nonzero(original["fills"][:, 3]) > 0
    assert not np.count_nonzero(mutated["fills"][:, 3])
    print("PASS order chronology: later price invalidates fills, leaves preceding quantities and limits fixed")


class AnnualBatchTest(TestCase):
    def test_replay_matches_scalar(self):
        parity()

    def test_later_price_does_not_update_submitted_orders(self):
        no_future_repricing()

    def test_full_cash_withdrawal_has_no_drawdown(self):
        rule = dict(RULE, sessions=6, initial_usd=10., monthly_payment_usd=10., trade_spacing=3)
        result = batch.replay(np.ones((1, 7, 2)), np.full((1, 7), .01), .01,
                              np.full(7, 3), rule, delay=1, dynamic=True)
        self.assertTrue(result["completed"].item())
        self.assertEqual(result["max_flow_adjusted_drawdown"].item(), 0.)
        self.assertEqual(result["terminal_nav"].item(), 0.)
        self.assertEqual(result["paid_on_time"].item(), 10.)
        self.assertTrue(result["ever_late"].item())
