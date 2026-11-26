from fractions import Fraction as Q
import json
import unittest

from run import HERE, analyze, bound, evaluation, excess_groups, first_session, scenario


class DependenceTests(unittest.TestCase):
    def test_opposing_effects_share_one_fixed_marginal(self):
        atoms = [
            {'origin': 'a', 'regime': 0, 'mass': '1/2', 'terminal_losses_usd': {'p': ['0', '100']}},
            {'origin': 'b', 'regime': 0, 'mass': '1/2', 'terminal_losses_usd': {'p': ['100', '0']}},
        ]
        row = evaluation(atoms, 'p', Q(50), Q('0.95'), Q('1/2'), scenario)
        self.assertEqual(row['strict_exceedance_bounds'], ['0', '1'])
        self.assertEqual(row['var_usd_bounds'], ['0', '100'])
        self.assertIsNone(row['safe_adverse_mass_through'])
        for witness in row['conditional_adverse_probability_witnesses']:
            self.assertEqual(sum(Q(value) / 2 for value in witness.values()), Q('1/2'))

    def test_exact_boundary_uses_strict_loss_exceedance(self):
        inputs = json.loads((HERE / 'inputs.json').read_text())
        atoms = inputs['joint']['calendar_2021']
        groups = excess_groups(atoms, 'moderate/markowitz', Q(25000), first_session, None)
        self.assertEqual(bound(groups, Q('1/4'), maximize=True)[0], Q('1/20'))
        self.assertGreater(bound(groups, Q('1/4') + Q('1/1000000'), maximize=True)[0], Q('1/20'))

        atom = {'origin': 'a', 'regime': 0, 'mass': '1', 'terminal_losses_usd': {'p': ['50', '50']}}
        row = evaluation([atom], 'p', Q(50), Q('0.95'), Q('1/2'), scenario)
        self.assertEqual(row['strict_exceedance_bounds'], ['0', '0'])
        self.assertEqual(row['var_usd_bounds'], ['50', '50'])

    def test_frozen_archives_cover_three_information_classes_and_stress(self):
        inputs = json.loads((HERE / 'inputs.json').read_text())
        answers = analyze(inputs)
        observed = answers['calendar_2021']['moderate/markowitz']
        self.assertEqual(
            [row['strict_exceedance_bounds'] for row in observed.values()],
            [['1/18', '1/18'], ['1/90', '1/10'], ['0', '1/9']],
        )
        self.assertEqual(
            [row['safe_adverse_mass_through'] for row in observed.values()], ['9/20', '1/4', '1/20'],
        )
        stress = answers['persistent_stress']['conservative/kelly']
        self.assertEqual(stress['independent']['safe_adverse_mass_through'], '1/25')
        self.assertEqual(stress['donor_dependence']['safe_adverse_mass_through'], '1/100')

    def test_empty_population_has_no_risk_estimate(self):
        with self.assertRaises(AssertionError):
            excess_groups([], 'p', Q(100), scenario, None)


if __name__ == '__main__':
    unittest.main()
