"""Rebuild M05 evidence for off-roster sale references and the AON legal exchange."""

from argparse import ArgumentParser
import csv
from datetime import date, datetime
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys

import pandas as pd


ROUND7 = 'research/algorithm_growth/round7/m05/result.json'
CTA = Path('research/data_foundation/sources/cta_snapshots')
STATUS = Path('research/s04_close_acceptance/status')
EXIT = Path('research/s04_cash_continuity/exits')
NYSE_HALT = 'research/s04_followup/nyse_halts_development.csv'
ANCHORS = 'research/stage_close/s04_causal/nominal_signal_marks.parquet'
BARS = 'data/release_v1/prices/daily_panel.parquet'
EVENTS = 'data/release_v1/prices/events.csv.gz'
VONTIER = 'research/goal_based_portfolio/dynamic_cushion_stocks/vontier/replay.json'
AON_OLD = 'CUSIP.G0408V102'
AON_NEW = 'CUSIP.G0403H108'
AON_CHANGE = '2020-04-01'
AON_SEC = 'https://www.sec.gov/Archives/edgar/data/315293/000119312520093512/d867242dex991.htm'
AON_DTC = 'https://www.dtcc.com/globals/pdfs/2020/april/27/13323-20'
AON_DIVIDEND = 'https://aon.mediaroom.com/2020-04-15-Aon-Declares-Quarterly-Dividend'
AON_V1 = 'US.CIK0000315293.COMMON'
NEE_SEC = 'https://www.sec.gov/Archives/edgar/data/753308/000075330820000165/nee8-kdated09x14x2020.htm'
NOV = '2020-11-02'


def read(path):
    return json.loads(path.read_text())


def fingerprint(path):
    result = sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(2 ** 20), b''):
            result.update(block)
    return result.hexdigest()


def prior_keys(repo, prior):
    anchors = pd.read_parquet(repo / ANCHORS, columns=[
        'signal_date', 'signal_at_utc', 'security_id', 'source_symbol', 'v1_security_id',
        'nominal_mark_admitted', 'latest_anchor_published_at_utc',
    ])
    anchors = anchors.loc[anchors.nominal_mark_admitted].sort_values('signal_date')
    assert not anchors.duplicated(['signal_date', 'security_id']).any()
    assert anchors.latest_anchor_published_at_utc.le(anchors.signal_at_utc).all()
    for end, previous in prior['windows'].items():
        keys = pd.DataFrame(previous['unknown_off_roster_trade_keys'], columns=['date', 'security_id'])
        keys.date = pd.to_datetime(keys.date)
        result = pd.merge_asof(keys, anchors, by='security_id', left_on='date', right_on='signal_date',
                               direction='backward', allow_exact_matches=False)
        assert not result[['source_symbol', 'v1_security_id']].isna().any().any()
        result['date'] = result.date.dt.strftime('%Y-%m-%d')
        yield end, previous, result


def cta_snapshot_check(repo, keys):
    from tools.data_foundation import sources_cta_summary

    summary = {}
    for day, group in keys.groupby('date'):
        source = repo / CTA / f'{day}.csv.gz'
        receipt_path = repo / CTA / f'{day}.json'
        receipt = read(receipt_path)
        assert receipt['date'] == day and receipt['http_status'] == 200
        assert fingerprint(source) == receipt['subset_gzip_sha256']
        with gzip.open(source, 'rb') as archive:
            subset = archive.read()
        assert sha256(subset).hexdigest() == receipt['subset_sha256']
        expected_symbols = set(group.source_symbol)
        observations, _, _, _ = sources_cta_summary.parse_summary(subset, expected_symbols, date.fromisoformat(day))
        retained = expected_symbols.intersection(receipt['symbols'])
        priced = sorted(row['source_symbol'] for row in observations if row['cta_consolidated_close_usd'] is not None)
        assert set(priced) <= retained
        summary[day] = {'requested': len(expected_symbols), 'retained_symbols': sorted(retained),
                        'fresh_closes': priced, 'subset_sha256': receipt['subset_sha256'],
                        'source_sha256': receipt['sha256'], 'source': receipt['url']}
    return summary


