"""Inventory dated corporate-action checks for the frozen October 2022 admission pilot."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

import pandas as pd

from tools.data_foundation import m02_reserved_cfo_crosscheck as cfo
from tools.data_foundation import m02_reserved_join as joint
from tools.data_foundation import m02_reserved_quotes as quotes
from tools.s09 import m06_reserved_release_review as release
from tools.s09 import m06_reserved_settlement as settlement
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = release.COMPLETION / 'm06_october_rights'
PROTOCOL = OUT / 'protocol.json'
SIGNALS = quotes.OUT / 'signal_coverage.parquet'
EXECUTIONS = quotes.OUT / 'execution_coverage.parquet'


def coverage(signal):
    query = [('signal_date', '==', signal)]
    key = 'security_id'
    signals = pd.read_parquet(SIGNALS, columns=[key, 'ticker', 'provider_ticker',
                                               'provider_symbol_matches', 'archive_sha256'], filters=query)
    executions = pd.read_parquet(EXECUTIONS, columns=[key, 'next_scheduled_session', 'holder_exit_session',
        'raw_holder_path_complete', 'holder_provider_or_known_event_days',
        'holder_ticker_cusip_change_observed_in_s02', 'strict_ledger_available'], filters=query)
    anchors = pd.read_parquet(joint.ANCHORS, columns=[key, 'potential_next_mark'], filters=query)
    _, rows, _ = cfo.run(cfo.SOURCES)
    cfo_rows = pd.read_csv(StringIO(rows), usecols=['signal_date', key, 'status'], dtype=str)
    accounts = cfo_rows.loc[cfo_rows.signal_date.eq(signal), [key, 'status']]
    merged = signals.set_index(key, verify_integrity=True)
    for layer in (executions, anchors, accounts):
        assert set(layer[key]) == set(merged.index)
        merged = merged.join(layer.set_index(key, verify_integrity=True), validate='one_to_one')
    merged['joint_candidate'] = merged.potential_next_mark & merged.status.eq('observed_asof_in_saved_snapshot')
    return merged


def archive_records():
    january = quotes.january
    source_files = january.FUTURE, january.RETRY
    records = [*load_json(january.FUTURE),
               *(json.loads(line) for line in january.RETRY.read_text().splitlines() if line)]
    return {item['ticker']: item for item in records if item['status'] == 'downloaded'}, source_files


def run():
    plan = load_json(PROTOCOL)
    signal, first, last = (plan[name] for name in ('signal_date', 'first_session', 'last_session'))
    roster = coverage(signal)
    assert pd.to_datetime(roster.next_scheduled_session).eq(first).all()
    assert pd.to_datetime(roster.holder_exit_session).eq(last).all()
    assert not roster.strict_ledger_available.any()
    selected = release.read(release.OUT / 'by_month.csv').loc[signal]
    assert len(roster) == selected.dated_s02_issues
    assert roster.joint_candidate.sum() == selected.conditional_cfo_and_next_mark

    dividend = pd.read_csv(settlement.DIVIDENDS, dtype=str).set_index(['security_id', 'ex_date'], verify_integrity=True)
    published_basis = pd.read_csv(quotes.january.ACTIONS, dtype=str).fillna('')
    known = published_basis.loc[published_basis.announced_date.le(signal)
                                & published_basis.ex_date.between(first, last)]
    known_by_issue = {key: list(group.itertuples(index=False)) for key, group in known.groupby('security_id')}
    records, archive_sources = archive_records()
    events, consulted = [], []
    for issue, row in roster.sort_index().iterrows():
        flags = {}
        if row.provider_symbol_matches:
            archive = quotes.read_archive(records[row.ticker], last)
            assert archive.symbol == row.provider_ticker and archive.receipt['sha256'] == row.archive_sha256
            consulted.append((row.ticker, archive.receipt['sha256']))
            for kind, days in archive.events.items():
                for day in days:
                    if first <= day <= last:
                        flags.setdefault(day, set()).add(kind)
        for term in known_by_issue.get(issue, ()):
            flags.setdefault(term.ex_date, set()).add('dated_issuer_' + term.kind)
        assert sum(day > first for day in flags) == row.holder_provider_or_known_event_days
        for day, kinds in sorted(flags.items()):
            receipt = dividend.loc[(issue, day)] if (issue, day) in dividend.index else None
            evidence_state = 'needs_issuer_or_exchange_terms'
            url = ''
            if receipt is not None:
                assert kinds == {'dividends'} and receipt.ticker == row.ticker
                assert receipt.announcement_date <= signal and receipt.pay_date >= receipt.record_date
                evidence_state, url = 'published_entry_cash_terms', receipt.issuer_source
            events.append({
                'date': day, 'security_id': issue, 'ticker': row.ticker,
                'joint_candidate': bool(row.joint_candidate),
                'flag_types': '|'.join(sorted(kinds)),
                'evidence_state': evidence_state, 'issuer_source': url,
                'archive_sha256': row.archive_sha256 if row.provider_symbol_matches else '',
            })

    frame = pd.DataFrame(events).sort_values(['date', 'security_id'])
    assert not frame.duplicated(['date', 'security_id']).any()
    supported = frame[frame.evidence_state.eq('published_entry_cash_terms')]
    assert set(zip(supported.security_id, supported.date, strict=True)) == set(dividend.index)
    pending = frame[frame.evidence_state.ne('published_entry_cash_terms')]
    payload = frame.to_csv(index=False, lineterminator='\n').encode()
    scope = lambda part: {
        'dated_issue_flags': len(part),
        'distinct_issues': int(part.security_id.nunique()),
        'by_flag_types': dict(sorted(Counter(part.flag_types).items())),
    }
    frozen = load_json(release.FREEZE)['reserved']
    assert frozen['admission'] is False and frozen['hypothesis_status'] == 'not_evaluated'
    report = {
        'protocol': plan,
        'dated_s02_issues': len(roster),
        'joint_next_mark_and_cfo_candidates': int(roster.joint_candidate.sum()),
        'joint_candidates_with_complete_provider_ohlcv': int(
            (roster.raw_holder_path_complete & roster.joint_candidate).sum()),
        'issue_changes_flagged_in_s02': int(roster.holder_ticker_cusip_change_observed_in_s02.sum()),
        'all_events': scope(frame),
        'all_open_rights': scope(pending),
        'joint_open_rights': scope(pending[pending.joint_candidate]),
        'entry_cash_terms_already_published': len(supported),
        'independent_execution_release': False,
        'main_hypothesis': frozen['hypothesis_status'],
        'archive_receipt_count': len(consulted),
        'archive_receipts_sha256': sha256(json.dumps(consulted).encode()).hexdigest(),
        'rights_csv_sha256': sha256(payload).hexdigest(),
        'inputs': list(map(file_info, (PROTOCOL, SIGNALS, EXECUTIONS, joint.ANCHORS, cfo.SOURCES,
            release.OUT / 'by_month.csv', release.FREEZE, settlement.DIVIDENDS, quotes.january.ACTIONS,
            *archive_sources, Path(quotes.__file__), Path(cfo.__file__)))),
        'code': file_info(Path(__file__)),
    }
    return report, payload


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    report, table = run()
    records, summary = OUT / 'rights.csv', OUT / 'verification.json'
    if args.check:
        assert records.read_bytes() == table
        assert load_json(summary) == report
    else:
        records.write_bytes(table)
        save_json(summary, report)
    print(report['all_open_rights']['dated_issue_flags'], report['joint_open_rights']['dated_issue_flags'],
          report['main_hypothesis'])


if __name__ == '__main__':
    main()
