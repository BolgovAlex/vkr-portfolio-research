"""Independently cross-check recent coverage keys and a sample of price admissions."""

import json
from pathlib import Path
import xml.etree.ElementTree as xml

import pandas as pd

from collect_recent import OUT, ROOT, SOURCE_MANIFEST, json_file, sha256


BASE = ROOT / 'research/stage_close/s02'
ARCHIVE = ROOT / '.research_work/long_history/prices/johnbrick_prices.parquet'
NONTRADE = ROOT / '.research_work/long_history/universe/source/johnbrick_no_trade_days.csv'
SESSIONS = ROOT / 'data/long_history/market/sessions.csv'
KEY = ['signal_date', 'holding_key', 'membership_accession']


def symbol(value):
    return value.replace('/', '-').replace('.', '-').upper()


def direct_observations(records):
    result = {}
    for record in records:
        root = xml.parse(ROOT / record['xml']['file'])
        for investment in root.findall('.//{*}invstOrSec'):
            tickers = investment.findall('./{*}identifiers/{*}ticker')
            if len(tickers) == 1 and investment.findtext('{*}assetCat') == 'EC':
                key = record['accession'], investment.findtext('{*}cusip')
                assert key not in result
                result[key] = symbol(tickers[0].attrib['value'])
    return result


def source_anchors(records):
    result = {}
    for record in records:
        root = xml.parse(ROOT / record['file'])
        for investment in root.findall('.//{*}invstOrSec'):
            if investment.findtext('{*}assetCat') != 'EC':
                continue
            cusip = investment.findtext('{*}cusip')
            if cusip in {None, 'N/A', '000000000'}:
                continue
            key = record['accession'], cusip
            assert key not in result
            result[key] = float(investment.findtext('{*}valUSD')) / float(investment.findtext('{*}balance'))
    return result


def verify_prices(accepted, membership, records, base_protocol):
    calendar = pd.DatetimeIndex(pd.read_csv(SESSIONS, usecols=['date'], parse_dates=['date']).date)
    nontrade = pd.read_csv(NONTRADE, usecols=['date', 'ticker'], parse_dates=['date'])
    samples = []
    required = base_protocol['warmup_sessions_including_signal']
    for date, group in accepted.groupby('signal_date'):
        candidates = group.sort_values('cusip').iloc[[0, len(group) // 2, len(group) - 1]]
        window = calendar[calendar <= date][-required:]
        tickers = candidates.provider_ticker.tolist()
        q = pd.read_parquet(ARCHIVE, columns=['date', 'ticker', 'close', 'adj_close', 'source'],
                            filters=[('date', '>=', candidates.oldest_anchor.min()), ('date', '<=', date),
                                     ('ticker', 'in', tickers)])
        known = [record for record in records if record['available_at'] <= group.signal_at_utc.iat[0]]
        known = {record['report_date']: record['accession'] for record in known}
        for row in candidates.itertuples(index=False):
            quotes = q.loc[q.ticker.eq(row.provider_ticker)].set_index('date').sort_index()
            clashes = nontrade.loc[nontrade.ticker.eq(row.provider_ticker), 'date']
            ratios = []
            for period, accession in sorted(known.items(), reverse=True):
                session = calendar.asof(period)
                if session < row.oldest_anchor:
                    break
                assert session in quotes.index and session not in set(clashes)
                ratio = quotes.at[session, 'close'] / membership[accession, row.cusip]
                ratios.append(ratio)
            assert len(ratios) == row.anchor_count
            assert abs(max(abs(ratio / ratios[0] - 1) for ratio in ratios) - row.max_relative_anchor_error) < 1e-12
            warmup = quotes.reindex(window)
            assert not window.isin(clashes).any()
            assert warmup.source.isin(base_protocol['candidate_price_sources']).all()
            assert warmup.adj_close.notna().all() and warmup.adj_close.gt(0).all()
            samples.append({'signal_date': date.date().isoformat(), 'cusip': row.cusip,
                            'provider_ticker': row.provider_ticker, 'anchors_rechecked': len(ratios),
                            'warmup_sessions_rechecked': len(window)})
    return samples


def main():
    new = pd.read_parquet(OUT / 'local/eligibility.parquet')
    old = pd.read_parquet(BASE / 'local/eligibility.parquet', columns=KEY + ['analytical_eligible'],
                          filters=[('signal_date', '>=', new.signal_date.min()),
                                   ('signal_date', '<=', new.signal_date.max())])
    base_manifest = json.loads((BASE / 'build_manifest.json').read_bytes())
    old_path = BASE / 'local/eligibility.parquet'
    assert sha256(old_path) == base_manifest['outputs'][old_path.relative_to(ROOT).as_posix()]
    pd.testing.assert_frame_equal(new[KEY].sort_values(KEY).reset_index(drop=True),
                                  old[KEY].sort_values(KEY).reset_index(drop=True))
    assert not old.analytical_eligible.any()
    linked = new.dropna(subset=['ticker_evidence_accession'])
    source = json.loads(SOURCE_MANIFEST.read_bytes())['reports']
    raw_tickers = direct_observations(source)
    assert all(raw_tickers[row.ticker_evidence_accession, row.cusip] == row.ticker
               for row in linked.itertuples(index=False))
    records = json.loads((BASE / 'source_manifest.json').read_bytes())['nport']
    records = [record for record in records if record['report_date'] >= '2022-12-31']
    for record in records:
        next_day = (pd.Timestamp(record['filing_date']) + pd.DateOffset(days=1)).tz_localize('America/New_York')
        record['available_at'] = max(next_day, pd.Timestamp(record['accepted_at_utc']))
        record['report_date'] = pd.Timestamp(record['report_date'])
    membership = source_anchors(records)
    base_protocol = json.loads((BASE / 'protocol.json').read_bytes())
    samples = verify_prices(new.loc[new.analytical_eligible], membership, records, base_protocol)
    result = {'status': 'passed', 'frozen_membership_keys_checked': len(new),
              'direct_ticker_observations_checked': len(linked), 'sampled_price_admissions_checked': len(samples),
              'price_anchors_rechecked': sum(item['anchors_rechecked'] for item in samples),
              'warmup_sessions_rechecked': sum(item['warmup_sessions_rechecked'] for item in samples),
              'verifier_sha256': sha256(Path(__file__)), 'price_samples': samples}
    json_file(OUT / 'independent_verification.json', result)
    print({key: value for key, value in result.items() if key != 'price_samples'})


if __name__ == '__main__':
    main()