def verified_round7_volume(repo, previous, keys):
    lookup = keys.set_index(['date', 'security_id'], verify_integrity=True).source_symbol.to_dict()
    results = []
    for row in previous['missing_trade_keys_with_positive_frozen_finra_volume']:
        key = row['date'], row['security_id']
        assert lookup[key] == row['source_symbol']
        body = repo / row['source_path']
        receipt = read(body.with_suffix('.json'))
        assert fingerprint(body) == row['sha256'] == receipt['sha256']
        with body.open(newline='') as src:
            match, = [line for line in csv.DictReader(src, delimiter='|')
                      if line['Symbol'] == row['source_symbol'] and line['Date'] == row['date'].replace('-', '')]
        assert int(match['TotalVolume']) == row['total_volume'] > 0
        legal = AON_NEW if row['security_id'] == AON_OLD and row['date'] >= AON_CHANGE else row['security_id']
        results.append({**row, 'legal_issue_on_session': legal,
                        'supports_requested_id': row['security_id'] == legal})
    return results


def halted_intervals(repo, keys):
    calendar = pd.read_csv(repo / 'data/long_history/market/sessions.csv',
                           usecols=['date', 'open_at_utc', 'close_at_utc']).set_index('date')
    for field in ('open_at_utc', 'close_at_utc'):
        calendar[field] = pd.to_datetime(calendar[field], utc=True).dt.tz_convert('America/New_York').dt.tz_localize(None)
    intervals = []
    nyse = pd.read_csv(repo / NYSE_HALT, keep_default_na=False)
    intervals.extend(('nyse_historical', row['Symbol'], row['Halt Date'], row['Halt Time'], row['Resume Date'],
                      row['NYSE Resume Time'], row['Reason']) for row in nyse.to_dict('records'))
    luld = pd.read_csv(repo / STATUS / 'nyse_luld_matches.csv', keep_default_na=False)
    intervals.extend(('nyse_luld', row.source_symbol, row.trigger_date, row.halt_time_et, row.trigger_date,
                      row.resume_time_et, 'LULD pause') for row in luld.itertuples(index=False))
    nasdaq = pd.read_csv(repo / STATUS / 'nasdaq_rss_observations.csv.gz', keep_default_na=False)
    intervals.extend(('nasdaq_rss', row.IssueSymbol,
                      datetime.strptime(row.HaltDate, '%m/%d/%Y').date().isoformat() if row.HaltDate else '', row.HaltTime,
                      datetime.strptime(row.ResumptionDate, '%m/%d/%Y').date().isoformat() if row.ResumptionDate else '',
                      row.ResumptionTradeTime, row.ReasonCode) for row in nasdaq.itertuples(index=False))
    by_symbol = keys.groupby('source_symbol').date.apply(list).to_dict()
    rows = []
    for source, symbol, halted, clock, resumed, resume_clock, reason in set(intervals):
        if not (halted and clock and symbol in by_symbol):
            continue
        start = datetime.fromisoformat(f'{halted}T{clock}')
        end = datetime.fromisoformat(f'{resumed}T{resume_clock}') if resumed and resume_clock else None
        for day in by_symbol[symbol]:
            open_at, close_at = calendar.loc[day]
            day_in_scope = halted == day or (end is not None and start <= close_at < end)
            if day_in_scope:
                rows.append({'day': day, 'source': source, 'symbol': symbol, 'reason': reason,
                             'start_et': start.isoformat(), 'end_et': end.isoformat() if end else None,
                             'blocks_open': bool(start <= open_at < end) if end else None,
                             'blocks_close': bool(start <= close_at < end) if end else None})
    return sorted(rows, key=lambda row: (row['day'], row['symbol'], row['source'], row['start_et']))


def provider_bars(repo, symbol, v1, start, end):
    columns = ['date', 'close_provider', 'close_nominal', 'high_provider', 'low_provider', 'volume',
               'source_split_normalization_factor', 'ohlc_quality_valid', 'source_kind']
    frame = pd.read_parquet(repo / BARS, columns=columns, filters=[('source_symbol', '=', symbol),
                            ('security_id', '=', v1), ('date', '>=', start), ('date', '<=', end)])
    assert frame.source_kind.eq('yahoo_1d').all() and frame.ohlc_quality_valid.all()
    assert frame.volume.gt(0).all() and frame.close_provider.between(frame.low_provider, frame.high_provider).all()
    return frame.set_index('date', verify_integrity=True)


