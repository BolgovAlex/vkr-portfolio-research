"""Extend the published common account through the held MetLife price gap."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal
import gzip
import json
from pathlib import Path
from unittest.mock import patch

from tools.s09 import m03_avgo_identity as avgo
from tools.s09 import m03_long_all_events as prior
from tools.s09 import m03_long_common as common
from tools.s09 import m03_retained_met as met
from tools.stage_close.s03 import file_info, load_json


def stable_avgo(tape):
    """Use a continuous internal instrument after the documented 1:1 change."""
    proof = load_json(avgo.OUT)
    assert proof['one_for_one_without_cash'] and proof['net_new_volume_observations'] == 0
    assert (proof['old_cusip'], proof['new_cusip']) == (avgo.OLD, avgo.NEW)
    marks, events, signals, clocks, *rest = tape
    day = avgo.DIVIDEND_EX
    old = events[day][avgo.OLD]
    assert avgo.NEW not in events[day]
    new = avgo.cash_release(old._replace(security_id=avgo.NEW))
    mapped = new._replace(security_id=avgo.OLD, event_status='verified_successor_cash_internal_alias')
    actions = {**events, day: {**events[day], avgo.OLD: mapped}}
    return (marks, actions, signals, clocks, *rest), {
        'internal_continuity_key': avgo.OLD,
        'legal_key_before': avgo.OLD, 'legal_key_after': avgo.NEW, 'legal_first_session': str(avgo.FIRST_NEW),
        'settled_cash_from_identity_change_usd': 0,
        'june_cash_ex_date': str(day), 'june_cash_per_share_usd': str(mapped.cash_usd),
        'evidence': [file_info(avgo.OUT), file_info(Path(avgo.__file__)), file_info(Path(__file__))],
    }


def avgo_legal_trace(output):
    by_method = {}
    for method, report in output['methods'].items():
        quantity_before = Decimal(0)
        legal_orders, legal_fills = [], []
        for stamp, batch in report['orders_common']:
            for key, amount, limit in batch:
                if key == avgo.OLD:
                    legal_orders.append([stamp, avgo.legal_sid(date.fromisoformat(stamp), key), amount, limit])
        for stamp, key, amount, price, fee in report['fills_common']:
            if key != avgo.OLD:
                continue
            session = date.fromisoformat(stamp)
            if session < avgo.FIRST_NEW:
                quantity_before += Decimal(amount)
            legal_fills.append([stamp, avgo.legal_sid(session, key), amount, price, fee])
        by_method[method] = {'held_shares_at_1_for_1_legal_change': str(quantity_before),
                             'orders_by_dated_legal_cusip': legal_orders, 'fills_by_dated_legal_cusip': legal_fills}
    return by_method


def run():
    archive = common.OUT / 'all_events.json.gz'
    original = prior.prepare
    before = json.loads(gzip.decompress(archive.read_bytes()))

    def prepare(tape):
        corrected, model, evidence = original(tape)
        corrected, retained = met.apply(corrected, prior.add_marks)
        corrected, alias = stable_avgo(corrected)
        return corrected, model, {**evidence, 'retained_metlife_after_roster_exit': retained, 'avgo_identity': alias}

    with patch.object(prior, 'prepare', prepare):
        result = prior.run()
    result['previous_holding_edition_common_prefix_verified'] = prior.check_prefix(before, result)
    result['previous_holding_edition'] = file_info(archive)
    result['avgo_dated_legal_trace'] = avgo_legal_trace(result)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    common.save(run(), 'holding_edition', args.check)


if __name__ == '__main__':
    main()
