import unittest
from pathlib import Path

from claims import Ledger, apply_event, cash_snapshot
from example import event, example_events, teaching_examples
from exit_registry import InputError, build_registry, signal_pool, track_request
from run import calculate


S0 = '2020-11-30'
S1 = '2020-12-31'
S2 = '2021-01-29'


def series(signal, spell, history='253', conflict='0'):
    return {'signal': signal, 'series': 'TEST_LABEL', 'spell': spell, 'history_adj': history, 'conflict': conflict}


def after(**patch):
    return {'signal': S0, 'series': 'TEST_LABEL', 'next_session': '2020-12-01', 'month_end': S1,
            'close_next': '1', 'close_end': '0', 'member_end': '0', **patch}


def registry(observed=None, *, outcome=None, duplicate=False):
    last_series = [] if observed is None else [series(S2, observed)]
    calendar = [{'signal': S0, 'intervals': '1'}, {'signal': S1, 'intervals': '0'},
                {'signal': S2, 'intervals': str(len(last_series))}]
    rows = [series(S0, 'TEST_OLD'), *last_series]
    outcomes = [after(**outcome)] if outcome is not None else []
    if duplicate:
        outcomes += outcomes
    return build_registry([('2020-11', '2020-12')], calendar, rows, outcomes)


class RegistryTest(unittest.TestCase):
    def test_pool_uses_signal_only(self):
        _, prior, request, _, pools = registry(outcome={})
        _, changed, _, _, new_pools = registry('TEST_NEW', outcome={'close_end': '1'})
        self.assertEqual(pools[S0], new_pools[S0])
        self.assertEqual(pools[S0], registry()[4][S0])
        self.assertEqual(prior[0]['p'], 1)
        self.assertEqual(changed[0]['p'], 1)
        self.assertEqual(prior[0]['return_status'], 'UNKNOWN')
        self.assertEqual(changed[0]['return_status'], 'NEW_SPELL_SEEN')
        self.assertEqual(changed[0]['months_absent_before_return'], 1)
        self.assertEqual(request[0]['followup'], 'OLD_SPELL_ABSENT_NO_RETURN_SEEN')
        self.assertEqual(request[1]['followup'], 'RIGHT_CENSORED')
        self.assertEqual(request[1]['observed_followup_months'], 1)
        self.assertEqual(request[1]['through_month'], '2021-03')
        self.assertEqual(request[0]['cross_year_requested'], 1)
        self.assertEqual(request[0]['cross_year_observed'], 1)

    def test_distinct_spell_on_boundary_is_zero_observed_gap(self):
        _, exits, requests, _, _ = build_registry(
            [('2020-11', '2020-12')], [{'signal': S0, 'intervals': '1'}, {'signal': S1, 'intervals': '1'}],
            [series(S1, 'TEST_NEW'), series(S0, 'TEST_OLD')], [after()])
        observed = exits[0]
        self.assertEqual((observed['return_spell'], observed['months_absent_before_return']), ('TEST_NEW', 0))
        self.assertEqual(observed['position_status'], 'UNKNOWN')
        self.assertEqual(requests[0]['followup'], 'NEW_SPELL_SEEN')
        self.assertEqual(requests[0]['right_censored'], 1)
        self.assertEqual(requests[0]['cross_year_observed'], 0)
        self.assertEqual(track_request(observed, 3, S2)['observed_followup_months'], 1)

    def test_unknown_membership_and_unknown_marks_are_not_zero(self):
        months, exits, _, _, _ = registry(outcome=None)
        self.assertIsNone(months[0]['exits'])
        self.assertIsNone(months[0]['exit_p'])
        self.assertEqual(months[0]['member_unknown_rows'], 1)
        self.assertEqual(exits, [])
        months, exits, _, _, _ = registry(outcome={'close_next': '', 'close_end': '1'})
        self.assertEqual(months[0]['exits'], 1)
        self.assertIsNone(months[0]['exit_no_next'])
        self.assertEqual(months[0]['exit_no_end'], 0)
        self.assertEqual(months[0]['exit_no_both'], 0)
        self.assertEqual(exits[0]['mark_status'], 'UNKNOWN')
        self.assertEqual(months[0]['status'], 'UNKNOWN')
        self.assertEqual(signal_pool([series(S0, 'TEST_SPELL', history='')]), {'TEST_LABEL': None})
        self.assertEqual(signal_pool([series(S0, 'TEST_SPELL', conflict='1', history='')]), {'TEST_LABEL': 0})

    def test_duplicate_invalid_date_and_false_return_same_spell(self):
        with self.assertRaisesRegex(InputError, 'DUPLICATE_AFTER_KEY'):
            registry(outcome={}, duplicate=True)
        with self.assertRaisesRegex(InputError, 'DUPLICATE_SERIES'):
            signal_pool([series(S0, 'TEST_SPELL'), series(S0, 'TEST_OTHER_SPELL')])
        with self.assertRaisesRegex(InputError, 'INVALID_AFTER_DATES'):
            registry(outcome={'next_session': S0})
        with self.assertRaisesRegex(InputError, 'INCONSISTENT_MEMBERSHIP'):
            registry('TEST_OLD', outcome={})