def prior_exit_evidence(repo, keys):
    from tools.s09 import fortive_vontier_replay as events

    source = repo / EXIT / 'exit_finra_evidence.csv'
    observed = keys.merge(pd.read_csv(source), on=['date', 'security_id', 'source_symbol'], validate='one_to_many')
    if observed.empty:
        return []
    assert set(zip(observed.date, observed.source_symbol)) == {(NOV, 'FTV'), (NOV, 'NEE')}
    detail = pd.read_csv(repo / EXIT / 'exit_execution.csv')
    detail = observed.merge(detail, on=['date', 'security_id', 'source_symbol', 'v1_security_id'],
                            validate='one_to_one')
    assert detail.identity_for_exit.all() and detail.positive_regular_session_volume.all()
    assert not detail[['blocks_close', 'sell_reference_supported', 'basis_failure', 'cash_failure']].any().any()
    assert detail.nominal_close_candidate_usd.isna().all() and detail.cta_consolidated_close_usd.isna().all()
    receipts = {r['url']: r for r in read(repo / STATUS / 'volume_luld_run.json')['source_receipts']}
    replay = read(repo / VONTIER)
    assert replay['valuation']['execution_allowed_from_supplemental_marks'] is False
    assert replay['event']['units'] == [2, 5] and replay['event']['effective'] == '2020-10-09'
    assert replay['supplemental_events']['nee_split_source'] == events.NEE_NOTICE == NEE_SEC
    assert {r['path']: r['sha256'] for r in replay['inputs']}[BARS] == fingerprint(repo / BARS)
    calendar = pd.read_csv(repo / 'data/long_history/market/sessions.csv', usecols=['date']).date
    days = [date.fromisoformat(day) for day in calendar if '2020-10-09' <= day <= NOV]
    fortive = events.fortive_nominal_marks(days)
    nee = provider_bars(repo, 'NEE', 'US.CIK0000753308.COMMON', '2020-10-26', NOV)
    assert D(str(nee.at['2020-10-26', 'source_split_normalization_factor'])) == 4
    assert nee.loc['2020-10-27':].source_split_normalization_factor.eq(1).all()
    assert round(float(nee.at['2020-10-27', 'close_provider']), 2) == 75.78
    assert abs(nee.at[NOV, 'close_provider'] - nee.at[NOV, 'close_nominal']) < .005
    result = []
    for row in detail.itertuples(index=False):
        receipt = receipts[row.url]
        assert receipt['http_status'] == 200 and receipt['sha256'] == row.source_sha256
        if row.source_symbol == 'FTV':
            mark, legal = fortive[date.fromisoformat(NOV)], replay['event']['sources'][0]
            assert mark == 63.32 and row.total_volume == 1062395
        else:
            mark, legal = round(float(nee.at[NOV, 'close_provider']), 2), NEE_SEC
            assert mark == 75.13 and row.total_volume == 3401895
        result.append({'date': NOV, 'security_id': row.security_id, 'symbol': row.source_symbol,
                       'candidate_nominal_close_usd': mark, 'close_scope': 'valuation_only',
                       'reported_regular_volume': int(row.total_volume), 'volume_url': row.url,
                       'volume_sha256': row.source_sha256, 'corporate_action_source': legal,
                       'old_s04_reference_available': False, 'validated_close_execution': False})
    return sorted(result, key=lambda row: row['symbol'])


