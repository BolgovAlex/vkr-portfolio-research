"""Датированный справочник площадок S01 и границы подтвержденного закрытия."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from research.completion.s01_close_trade_probe import audit_trades as prior
from tools.data_foundation import sources_cta_summary as cta
from tools.data_foundation.m02_reserved_roster import coverage


HERE = Path(__file__).resolve().parent
PLAN = json.loads((HERE / 'protocol.json').read_text())
NYSE = ('1', 'N')
PRIMARY = {'N': 'NYSE', 'Q': 'NASDAQ', 'Z': 'BZX', 'A': 'NYSE_AMERICAN', 'P': 'NYSE_ARCA'}


def classify_first_close(root, raw, opening_roster, conditional):
    day = PLAN['first_close']
    matched_day, matched = prior.match_day(root, raw, day, opening_roster, conditional)
    compact = day.replace('-', '')
    scan_symbols = set(opening_roster) | {'BRK B', 'FI'}
    _, _, _, trades, _, listings, _ = prior.scan_trades(
        raw / f'EQY_US_TAQ_NYSE_TRADES_{compact}.gz', scan_symbols)
    marks, _, _, _ = cta.parse_summary((raw / f'CTA.Summary.EODSUM.{compact}.csv').read_bytes(),
                                       set(opening_roster) | {'FI'}, date.fromisoformat(day))
    daily = {row['source_symbol']: row for row in marks}
    exchange = {}
    for ticker in opening_roster:
        venues = {venue for _, venue in listings[ticker]}
        if len(venues) > 1:
            raise ValueError(f'Несколько площадок основного листинга у {ticker}')
        exchange[ticker] = PRIMARY.get(next(iter(venues), ''), 'unknown')
    assert all(listings[ticker] == {NYSE} for ticker in matched)
    nyse_not_matched = sorted(ticker for ticker in daily.keys() & opening_roster.keys() if ticker not in matched
                              and daily[ticker]['cta_primary_listing_market'] == 'NYSE'
                              and daily[ticker]['cta_primary_close_usd'] is not None)
    assert nyse_not_matched == ['BRK.B']
    assert listings['BRK B'] == {NYSE}
    brk_prices = {row[2] for row in trades['BRK B'].values()}
    assert brk_prices == {Decimal(str(daily['BRK.B']['cta_primary_close_usd']))}
    assert opening_roster['FISV'] == 'CUSIP.337738108' and 'FI' not in opening_roster
    assert listings['FI'] == {NYSE} and not listings['FISV']
    fiserv_price = Decimal(str(daily['FI']['cta_primary_close_usd']))
    assert {row[2] for row in trades['FI'].values()} == {fiserv_price}
    assert daily['FI']['cta_primary_listing_market'] == 'NYSE'
    bzx = {ticker: str(row['cta_primary_close_usd']) for ticker, row in daily.items()
           if row['cta_primary_listing_market'] == 'BATS_BZX' and row['cta_primary_close_usd'] is not None}
    record = {'by_primary_listing_nyse_directory': dict(sorted(Counter(exchange.values()).items())),
              'conditional_by_primary_listing_nyse_directory':
                  dict(sorted(Counter(exchange[ticker] for ticker in conditional).items())),
              'observed_matching_nyse_primary_closes': len(matched),
              'conditional_matching_nyse_primary_closes': len(matched & conditional),
              'nyse_local_closing_prints_other_primary_listings':
                  dict(sorted(Counter(exchange[ticker] for ticker in trades.keys() & exchange.keys()
                                      if exchange[ticker] != 'NYSE').items())),
              'bats_bzx_daily_marks_usd': bzx,
              'unknown_listing_in_nyse_directory': sorted(ticker for ticker, venue in exchange.items()
                                                           if venue == 'unknown'),
              'literal_unmatched_nyse_close': nyse_not_matched,
              'brk_b_alias_diagnostic_price_usd': str(min(brk_prices)),
              'fiserv_diagnostic': {'frozen_ticker': 'FISV', 'actual_ticker': 'FI', 'cusip': '337738108',
                                    'nyse_listing_from': '2023-06-07', 'fi_close_usd': str(fiserv_price),
                                    'in_conditional_universe': 'FISV' in conditional},
              'baseline_fixture_print': matched_day['fixture_market_print'],
              'tap_reopening': tap_reopening(raw)}
    return record, {opening_roster[ticker] for ticker in matched}


def tap_reopening(raw):
    day = '2023-10-03'
    release = prior.PLAN['days'][day]
    path = raw / 'EQY_US_TAQ_NYSE_TRADES_20231003.gz'
    prior.check_file(path, release['trades_bytes'], release['trades_sha256'])
    _, _, _, trades, _, listings, updates = prior.scan_trades(path, {'TAP'})
    assert listings['TAP'] == {NYSE}
    ordered = sorted(updates['TAP'])
    halt, = [row for row in ordered if row[-1]]
    trade, = trades['TAP'].values()
    resume = max(row for row in ordered if row[:2] <= trade[:2])
    assert halt[0] < '16:00:00' < resume[0] < trade[0] and resume[-1] is False
    assert (halt[1], resume[1], trade[1]) == (1488, 1495, 1496)
    return {'trading_date': day, 'state_at_16_et': 'halted', 'halt_time_et': halt[0],
            'reopening_time_et': resume[0], 'closing_trade_time_et': trade[0],
            'closing_price_usd': str(trade[2]), 'closing_trade_shares': trade[3]}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    _, roster = prior.roster(args.root)
    candidates = coverage(PLAN['opening_signal'])
    assert candidates.ticker.to_dict() == {security: ticker for ticker, security in roster.items()}
    conditional = set(candidates.loc[candidates.joint_candidate, 'ticker'])
    report, _ = classify_first_close(args.root, args.raw, roster, conditional)
    if args.check and report != json.loads((HERE / 'venues.json').read_text()):
        raise SystemExit('Квитанция площадок не совпала')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
