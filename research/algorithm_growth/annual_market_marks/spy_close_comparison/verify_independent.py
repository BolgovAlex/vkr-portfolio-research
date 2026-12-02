"""Независимая сверка записей SPY в исходном архиве CTA со строками marks.csv"""
from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import time
from decimal import Decimal
import gzip
from hashlib import file_digest, sha256
import io
import json
from pathlib import Path
import re
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
ARCHIVE_SHA256 = '936c9ed05b9dc55e7a976c81f1d4d2d2e22630726cfef8e555d23c15e5fc1d45'
MARKED_SYMBOL = re.compile(rb',(?:"SPY"|SPY),')
KINDS = {
    'ConsolidatedEODSummary': 'consolidated',
    'FractionalConsolidatedEODSummary': 'consolidated',
    'ParticipantEODSummary': 'participant',
    'FractionalParticipantEODSummary': 'participant',
}


def spy_rows(body):
    header = body.split(b'\n', 2)[1]
    columns = next(csv.reader([header.decode('ascii')]))
    assert columns.count('Symbol') == 1
    offset = 0
    source_line = 1
    records = []
    for match in MARKED_SYMBOL.finditer(body):
        left = body.rfind(b'\n', 0, match.start()) + 1
        right = body.index(b'\n', match.end())
        source_line += body.count(b'\n', offset, left)
        offset = left
        fields = next(csv.reader([body[left:right].decode('ascii')]))
        # Обе формы CTA могут содержать дополнительное поле после именованных колонок
        assert len(fields) >= len(columns)
        row = dict(zip(columns, fields[:len(columns)], strict=True))
        if row['Symbol'] == 'SPY' and row['instrumentType'] == 'Equity':
            # Каждый из четырех типов EOD в обеих схемах распознается по своему исходному имени
            kind = KINDS[row['Msg Cat/Type']]
            timestamp = time.fromisoformat(row['TransTime'].lstrip('_'))
            sequence = int(row['SeqNum'].lstrip('_'))
            records.append((kind, (timestamp, sequence, source_line), row))
    return records


def latest(records, kind, market=None):
    filtered = [(key, row) for k, key, row in records
                if k == kind and (market is None or row['partiId'] == market)]
    assert filtered
    return max(filtered, key=lambda pair: pair[0])