def aon_control(repo):
    from integration import corporate_events_i1 as book
    from tools.data_foundation import s04_close_replay, s04_replay_continuity
    from tools.s04_final.terminal import TerminalConversion, TerminalLedger

    ex = date(2020, 4, 30)
    pay = date(2020, 5, 15)
    before = date(2020, 3, 31)
    effective = date.fromisoformat(AON_CHANGE)
    base = pd.read_csv(repo / EVENTS, dtype=str, keep_default_na=False)
    row, = base.loc[base.security_id.eq(AON_V1) & base.event_date.eq(str(ex))].itertuples(index=False)
    assert (row.source_symbol, row.cash_match, row.nominal_amount, row.payment_date) == ('AON', 'True', '0.44', str(pay))
    assert fingerprint(repo / row.cash_source_file) == row.cash_source_sha256
    assert fingerprint(repo / row.cash_second_source_file) == row.cash_second_source_sha256
    frame = provider_bars(repo, 'AON', AON_V1, str(before), str(ex))
    assert frame.source_split_normalization_factor.eq(1).all()
    marks = {str(day): D(str(frame.at[str(day), 'close_provider'])).quantize(D('.01'))
             for day in (before, effective, ex)}
    quantity = D(7)
    cash = D(100)
    ledger = TerminalLedger([book.Instrument(key, key) for key in (AON_OLD, AON_NEW)], cash=cash,
                            positions={AON_OLD: quantity}, data_mode=book.DataMode.SYNTHETIC)
    witness = book.Evidence(book.EvidenceStatus.SYNTHETIC, 'Archived V1 price control, valuation only')

    def record_mark(day, issue):
        time = book.Moment(day, book.Phase.CLOSE)
        price = book.Price(marks[str(day)], book.PriceBasis.NOMINAL, witness, observed_at=time)
        ledger.apply(book.SetMark(event_id=f'close-{day}', when=time, evidence=witness,
                                 instrument_id=issue, price=price))
        return ledger.valuation().total

    calendar = pd.read_csv(repo / 'data/long_history/market/sessions.csv', usecols=['date']).date
    scheduled = calendar.loc[calendar.between(AON_CHANGE, '2020-09-29')].tolist()
    original, actions, _, _, _, prices, halts, trade, _, _ = s04_close_replay.load_inputs(False)
    expanded, _ = s04_replay_continuity.extend_positions(original, actions, prices, halts, trade)
    candidate_keys = pd.MultiIndex.from_tuples([(pd.Timestamp(day), AON_OLD) for day in scheduled], names=expanded.index.names)
    assert len(scheduled) == 126 and expanded.reindex(candidate_keys).nominal_close_candidate_usd.isna().all()

    prior = record_mark(before, AON_OLD)
    legal = book.Evidence(book.EvidenceStatus.SYNTHETIC, AON_SEC)
    receipt = ledger.apply(TerminalConversion(event_id='aon-2020-04-01', when=book.Moment(effective, book.Phase.BEFORE_OPEN),
                           evidence=legal, old_id=AON_OLD, effective_date=effective,
                           successor_id=AON_NEW, successor_ratio=D(1)))
    assert ledger.canceled(AON_OLD) and ledger.state.positions == {AON_NEW: quantity}
    assert not ledger.state.sellable.get(AON_NEW) and not ledger.state.receivables
    assert receipt.cash_delta == 0 and ledger.state.cash == cash
    assert receipt.stage == 'terminal_conversion'
    next_nav = record_mark(effective, AON_NEW)
    trade_time = book.Moment(date(2020, 4, 2), book.Phase.TRADE)
    executable_test_price = book.Price(marks[AON_CHANGE], book.PriceBasis.NOMINAL, witness,
                                       executable=True, observed_at=trade_time)
    after_conversion = ledger.state
    for issue in (AON_OLD, AON_NEW):
        try:
            ledger.apply(book.Trade(event_id=f'illegal-sale-{issue}', when=trade_time, evidence=witness,
                                   instrument_id=issue, quantity=D(-1), price=executable_test_price))
        except book.UnavailableSale:
            assert ledger.state == after_conversion
        else:
            raise AssertionError(f'Unexpected sale of {issue}')
    assert prior == cash + quantity * marks[str(before)] and next_nav == cash + quantity * marks[str(effective)]
    assert next_nav - prior == quantity * (marks[str(effective)] - marks[str(before)])
    dividend = book.Evidence(book.EvidenceStatus.SYNTHETIC, AON_DIVIDEND)
    ledger.apply(book.DividendEntitlement(event_id='aon-2020-04-30', when=book.Moment(ex, book.Phase.BEFORE_OPEN),
                 evidence=dividend, instrument_id=AON_NEW, amount_per_nominal_share=D('.44'),
                 pay_date=pay, claim_id='aon-dividend', ex_date=ex))
    ex_nav = record_mark(ex, AON_NEW)
    gross_claim = quantity * D('.44')
    assert ledger.state.receivables['aon-dividend'].amount == gross_claim
    assert ex_nav == cash + quantity * marks[str(ex)] + gross_claim and ledger.state.cash == cash
    return {'effective_session': AON_CHANGE, 'old_id': AON_OLD, 'successor_id': AON_NEW,
            'ratio': '1:1', 'shares_transferred': str(quantity), 'cash_at_conversion': str(cash),
            'successor_sellable_units_without_broker_delivery': '0', 'conversion_created_fill': False, 'sales_refused_in_control': [AON_OLD, AON_NEW],
            'missing_old_id_marks_from_cancellation_through_2020_09_29': len(scheduled),
            'old_close_usd': str(marks[str(before)]), 'successor_first_close_usd': str(marks[AON_CHANGE]),
            'pre_conversion_close_nav_usd': str(prior), 'successor_first_close_nav_usd': str(next_nav),
            'gross_dividend_ex_date': str(ex), 'gross_dividend_payable': str(pay),
            'gross_dividend_per_share_usd': '0.44', 'gross_dividend_receivable_usd': str(gross_claim),
            'dividend_ex_date_close_nav_usd': str(ex_nav), 'broker_release': None,
            'effective_source': AON_SEC, 'successor_cusip_source': AON_DTC, 'dividend_source': AON_DIVIDEND}


