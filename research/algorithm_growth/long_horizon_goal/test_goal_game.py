"""Сверка на коротком дереве с точной арифметикой вероятностей."""

from collections import defaultdict
from fractions import Fraction
from functools import cache
import unittest

from goal_game import Game, Outcome, solve


MARKET = (
    (Outcome('down', -1, 0, 20), Outcome('down', 1, 1, 10), Outcome('up', 2, 0, 50), Outcome('up', -2, 1, 20)),
    (Outcome('down', -2, 1, 40), Outcome('down', 2, 0, 10), Outcome('up', 1, 0, 40), Outcome('up', -1, 1, 10)),
)


def exhaustive(game, months, goal, budget, information, fixed=None, first=None):
    @cache
    def step(t, wealth, held, regime, delays):
        if wealth < game.collateral * held:
            return Fraction(0)
        if t == months:
            return Fraction(wealth >= goal)
        after_deposit = wealth + game.deposit
        possible = [new for new in range(game.levels)
                    if after_deposit >= new * game.collateral + abs(held - new) * game.fee]
        if fixed is not None:
            possible = [max(new for new in possible if new <= fixed)]
        if t == 0 and first is not None:
            possible = [first]
        best = Fraction(0)
        for new in possible:
            cells = defaultdict(list)
            transition_cost = game.fee * abs(held - new)
            for j, event in enumerate(game.outcomes[regime]):
                if information == 'first_session':
                    label = event.view
                else:
                    label = j if information == 'full_month' else 'one'
                probability = Fraction(event.mass, 100)
                filled = step(t + 1, after_deposit - transition_cost + event.shift * new,
                              new, event.next_regime, delays)
                refused = (step(t + 1, after_deposit + event.shift * held, held, event.next_regime, delays - 1)
                           if new != held and delays else filled)
                cells[label].append((probability * filled, probability * refused))
            goal_chance = sum(min(sum(x[0] for x in group), sum(x[1] for x in group)) for group in cells.values())
            best = max(best, goal_chance)
        return best

    return step(0, game.initial, game.initial_exposure, game.initial_regime, budget)


class GameTests(unittest.TestCase):
    def test_end_of_month_deposit_cannot_fund_same_month_opening_order(self):
        market = ((Outcome('up', 2, 0, 100),),)
        game = Game(1, 1, 1, 2, 0, 2, 0, 0, market)
        at_open, _ = solve(game, 1, 3, 0, 'first_session')
        at_end, _ = solve(game, 1, 3, 0, 'first_session', deposit_at_end=True)
        self.assertEqual((at_open[0], at_end[0]), (1.0, 0.0))

    def test_policy_can_keep_an_action_for_every_remaining_budget(self):
        market = ((Outcome('down', -3, 0, 50), Outcome('down', -1, 0, 10), Outcome('up', 2, 0, 40)),)
        game = Game(1, 4, 0, 2, 0, 3, 0, 1, market)
        full, actions = solve(game, 3, 9, 2, 'first_session', save_policy=True, all_budget_actions=True)
        legacy, nominal = solve(game, 3, 9, 2, 'first_session', save_policy=True)
        self.assertEqual(full.tolist(), legacy.tolist())
        self.assertEqual(actions[0][0, :, 1, 4].tolist(), [2, 2, 1])
        for budget, action in enumerate(actions[0][0, :, 1, 4].tolist()):
            tree = [exhaustive(game, 3, 9, budget, 'first_session', first=candidate) for candidate in range(3)]
            self.assertEqual(tree[action], max(tree))
            self.assertAlmostEqual(full[budget], float(tree[action]), places=12)
        for stored, previous in zip(actions, nominal, strict=True):
            self.assertTrue((stored[:, 0] == previous).all())

    def test_exact_tree_matches_three_information_classes_and_fixed_policies(self):
        for deposit in (0, 1, 2):
            game = Game(1, 9, deposit, 2, 1, 3, 0, 0, MARKET)
            for goal in (8, 14, 18):
                for information in ('blind', 'first_session', 'full_month'):
                    for fixed in (None, 2):
                        result, _ = solve(game, 4, goal, 2, information, policy=fixed)
                        for budget, got in enumerate(result):
                            expected = exhaustive(game, 4, goal, budget, information, fixed)
                            self.assertAlmostEqual(float(expected), got, places=12)

    def test_full_budget_of_missed_trades_cannot_improve_on_cash_from_cash(self):
        game = Game(1, 9, 1, 2, 1, 3, 0, 0, MARKET)
        for information in ('blind', 'first_session', 'full_month'):
            short, _ = solve(game, 3, 13, 3, information)
            met, _ = solve(game, 3, 12, 3, information)
            self.assertEqual(short[-1], 0.)
            self.assertAlmostEqual(met[-1], 1.)

    def test_more_contributions_and_less_information_cannot_reduce_the_optimum(self):
        for goal in (11, 14, 17):
            values = []
            for deposit in (0, 1, 2):
                game = Game(1, 9, deposit, 2, 1, 3, 0, 0, MARKET)
                chances = [solve(game, 4, goal, 2, option)[0][-1]
                           for option in ('blind', 'first_session', 'full_month')]
                self.assertGreaterEqual(chances[0] + 1e-13, chances[1])
                self.assertGreaterEqual(chances[1] + 1e-13, chances[2])
                values.append(chances[-1])
            self.assertTrue(all(a <= b + 1e-13 for a, b in zip(values[:-1], values[1:], strict=True)))

    def test_all_negative_market_keeps_the_cash_state_reachable(self):
        market = ((Outcome('down', -1, 0, 100),),)
        game = Game(1, 9, 1, 2, 1, 3, 0, 0, market)
        met, _ = solve(game, 3, 12, 2, 'first_session')
        missed, _ = solve(game, 3, 13, 2, 'first_session')
        self.assertEqual(tuple(met), (1., 1., 1.))
        self.assertEqual(tuple(missed), (0., 0., 0.))

    def test_almost_sure_mode_preserves_a_small_failure_probability(self):
        market = ((Outcome('down', -1, 0, 1), Outcome('up', 1, 0, 99)),)
        game = Game(1, 9, 1, 2, 1, 3, 0, 0, market)
        for goal in (12, 13, 14):
            exact = exhaustive(game, 3, goal, 1, 'first_session')
            result, _ = solve(game, 3, goal, 1, 'first_session', certain=True)
            self.assertEqual(bool(result[-1]), exact == 1)


if __name__ == '__main__':
    unittest.main()
