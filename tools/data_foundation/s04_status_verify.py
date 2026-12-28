"""Verify the released volume coverage and derive confirmed execution blocks."""

import csv
import json
from collections import defaultdict
from datetime import datetime

import pandas as pd

from tools.data_foundation.s04_status_coverage import CUTOFF, OUT, ROOT, inputs, sha256


CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
NYSE_HISTORICAL = ROOT / 'research/stages/s04/followup/nyse_halts_development.csv'


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as file:
        return list(csv.DictReader(file))


def as_datetime(day, clock):
    if not day or not clock:
        return None
    try:
        return datetime.fromisoformat(f'{day}T{clock}')
    except ValueError:
        return None


def rss_date(day):
    return datetime.strptime(day, '%m/%d/%Y').date().isoformat() if day else ''


def each_interval(nasdaq):
    for row in read_csv(NYSE_HISTORICAL):
        yield ('nyse_historical', row['Symbol'], row['Halt Date'], row['Halt Time'], row['Resume Date'],
               row['NYSE Resume Time'], row['Reason'])
    for row in read_csv(OUT / 'nyse_luld_matches.csv'):
        yield ('nyse_luld', row['source_symbol'], row['trigger_date'], row['halt_time_et'], row['trigger_date'],
               row['resume_time_et'], 'LULD')
    for row in nasdaq.to_dict('records'):
        yield ('nasdaq_rss', row['IssueSymbol'], rss_date(row['HaltDate']), row['HaltTime'],
               rss_date(row['ResumptionDate']), row['ResumptionTradeTime'], row['ReasonCode'])


def market_clock():
    calendar = pd.read_csv(CALENDAR, usecols=['date', 'open_at_utc', 'close_at_utc'])
    calendar = calendar.loc[calendar['date'].le(str(CUTOFF))].copy()
    for field in ['open_at_utc', 'close_at_utc']:
        calendar[field] = pd.to_datetime(calendar[field], utc=True).dt.tz_convert('America/New_York').dt.tz_localize(None)
    return {row.date: (row.open_at_utc, row.close_at_utc) for row in calendar.itertuples()}


def boundary_evidence(universe, nasdaq):
    sessions = market_clock()
    by_symbol = defaultdict(list)
    for row in universe.itertuples():
        by_symbol[row.source_symbol].append((row.day.isoformat(), row.security_id))
    flags = defaultdict(lambda: [False, False])
    evidence = set()
    for source, symbol, day, clock, resume_day, resume_clock, reason in each_interval(nasdaq):
        start = as_datetime(day, clock)
        end = as_datetime(resume_day, resume_clock)
        if start is None or end is None or end <= start or end.date() > CUTOFF:
            continue
        for session, security_id in by_symbol.get(symbol, []):
            open_at, close_at = sessions[session]
            blocks_open = start <= open_at < end
            blocks_close = start <= close_at < end
            if blocks_open or blocks_close:
                flag = flags[(session, security_id)]
                flag[0] |= blocks_close
                flag[1] |= blocks_open
                evidence.add((session, security_id, symbol, source, start.isoformat(), end.isoformat(), reason,
                              blocks_close, blocks_open))
    with (OUT / 'known_execution_halts.csv').open('w', newline='', encoding='utf-8') as file:
        writer = csv.writer(file, lineterminator='\n')
        writer.writerow(['date', 'security_id', 'blocks_close', 'blocks_open'])
        writer.writerows([(session, security_id, *map(int, flag)) for (session, security_id), flag in sorted(flags.items())])
    with (OUT / 'known_execution_halt_evidence.csv').open('w', newline='', encoding='utf-8') as file:
        writer = csv.writer(file, lineterminator='\n')
        writer.writerow(['date', 'security_id', 'source_symbol', 'source', 'halt_at_et', 'resume_at_et', 'reason',
                         'blocks_close', 'blocks_open'])
        writer.writerows(sorted(evidence))
    return {'keys': len(flags), 'blocked_close': sum(value[0] for value in flags.values()),
            'blocked_open': sum(value[1] for value in flags.values())}


def verify_volume(keys):
    volume = pd.read_csv(OUT / 'daily_volume_matches.csv.gz', dtype={'day': str})
    universe = set(zip(keys['day'].astype(str), keys['security_id'], keys['source_symbol']))
    observed = set(zip(volume['day'], volume['security_id'], volume['source_symbol']))
    assert len(volume) == len(observed) and observed == universe
    coverage = pd.read_csv(OUT / 'coverage_by_session.csv')
    cols = [col for col in volume.columns if col.startswith('finra_') and col.endswith('_total_volume')]
    assert cols
    observed_by_day = (volume.assign(nyse_positive=volume['nyse_total_volume'].gt(0),
                                     finra_positive=volume[cols].gt(0).any(axis=1))
                       .assign(any_positive=lambda f: f['nyse_positive'] | f['finra_positive'])
                       .groupby('day').agg(s04_keys=('security_id', 'size'), nyse_positive=('nyse_positive', 'sum'),
                                           finra_positive=('finra_positive', 'sum'), any_positive=('any_positive', 'sum')))
    pd.testing.assert_frame_equal(observed_by_day, coverage.set_index('day')[observed_by_day.columns])
    return observed_by_day.sum().to_dict()


def main():
    universe = inputs()
    if (OUT / 'nasdaq_rss_observations.csv.gz').is_file():
        nasdaq = pd.read_csv(OUT / 'nasdaq_rss_observations.csv.gz', keep_default_na=False)
    else:
        nasdaq = pd.DataFrame()
    if not nasdaq.empty:
        rss_counts = nasdaq.groupby('request').size().to_dict()
        assert rss_counts == {'haltdate:2010-08-02': 5, 'haltdate:2014-01-02': 24,
                              'haltdate:2020-03-09': 905, 'haltdate:2020-08-03': 47,
                              'haltdate:2021-12-01': 27, 'resumedate:2010-10-11': 7}
        artw, = [item for item in each_interval(nasdaq) if item[0] == 'nasdaq_rss' and item[1] == 'ARTW'
                 and item[2] == '2010-10-11']
        _, _, halt_day, halt_time, resume_day, resume_time, _ = artw
        open_at, close_at = market_clock()['2010-10-11']
        assert as_datetime(halt_day, halt_time) < open_at < as_datetime(resume_day, resume_time) < close_at
    metrics = {'volume_independent_recount': verify_volume(universe),
               'eligible_exchange_intervals': boundary_evidence(universe, nasdaq),
               'rss_open_crossing_control': 'ARTW; 2010-10-11; outside S04 calendar' if not nasdaq.empty else None,
               'source_hashes': {path.name: sha256(path.read_bytes()) for path in (CALENDAR, NYSE_HISTORICAL)},
               'coverage_rule': 'Positive volume confirms regular-session executions, with boundary status unknown.'}
    (OUT / 'verification.json').write_text(json.dumps(metrics, indent=2), encoding='utf-8')
    print(json.dumps(metrics, indent=2))


if __name__ == '__main__':
    main()
