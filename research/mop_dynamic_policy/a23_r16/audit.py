"""Воспроизводимая классификация 108 закрепленных ключей R16 A23."""

import argparse
import bisect
import collections
import csv
import hashlib
import io
from datetime import date, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PINS = {
    'research/hq_reviews/r16/terra_a.csv': '99a59c469366d0c1ce740d65b0f67afd15be2382108668cc02f636df175249a2',
    'research/hq_reviews/r15/limits.csv': '4d5cb17908593366a07ddfd95db938876bc6b4ae9d0345c8b3a0aa058ae7c372',
    'research/mop_dynamic_policy/a19_r15/lag_2019.csv': 'ca970e093042797183343c1d35dac0fc40e1bc4344e2e7c1b20159a991ed07e4',
    'research/mop_dynamic_policy/a20_r14b/lag_2020.csv': 'fff2f1d63b641aba9239dc21f8c31365e534d9569759b1028a606c24c437f55c',
    'research/mop_dynamic_policy/a20_r14b/lag_2021.csv': 'ee153b6f5f00f29a02ee90e3282219159c3ff6348bc1361b079b7b232013a2df',
    'research/mop_dynamic_policy/a23_r16/sec13f_extract.csv': '60314d1e10d90032cca183307a2657630467ceb1bdced420c37ec465db4fcc17',
    'research/mop_dynamic_policy/a23_r16/filing_header_extract.csv': '56e6158451253ce41b0e0277684bfa0996077a0d5603d950d593bdeb8d3749e8',
    'research/mop_dynamic_policy/a23_r16/filing_coverage.csv': 'ce61347e953a2d7fd0d71b61c7903346865b561f99e51e08dc9ee705e24765d4',
    'data/release_v1/market_inputs/sessions.csv': '0d452023f1d2dc6af0c342fcf69de00c7c3f1eb5050cecc12a78302b98c3b655',
}
OUT = HERE / 'results.csv'
FIELDS = [
    'year', 'lag', 'signal', 'execution', 'security_id', 'symbol_hint', 'group',
    'issue_lag_status', 'issue_signal_status', 'issue_execution_status',
    'ticker_lag_status', 'ticker_signal_status', 'ticker_execution_status',
    'execution_symbol_diagnostic',
    'class_lag_status', 'class_signal_status', 'class_execution_status',
    'share_unit_status', 'primary_listing_lag_status', 'primary_listing_signal_status',
    'primary_listing_execution_status', 'crossstats_listing_code_model_match',
    'crossstats_q_closing_shares_candidate', 'other_venue_shares_not_primary',
    'volume_status', 'signal_at_utc', 'crossstats_mdtm_utc', 'snapshot_time_status',
    'publication_time_status', 'version_status', 'strict_signal_status',
    'reason', 'crossstats_file', 'crossstats_sha256', 'r15_hq_status', 'prior_sec_filing_date',
    'prior_sec_filing_path', 'prior_sec_filing_status', 'prior_sec_metadata_status',
    'prior_sec_acceptance_header_text', 'prior_sec_metadata_unknown_reason',
    'prior_sec_source_sha256', 'sec13f_q1_class_diagnostic',
    'sec13f_q3_class_diagnostic', 'sec13f_class_scope',
]
KEY_FIELDS = ('lag', 'signal', 'execution', 'security_id')


def load(relative):
    raw = (ROOT / relative).read_bytes()
    if hashlib.sha256(raw).hexdigest() != PINS[relative]:
        raise ValueError('input SHA mismatch: ' + relative)
    return list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline='')))


def key(row):
    return tuple(row[name] for name in KEY_FIELDS)


def validate_dates(row):
    values = [date.fromisoformat(row[name]) for name in KEY_FIELDS[:3]]
    if not (date(2018, 1, 1) <= values[0] < values[1] < values[2] <= date(2021, 12, 31)):
        raise ValueError('date outside allowed window or unordered')
    if int(row['year']) != values[2].year:
        raise ValueError('execution year mismatch')


def candidate_filing(row):
    if row['prior_filing_status'] != 'candidate_not_independent_identity':
        raise ValueError('unexpected filing status')
    if date.fromisoformat(row['prior_filing_date']) > date.fromisoformat(row['lag']):
        raise ValueError('filing later than lag')
    if not row['prior_filing_path'].startswith('edgar/data/'):
        raise ValueError('unexpected filing path')
    return row['prior_filing_date'], row['prior_filing_path'], row['prior_filing_status']