def run(repo, round7):
    sys.path.insert(0, str(repo))
    prior = read(round7)
    outcomes = {}
    for end, old, keys in prior_keys(repo, prior):
        volume = verified_round7_volume(repo, old, keys)
        exits = prior_exit_evidence(repo, keys)
        superseded = keys.loc[keys.security_id.eq(AON_OLD) & keys.date.ge(AON_CHANGE), 'date'].tolist()
        cta = cta_snapshot_check(repo, keys)
        observed_halts = halted_intervals(repo, keys)
        assert not any(row['blocks_close'] for row in observed_halts)
        outcomes[end] = {'requested_off_roster_statuses': len(keys), 'cta_snapshots': cta,
                         'published_direct_finra_rows': volume,
                         'retained_finra_positive_on_requested_legal_id': sum(r['supports_requested_id'] for r in volume),
                         'new_exit_receipt_matches': exits, 'known_canceled_aon_requested_dates': superseded,
                         'published_halt_matches': observed_halts, 'new_proven_close_executions': 0}
    assert len(outcomes['2020-09-29']['known_canceled_aon_requested_dates']) == 6
    assert not outcomes['2020-11-30']['known_canceled_aon_requested_dates']
    expected_files = [ANCHORS, BARS, EVENTS, VONTIER, NYSE_HALT, 'data/long_history/market/sessions.csv',
                      EXIT / 'continuation_marks.csv', EXIT / 'exit_execution.csv',
                      EXIT / 'exit_finra_evidence.csv', STATUS / 'volume_luld_run.json',
                      STATUS / 'nasdaq_rss_observations.csv.gz', STATUS / 'nyse_luld_matches.csv']
    return {'windows': outcomes, 'aon_legal_ledger_control': aon_control(repo),
            'round7_sha256': fingerprint(round7),
            'input_sha256': {str(path): fingerprint(repo / path) for path in expected_files}}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True, type=Path)
    parser.add_argument('--round7', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    repo = args.repo.resolve()
    result = run(repo, (args.round7 or repo / ROUND7).resolve())
    payload = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    output = Path(__file__).resolve().with_name('result.json')
    if args.check:
        assert output.read_text() == payload
    else:
        output.write_text(payload)
    for day, window in result['windows'].items():
        print(day, window['requested_off_roster_statuses'], window['retained_finra_positive_on_requested_legal_id'],
              len(window['new_exit_receipt_matches']), len(window['known_canceled_aon_requested_dates']))
    print(result['aon_legal_ledger_control'])


if __name__ == '__main__':
    main()