class ClaimTest(unittest.TestCase):
    def test_prior_shares_and_repeat_accrual_after_alias_reuse(self):
        state = Ledger.opening({'TEST_A': 60, 'TEST_B': 80})
        actions = example_events('FULL')
        for action in actions:
            decision = apply_event(state, action)
            self.assertEqual(decision.status, 'OK')
            state = decision.state
        self.assertEqual({key: claim.amount_micro for key, claim in state.claims.items()},
                         {'div-a': 15_000_000, 'div-b': 8_000_000, 'sale-a': 199_940_000, 'sale-b': 199_940_000})
        self.assertEqual(state.claims['div-a'].issue, 'TEST_A')
        self.assertEqual(state.aliases['TEST_A'], 'TEST_OTHER')
        self.assertEqual(state.aliases['TEST_A_NEW'], 'TEST_A')
        self.assertEqual(state.positions, {'TEST_A': 60, 'TEST_B': 70, 'TEST_OTHER': 0})
        self.assertIn('TEST_A', state.out_of_index)
        self.assertEqual(apply_event(state, actions[0]).status, 'DUPLICATE')
        collision = apply_event(state, {**actions[0], 'rate_micro': 250_001})
        self.assertEqual(collision.status, 'STOP')
        self.assertIs(collision.state, state)
        early_event = {**actions[0], 'id': 'new-backdated-event'}
        self.assertEqual(apply_event(state, early_event).status, 'STOP')

    def test_payment_and_spendability_are_independent(self):
        state = Ledger.opening({'TEST_A': 2})
        dividend = event('div', 'DIVIDEND', '2020-12-31', issue='TEST_A', rate_micro=125_000, planned_on='2021-01-04')
        state = apply_event(state, dividend).state
        self.assertEqual(cash_snapshot(state, '2021-01-04')['available_micro'], 0)
        claim = event('release', 'RELEASE', '2021-01-04', claim_id='div')
        self.assertEqual(apply_event(state, claim).status, 'STOP')
        credit = event('credit', 'CREDIT', '2021-01-05', claim_id='div')
        credited = apply_event(state, credit).state
        marked = cash_snapshot(credited, '2021-01-05')
        self.assertEqual(marked['rights_open_micro'], 0)
        self.assertEqual(marked['credited_blocked_micro'], 250_000)
        self.assertEqual(marked['available_micro'], 0)
        released = apply_event(credited, {**claim, 'on': '2021-01-06'}).state
        self.assertEqual(cash_snapshot(released, '2021-01-06')['available_micro'], 250_000)
        self.assertEqual(apply_event(released, {**claim, 'id': 'second-release', 'on': '2021-01-06'}).status, 'STOP')
        with self.assertRaisesRegex(ValueError, 'SNAPSHOT_BEFORE_LEDGER_CUTOFF'):
            cash_snapshot(released, '2021-01-05')

    def test_delist_unknown_retains_independent_claim_and_blocks_sale(self):
        state = Ledger.opening({'TEST_A': 3})
        before = apply_event(state, event('div', 'DIVIDEND', '2020-12-29', issue='TEST_A',
                                          rate_micro=250_000, planned_on=None)).state
        result = apply_event(before, event('delist', 'DELIST_UNKNOWN', '2020-12-30', issue='TEST_A'))
        self.assertEqual(result.status, 'UNKNOWN')
        self.assertEqual(result.state.positions['TEST_A'], 3)
        self.assertEqual(cash_snapshot(result.state, '2020-12-31')['open_without_plan_micro'], 750_000)
        sale = event('sale', 'SALE', '2020-12-31', issue='TEST_A', shares=3, price_micro=2_000_000,
                     planned_on='2021-01-04', fee_bp=3)
        stopped = apply_event(result.state, sale)
        self.assertEqual(stopped.status, 'STOP')
        self.assertIs(stopped.state, result.state)
        credit = event('credit', 'CREDIT', '2021-01-04', claim_id='div')
        credited = apply_event(result.state, credit)
        self.assertEqual(credited.status, 'OK')
        self.assertEqual(apply_event(credited.state, credit).status, 'DUPLICATE')
        invalid = event('new', 'REUSE_ALIAS', '2021-01-04', issue='ARCHIVE_LABEL', alias='TEST_OTHER')
        self.assertEqual(apply_event(result.state, invalid).status, 'STOP')

    def test_synthetic_totals_and_late_credit(self):
        panel, _ = teaching_examples()
        rows = {(row['scenario'], row['as_of']): row for row in panel}
        self.assertEqual(rows['FULL', '2020-12-31']['sales_open_micro'], 399_880_000)
        self.assertEqual(rows['FULL', '2021-01-04']['credited_blocked_micro'], 422_880_000)
        self.assertEqual(rows['FULL', '2021-01-05']['available_micro'], 422_880_000)
        self.assertEqual(rows['DELAY_B', '2021-01-05']['available_micro'], 414_880_000)
        self.assertEqual(rows['DELAY_B', '2021-01-05']['open_past_plan_micro'], 8_000_000)
        self.assertEqual(rows['DELAY_B', '2021-01-08']['credited_blocked_micro'], 8_000_000)
        self.assertEqual(rows['DELAY_B', '2021-01-11']['available_micro'], 422_880_000)
        self.assertEqual(rows['NO_PLAN', '2021-01-11']['open_without_plan_micro'], 8_000_000)
        self.assertEqual(rows['NO_PLAN', '2021-01-11']['availability_status'], 'UNKNOWN')