def verify(archive_path):
    with archive_path.open('rb') as f:
        archive_hash = file_digest(f, 'sha256').hexdigest()
    assert archive_hash == ARCHIVE_SHA256
    result_raw = (HERE/'result.json').read_bytes()
    result = json.loads(result_raw)
    marks_raw = (HERE/'marks.csv').read_bytes()
    marks = list(csv.DictReader(io.StringIO(marks_raw.decode('utf-8'))))
    assert sha256(marks_raw).hexdigest() == result['csv_sha256']
    local_report = (HERE.parent/'cta_result.json').read_bytes()
    cnt = Counter()
    prices = []
    distributions = Counter()
    sign_counts = Counter()
    with ZipFile(archive_path) as z:
        assert len(z.namelist()) == len(set(z.namelist()))
        sums = {}
        for line in z.read('SHA256SUMS').decode('utf-8').splitlines():
            digest, name = line.split('  ', 1)
            assert name not in sums
            sums[name] = digest

        def member(name):
            raw = z.read(name)
            assert sha256(raw).hexdigest() == sums[name]
            return raw

        assert member('result/cta_result.json') == local_report
        assert sha256(local_report).hexdigest() == result['cta_result_sha256']
        observations = json.loads(local_report)['daily_source_observations']
        all_days = [obs['date'] for obs in observations]
        assert len(all_days) == 231 and sorted(set(all_days)) == all_days
        assert all_days[0] == '2025-12-31' and all_days[-1] == '2026-12-01'
        assert [row['date'] for row in marks] == all_days
        raw_members = {n for n in z.namelist() if n.startswith('source/CTA.Summary.EODSUM.') and n.endswith('.csv.gz')}
        assert raw_members == {f"source/{obs['file']}.gz" for obs in observations}
        for observation, mark in zip(observations, marks, strict=True):
            day = observation['date']
            assert mark['status'] == observation['status'] == 'verified'
            assert observation['file'] == 'CTA.Summary.EODSUM.' + day.replace('-', '') + '.csv'
            name = 'source/' + observation['file']
            meta = json.loads(member(name+'.json'))
            assert meta['day'] == day
            assert meta['url'] == 'https://ftp.nyse.com/cts_summary_files/' + observation['file']
            body = gzip.decompress(member(name+'.gz'))
            body_hash = sha256(body).hexdigest()
            assert body_hash == meta['body_sha256'] == observation['body_sha256'] == mark['raw_body_sha256']
            assert len(body) == meta['file_bytes']
            assert body.count(b'\n') == 3 + meta['messages'] == 3 + observation['source_messages']
            assert body.rstrip().endswith(f"\ntotal {meta['messages']}".encode())
            records = spy_rows(body)
            assert records
            keys = Counter((kind, row['partiId'], time_key[0]) for kind, time_key, row in records)
            duplicate_count = sum(n - 1 for n in keys.values())
            assert duplicate_count == int(mark['duplicate_spy_message_keys']) == 0
            cnt.update(kind for kind, _, _ in records)
            ckey, consolidated = latest(records, 'consolidated')
            listing = consolidated['primaryListingMarketPartiId']
            assert {r['primaryListingMarketPartiId'] for k, _, r in records if k == 'consolidated'} == {'ARCA'}
            assert listing == mark['primary_listing_market'] == 'ARCA'
            pkey, primary = latest(records, 'participant', listing)
            assert all(row['prevClosePriceDate'].strip('_ ') == '' for row in (primary, consolidated))
            pc, cc, po = (Decimal(primary['lastClosePrice']), Decimal(consolidated['lastClosePrice']),
                          Decimal(primary['openPrice']))
            assert min(pc, cc, po) > 0
            assert (pc, cc, po) == tuple(Decimal(mark[k]) for k in (
                'primary_close_usd', 'consolidated_close_usd', 'primary_open_usd'))
            assert pc == cc and Decimal(mark['close_difference_usd']) == Decimal(mark['close_difference_bps_vs_consolidated']) == 0
            for key, row, prefix in ((ckey,consolidated,'consolidated'),(pkey,primary,'primary')):
                assert str(key[2]) == mark[prefix+'_source_line'] and row['TransTime'] == mark[prefix+'_time']
            if prices:
                old_pc, old_cc = prices[-1]
                signs = (int(pc.compare(old_pc)), int(cc.compare(old_cc)))
                assert signs == (int(mark['primary_sign_vs_prior']), int(mark['consolidated_sign_vs_prior']))
                assert signs[0] == signs[1]
                sign_counts[signs[0]] += 1
            else:
                assert not mark['primary_sign_vs_prior'] and not mark['consolidated_sign_vs_prior']
            prices.append((pc,cc))
            distributions['sessions_with_open_different_from_close'] += (pc != po)
            for k, market in (('participant',listing),('consolidated',None)):
                earlier_and_last = {r['lastClosePrice'] for kind, _, r in records
                                    if kind == k and (market is None or r['partiId'] == market)}
                distributions[k+'_sessions_with_revised_close'] += (len(earlier_and_last) > 1)
            if day == all_days[-1]:
                last = (day,str(po),str(pc),str(cc),pkey[2],ckey[2])
    assert result['dataset_archive_sha256'] == archive_hash
    assert {f'SPY_{k}': n for k,n in cnt.items()} == result['spy_raw_message_counts']
    assert len(prices) == result['paired_positive_closes'] == result['sessions'] == 231
    assert sum(sign_counts.values()) == result['same_direction_transitions'] == result['adjacent_completed_transitions'] == 230
    assert result['different_close_dates'] == result['different_direction_transitions'] == result['missing_primary_or_consolidated_dates'] == []
    print('archive_sha256', archive_hash)
    print('result_sha256', sha256(result_raw).hexdigest())
    print('marks_sha256', sha256(marks_raw).hexdigest())
    print('verified_raw_members',len(prices),'verified_receipts',len(prices))
    print('spy_participant_rows',cnt['participant'],'spy_consolidated_rows',cnt['consolidated'])
    print('matching_closes',len(prices),'matching_directions',sum(sign_counts.values()),
          'up',sign_counts[1],'down',sign_counts[-1],'flat',sign_counts[0])
    print('first_transition_dates_closes_sign', all_days[0], all_days[1],
          prices[0][0], prices[1][0], int(prices[1][0].compare(prices[0][0])))
    for key in sorted(distributions):
        print(key,distributions[key])
    print('last_date_open_primary_close_consolidated_close_primary_line_consolidated_line',*last)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    verify(parser.parse_args().archive)
