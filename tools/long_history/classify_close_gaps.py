"""Join literal missing closes with dated public cessation evidence."""

from argparse import ArgumentParser
from datetime import date
from io import StringIO

import pandas as pd

from tools.long_history.data_gap_register import END, MEMBERS, OUT, PRICES, xcals


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    gaps = pd.read_csv(OUT / 'gap_intervals.csv.gz', dtype=str)
    gaps = gaps.loc[gaps.status.eq('missing_close')].drop(columns='status')
    earlier = pd.read_csv(OUT / 'terminal_gap_events.csv', dtype=str, keep_default_na=False)
    earlier = earlier.rename(columns={'gap_start': 'first_session', 'terms_url': 'source_url'})
    cutoffs = pd.read_csv(OUT / 'early_merger_cutoffs.csv', dtype=str, keep_default_na=False)
    cutoffs = cutoffs.set_index(['archive_ticker', 'gap_start'], verify_integrity=True).to_dict('index')
    cbe_marks = pd.read_csv(OUT / 'cbe_fund_marks.csv', dtype=str)
    assert cbe_marks.fund.nunique() == len(cbe_marks) == 5
    assert cbe_marks.unit_price.astype(float).eq(74.50).all()
    assert cbe_marks.as_of_date.eq('2012-11-30').all()
    inactive_sources = ['development_inactive_2010_2017.csv', 'development_inactive_2018_2021.csv',
                        'late_first_inactive_regular_session.csv']
    inactive = pd.concat([pd.read_csv(OUT / name, dtype=str) for name in inactive_sources if (OUT / name).exists()])
    assert inactive.archive_ticker.is_unique
    assert not earlier.duplicated(['archive_ticker', 'first_session']).any()
    inactive = inactive.set_index('archive_ticker').to_dict('index')
    earlier = earlier.set_index(['archive_ticker', 'first_session']).to_dict('index')
    result = []
    for row in gaps.to_dict('records'):
        ticker, start = row['archive_ticker'], row['first_session']
        date.fromisoformat(start)
        evidence = inactive.get(ticker) or earlier.get((ticker, start), {})
        cutoff = cutoffs.get((ticker, start), {})
        inactive_day = cutoff.get('first_inactive_regular_session', evidence.get('first_inactive_regular_session', ''))
        economic_day = cutoff.get('economic_inactive_from_session', '')
        note = evidence.get('note', '')
        disposition = 'needs_public_quote_or_event_evidence'
        if note.startswith('venue_transition_unresolved'):
            disposition = 'exchange_to_otc_holder_outcome_open'
        elif inactive_day and inactive_day <= start:
            disposition = 'after_regular_trading_ended'
        elif economic_day and economic_day <= start:
            disposition = 'after_legal_conversion'
        elif ticker == 'CBE-201211' and start == '2012-11-30':
            disposition = 'nominal_close_cross_checked'
        elif 'effective_date' in evidence and evidence['effective_date'] <= start:
            disposition = 'merger_terms_found_exact_trade_cutoff_open'
        elif inactive_day:
            disposition = 'part_of_gap_precedes_confirmed_stop'
        result.append({**row, 'disposition': disposition, 'first_inactive_regular_session': inactive_day,
                       'economic_inactive_from_session': economic_day,
                       'source_url': cutoff.get('source_url', evidence.get('source_url', ''))})
    frame = pd.DataFrame(result).sort_values(['first_session', 'archive_ticker'])
    assert frame.sessions.astype(int).sum() == 130
    buffer = StringIO()
    frame.to_csv(buffer, index=False, lineterminator='\n')
    verify_or_write(OUT / 'missing_close_dispositions.csv', buffer.getvalue().encode('utf-8'), args.check)
    ending = frame.loc[frame.disposition.isin(['after_regular_trading_ended', 'after_legal_conversion'])]
    spans = pd.read_parquet(MEMBERS)
    sessions = xcals.get_calendar('XNYS', start='1990-01-01', end='2026-12-31').sessions_in_range(
        '1990-01-02', END).tz_localize(None)
    exclusions = []
    for row in ending.itertuples(index=False):
        gap_start = pd.Timestamp(row.first_session)
        first_inactive = pd.Timestamp(row.first_inactive_regular_session or row.economic_inactive_from_session)
        span = spans.loc[spans.ticker.eq(row.archive_ticker) & spans.start.le(gap_start)
                         & (spans.end.isna() | spans.end.gt(gap_start))]
        assert len(span) == 1
        lower = max(first_inactive, span.start.iat[0])
        upper = span.end.iat[0] if pd.notna(span.end.iat[0]) else END + pd.Timedelta(days=1)
        exclusions.extend((row.archive_ticker, day, row.source_url, row.disposition)
                          for day in sessions[(sessions >= lower) & (sessions < upper)])
    fields = ['archive_ticker', 'date', 'source_url', 'basis']
    gate = pd.DataFrame(exclusions, columns=fields).sort_values(['date', 'archive_ticker'])
    assert not gate.duplicated(fields[:2]).any()
    archived = pd.read_parquet(PRICES, columns=['date', 'ticker', 'close'],
                               filters=[('date', 'in', list(gate.date.unique())),
                                        ('ticker', 'in', list(gate.archive_ticker.unique()))])
    archived = archived.rename(columns={'ticker': 'archive_ticker'})
    gate = gate.merge(archived, on=fields[:2], how='left', validate='one_to_one')
    gate['archived_close_present'] = gate.pop('close').gt(0)
    for name in ('trade_admitted', 'ordinary_bar_admitted'):
        gate[name] = False
    verify_or_write(OUT / 'inactive_keys.csv', gate.to_csv(index=False, lineterminator='\n').encode(), args.check)
    summary = frame.assign(sessions=frame.sessions.astype(int)).groupby('disposition').sessions.agg(['size', 'sum'])
    print(summary.to_string())
    print(f'Trade exclusions: {len(gate)}, with archived close: {gate.archived_close_present.sum()}')


def verify_or_write(path, body, check):
    if check:
        assert path.read_bytes() == body
    else:
        path.write_bytes(body)


if __name__ == '__main__':
    main()