class PublishedInputTest(unittest.TestCase):
    def test_pinned_coverage_and_terminal_dates(self):
        root = Path(__file__).resolve().parents[5]
        summary, tables, _ = calculate(root)
        months = tables['months']
        self.assertEqual(len(months), 300)
        self.assertEqual(list(months[0])[:8], ['month', 'return_month', 'rows', 'exits', 'exit_no_next',
                                             'exit_no_end', 'exit_no_both', 'exit_p'])
        self.assertEqual((months[0]['month'], months[-1]['return_month']), ('1996-12', '2021-12'))
        self.assertEqual([sum(row[key] for row in months) for key in ('rows', 'exits', 'exit_no_next',
                                                                     'exit_no_end', 'exit_no_both', 'exit_p')],
                         [149_328, 639, 464, 482, 464, 173])
        self.assertEqual(len(tables['document_queue']), 1278)
        self.assertEqual(summary['exits']['return_observed'], 41)
        all_rows = summary['coverage_all_y25']
        self.assertEqual((all_rows['h1_censored'], all_rows['h3_censored']), (4, 5))
        self.assertEqual(summary['coverage_p_y25']['exit_no_end'], 19)
        self.assertEqual([row['months_without_membership_slice'] for row in tables['horizons']], [0, 109, 169, 289])
        self.assertEqual(summary['exits']['market_path'], 'STOP')