def stamp(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('timestamp without timezone')
    return parsed


def identity_guard(item, prior):
    # Совпадение модели не является независимым доказательством выпуска
    if (prior['earlier_symbol'] != item['prior_symbol'] or
            prior['signal_symbol'] != item['prior_symbol'] or
            prior['identity_status'] != 's04_three_point_model_consistent'):
        raise ValueError('prior model identity incomplete or inconsistent')
    anchor = date.fromisoformat(prior['prior_anchor_signal'])
    anchor_time = stamp(prior['prior_anchor_signal_at_utc']).astimezone(timezone.utc)
    if anchor >= date.fromisoformat(item['lag']):
        raise ValueError('prior anchor not before lag')
    if anchor_time.date() != anchor or anchor_time.date() >= date.fromisoformat(item['lag']):
        raise ValueError('prior anchor timestamp inconsistent with date')
    if anchor_time >= stamp(prior['signal_at_utc']):
        raise ValueError('prior anchor not before signal')


def execution_symbol_diagnostic(item, prior):
    # Поздний тикер применяется только как диагностика, не как основание допуска
    value = prior['execution_symbol']
    if not value:
        return 'missing_diagnostic_not_decision'
    if value != item['prior_symbol']:
        return 'differs_diagnostic_not_decision'
    return 'matches_diagnostic_not_decision'


def snapshot_time(prior, calendar_signal):
    signal = stamp(prior['signal_at_utc'])
    if signal != stamp(calendar_signal):
        raise ValueError('signal time mismatch with calendar')
    if not prior['ftp_mdtm_utc']:
        return 'UNKNOWN_no_mdtm'
    if stamp(prior['ftp_mdtm_utc']) >= signal:
        return 'REJECTED_current_snapshot_mdtm_at_or_after_signal'
    return 'early_mdtm_not_proof_of_original_version'


def classify_volume(group, row):
    observed = row['volume_status']
    q = row['nasdaq_q_closing_shares']
    other = row['other_venue_closing_shares']
    code = row['reported_listing_market']
    if group in ('critical_pair', 'critical_sale'):
        if observed != 'Q_positive' or code != 'Q' or not q.isdigit() or int(q) <= 0 or other:
            raise ValueError('unexpected Nasdaq candidate')
        return q, '', 'nasdaq_q_candidate_not_independently_identified', 'first_publication_and_version_unproven'
    if observed != group or q:
        raise ValueError('unexpected non-primary volume')
    if group == 'no_nasdaq_row':
        if code or other:
            raise ValueError('missing row must not become zero')
        return '', '', 'unknown_missing_nasdaq_row', 'no_primary_auction_volume_or_identity'
    if code != 'N':
        raise ValueError('outside Q listing code mismatch')
    if group == 'outside_Q_zero':
        if other != '0':
            raise ValueError('outside Q zero not preserved')
    elif group == 'outside_Q_positive':
        if not other.isdigit() or int(other) <= 0:
            raise ValueError('outside Q positive not preserved')
    else:
        raise ValueError('unexpected group')
    return '', other, 'unknown_primary_other_venue_observed', 'no_primary_auction_volume_or_identity'


def diagnostic_class(q1, q3):
    if not q1 and not q3:
        return 'no_sec13f_extract_for_key'
    if not q1 or not q3:
        raise ValueError('incomplete quarter list')
    return 'quarterly_diagnostic_same_class_not_dated_identity' if q1 == q3 else 'quarterly_diagnostic_different_classes_review_required'


def assemble(queue, previous, coverage, classes, sessions, limits, filing_headers):
    qkeys = set()
    for row in queue:
        validate_dates(row)
        if key(row) in qkeys:
            raise ValueError('duplicate queue key')
        qkeys.add(key(row))
    if len(qkeys) != 108:
        raise ValueError('expected 108 unique keys')
    sec2021 = {x['security_id'] for x in queue if x['year'] == '2021'}
    if len(sec2021) != 27:
        raise ValueError('expected 27 securities in 2021')
    c = {}
    for item in classes:
        if item['security_id'] not in sec2021 or item['period'] not in ('2021-Q1', '2021-Q3'):
            raise ValueError('unexpected SEC 13F class extract')
        ck = item['security_id'], item['period']
        if ck in c:
            raise ValueError('duplicate SEC 13F class')
        c[ck] = item['class']
    if len(c) != 54:
        raise ValueError('expected 54 SEC 13F classes')
    old = {}
    for record in previous:
        # Отбор до вывода и использования дополнительных полей
        k = (record['lag'], record['signal'], record.get('execution') or record.get('planned_session'), record['security_id'])
        if k not in qkeys:
            continue
        if k in old:
            raise ValueError('duplicate old key')
        old[k] = record
    cov = {}
    for item in coverage:
        if key(item) not in qkeys or key(item) in cov:
            raise ValueError('coverage key mismatch')
        cov[key(item)] = item
    if set(old) != qkeys or set(cov) != qkeys:
        raise ValueError('coverage mismatch')
    hq = {}
    for record in limits:
        k = key(record)
        if k not in qkeys:
            continue
        if k in hq:
            raise ValueError('duplicate R15 status key')
        hq[k] = {'status': record['status'], 'report_sha256': record['report_sha256']}
    expected_hq = {key(row) for row in queue if row['year'] in ('2020', '2021')}
    if set(hq) != expected_hq:
        raise ValueError('R15 status coverage mismatch')
    headers = {}
    prefix = 'https://www.sec.gov/Archives/'
    for record in filing_headers:
        if not record['source_url'].startswith(prefix):
            raise ValueError('unexpected SEC source URL')
        filename = record['source_url'][len(prefix):]
        if filename in headers or not filename.startswith('edgar/data/'):
            raise ValueError('duplicate or invalid SEC source')
        if record['publication_time_status'] != 'UNKNOWN':
            raise ValueError('SEC acceptance is not publication evidence')
        source_sha = record['receipt_full_sha256']
        is_partial = record['unknown_reason'] == 'PARTIAL_RECEIPT_NO_FULL_DOCUMENT'
        if is_partial and source_sha:
            raise ValueError('partial source reported as full hash')
        if not is_partial and (len(source_sha) != 64 or any(c not in '0123456789abcdef' for c in source_sha)):
            raise ValueError('full SEC source hash missing')
        if record['metadata_status'] == 'HEADER_MATCHED':
            text = record['sec_acceptance_header_text']
            if record['acceptance_status'] != 'SEC_ACCEPTANCE_TEXT_ONLY' or len(text) != 14 or not text.isdigit():
                raise ValueError('invalid SEC acceptance text')
            if datetime.strptime(text, '%Y%m%d%H%M%S').date() != date.fromisoformat(record['filed_date']):
                raise ValueError('SEC acceptance date mismatch')
            if record['unknown_reason']:
                raise ValueError('matched header has unknown reason')
        elif record['metadata_status'] == 'UNKNOWN':
            if record['sec_acceptance_header_text'] or record['acceptance_status'] != 'UNKNOWN':
                raise ValueError('unknown header has acceptance time')
            if record['unknown_reason'] not in ('HEADER_PARSER_REJECTED', 'PARTIAL_RECEIPT_NO_FULL_DOCUMENT'):
                raise ValueError('unexpected header failure')
        else:
            raise ValueError('unexpected SEC header status')
        headers[filename] = record
    if len(headers) != 65:
        raise ValueError('expected 65 SEC header records')
    session_map = {r['session_date']: r for r in sessions if '2018-01-01' <= r['session_date'] <= '2021-12-31'}
    allowed_sessions = sorted(session_map)
    out = []
    for item in queue:
        k = key(item)
        lag, signal, execution, sid = k
        pos = bisect.bisect_left(allowed_sessions, signal)
        if pos == 0 or pos + 1 >= len(allowed_sessions) or allowed_sessions[pos-1:pos+2] != [lag, signal, execution]:
            raise ValueError('queue calendar mismatch')
        prior = old[k]
        identity_guard(item, prior)
        time_status = snapshot_time(prior, session_map[signal]['monthly_signal_at_utc'])
        filing_date, filing_path, filing_status = candidate_filing(cov[k])
        header = headers[filing_path]
        if (header['target_security_id'] != sid or header['symbol_hint'] != item['prior_symbol'] or
                header['filed_date'] != filing_date or
                header['mapping_status'] != 'candidate_from_issuer_filing_not_independent_cusip_ticker_link'):
            raise ValueError('SEC prior header does not match candidate')
        qvol, other, volume_status, reason = classify_volume(item['group'], prior)
        if k in hq:
            expected_status = 'Q_conditional' if item['group'] in ('critical_pair', 'critical_sale') else item['group']
            if hq[k]['status'] != expected_status or hq[k]['report_sha256'] != prior['source_sha256']:
                raise ValueError('R15 status or report digest mismatch')
        if time_status.startswith('REJECTED'):
            volume_status += '_late_snapshot_diagnostic_only'
            reason += ';current_snapshot_mdtm_at_or_after_signal'
        q1, q3 = c.get((sid, '2021-Q1'), ''), c.get((sid, '2021-Q3'), '')
        class_scope = diagnostic_class(q1, q3)
        row = dict(zip(FIELDS, [''] * len(FIELDS)))
        row.update({name: item[name] for name in ('year', 'lag', 'signal', 'execution', 'security_id', 'group')})
        row.update({
            'symbol_hint': item['prior_symbol'],
            'issue_lag_status': 'UNKNOWN', 'issue_signal_status': 'UNKNOWN', 'issue_execution_status': 'UNKNOWN',
            'ticker_lag_status': 'UNKNOWN_model_hint_only', 'ticker_signal_status': 'UNKNOWN_model_hint_only',
            'ticker_execution_status': 'UNKNOWN_model_hint_only',
            'execution_symbol_diagnostic': execution_symbol_diagnostic(item, prior),
            'class_lag_status': 'UNKNOWN', 'class_signal_status': 'UNKNOWN', 'class_execution_status': 'UNKNOWN',
            'share_unit_status': 'UNKNOWN_issue_basis',
            'primary_listing_lag_status': 'UNKNOWN', 'primary_listing_signal_status': 'UNKNOWN',
            'primary_listing_execution_status': 'UNKNOWN',
            'crossstats_listing_code_model_match': prior['reported_listing_market'],
            'crossstats_q_closing_shares_candidate': qvol, 'other_venue_shares_not_primary': other,
            'volume_status': volume_status, 'signal_at_utc': prior['signal_at_utc'],
            'crossstats_mdtm_utc': prior['ftp_mdtm_utc'], 'snapshot_time_status': time_status,
            'publication_time_status': 'UNKNOWN_first_publication',
            'version_status': 'REJECTED_current_snapshot' if time_status.startswith('REJECTED') else 'UNKNOWN_asof_version',
            'strict_signal_status': 'UNKNOWN', 'reason': reason,
            'crossstats_file': prior['source_file'], 'crossstats_sha256': prior['source_sha256'],
            'r15_hq_status': hq[k]['status'] if k in hq else 'not_in_r15_2019_use_a19',
            'prior_sec_filing_date': filing_date, 'prior_sec_filing_path': filing_path,
            'prior_sec_filing_status': filing_status, 'prior_sec_metadata_status': header['metadata_status'],
            'prior_sec_acceptance_header_text': header['sec_acceptance_header_text'],
            'prior_sec_metadata_unknown_reason': header['unknown_reason'],
            'prior_sec_source_sha256': header['receipt_full_sha256'],
            'sec13f_q1_class_diagnostic': q1,
            'sec13f_q3_class_diagnostic': q3, 'sec13f_class_scope': class_scope,
        })
        out.append(row)
    return out


def render(rows):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode('utf-8')


def selftest():
    missing = {'volume_status': 'no_nasdaq_row', 'nasdaq_q_closing_shares': '', 'other_venue_closing_shares': '', 'reported_listing_market': ''}
    assert classify_volume('no_nasdaq_row', missing)[:2] == ('', '')
    invalid = dict(missing, other_venue_closing_shares='0')
    try:
        classify_volume('no_nasdaq_row', invalid)
    except ValueError:
        pass
    else:
        raise AssertionError('missing row silently converted to zero')
    zero = {'volume_status': 'outside_Q_zero', 'nasdaq_q_closing_shares': '', 'other_venue_closing_shares': '0', 'reported_listing_market': 'N'}
    assert classify_volume('outside_Q_zero', zero)[:2] == ('', '0')
    assert diagnostic_class('COM', 'CL A') == 'quarterly_diagnostic_different_classes_review_required'
    assert diagnostic_class('COM', 'COM') == 'quarterly_diagnostic_same_class_not_dated_identity'
    late = {'prior_filing_status': 'candidate_not_independent_identity', 'prior_filing_date': '2021-11-02',
            'lag': '2021-10-28', 'prior_filing_path': 'edgar/data/1/x.txt'}
    try:
        candidate_filing(late)
    except ValueError:
        pass
    else:
        raise AssertionError('late filing accepted')
    positive = {'volume_status': 'Q_positive', 'nasdaq_q_closing_shares': '15', 'other_venue_closing_shares': '', 'reported_listing_market': 'Q'}
    assert classify_volume('critical_pair', positive)[0] == '15'
    try:
        classify_volume('critical_pair', dict(positive, reported_listing_market='N'))
    except ValueError:
        pass
    else:
        raise AssertionError('other exchange accepted as Nasdaq Q')
    item = {'prior_symbol': 'LNT', 'lag': '2019-04-29'}
    prior = {'earlier_symbol': 'LNT', 'signal_symbol': 'LNT', 'identity_status': 's04_three_point_model_consistent',
             'prior_anchor_signal': '2019-03-29', 'prior_anchor_signal_at_utc': '2019-03-29T23:00:00Z',
             'signal_at_utc': '2019-04-30T23:00:00Z', 'ftp_mdtm_utc': '2019-04-30T01:30:01Z', 'execution_symbol': 'LNT'}
    identity_guard(item, prior)
    for delta in ({'earlier_symbol': ''}, {'earlier_symbol': 'VZ'}, {'identity_status': 'missing_prior_anchor'},
                  {'prior_anchor_signal': '2019-05-01'},
                  {'prior_anchor_signal_at_utc': '2019-04-30T22:59:59Z'}):
        try:
            identity_guard(item, dict(prior, **delta))
        except ValueError:
            continue
        raise AssertionError('incomplete or later model anchor accepted')
    assert execution_symbol_diagnostic(item, prior) == 'matches_diagnostic_not_decision'
    assert execution_symbol_diagnostic(item, dict(prior, execution_symbol='VZ')) == 'differs_diagnostic_not_decision'
    assert execution_symbol_diagnostic(item, dict(prior, execution_symbol='')) == 'missing_diagnostic_not_decision'
    assert snapshot_time(prior, '2019-04-30T23:00:00+00:00') == 'early_mdtm_not_proof_of_original_version'
    later = dict(prior, ftp_mdtm_utc='2019-05-01T04:00:00Z')
    assert snapshot_time(later, '2019-04-30T23:00:00Z').startswith('REJECTED')
    print('PASS synthetic missing/zero, other venue, class change, late filing, anchor, code, late snapshot')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selftest', action='store_true')
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if sum((args.selftest, args.write, args.check)) != 1:
        parser.error('choose exactly one mode')
    if args.selftest:
        selftest()
        return
    queue = load('research/hq_reviews/r16/terra_a.csv')
    previous = []
    for path in ('research/mop_dynamic_policy/a19_r15/lag_2019.csv',
                 'research/mop_dynamic_policy/a20_r14b/lag_2020.csv',
                 'research/mop_dynamic_policy/a20_r14b/lag_2021.csv'):
        previous.extend(load(path))
    rows = assemble(queue, previous,
                    load('research/mop_dynamic_policy/a23_r16/filing_coverage.csv'),
                    load('research/mop_dynamic_policy/a23_r16/sec13f_extract.csv'),
                    load('data/release_v1/market_inputs/sessions.csv'),
                    load('research/hq_reviews/r15/limits.csv'),
                    load('research/mop_dynamic_policy/a23_r16/filing_header_extract.csv'))
    output = render(rows)
    if args.write:
        OUT.write_bytes(output)
    elif OUT.read_bytes() != output:
        raise ValueError('published output differs from fixed inputs')
    counts = collections.Counter(row['group'] for row in rows)
    print('PASS rows=108 unique=108 strict_unknown=108 groups=' + str(dict(sorted(counts.items()))))
    print('results_sha256=' + hashlib.sha256(output).hexdigest())


if __name__ == '__main__':
    main()
