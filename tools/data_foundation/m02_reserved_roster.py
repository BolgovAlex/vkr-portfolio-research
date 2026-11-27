"""Поименное покрытие условных входов М02 на заданную дату сигнала."""

from io import StringIO
import json

import pandas as pd

from tools.data_foundation import m02_reserved_cfo_crosscheck as cfo
from tools.data_foundation import m02_reserved_join as joint
from tools.data_foundation import m02_reserved_quotes as quotes


def coverage(signal):
    query = [('signal_date', '==', signal)]
    key = 'security_id'
    signals = pd.read_parquet(
        quotes.OUT / 'signal_coverage.parquet',
        columns=[key, 'ticker', 'provider_ticker', 'provider_symbol_matches', 'archive_sha256'],
        filters=query,
    )
    executions = pd.read_parquet(
        quotes.OUT / 'execution_coverage.parquet',
        columns=[key, 'next_scheduled_session', 'holder_exit_session', 'raw_holder_path_complete',
                 'holder_provider_or_known_event_days', 'holder_ticker_cusip_change_observed_in_s02',
                 'strict_ledger_available'],
        filters=query,
    )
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
    records = [*json.loads(january.FUTURE.read_text()),
               *(json.loads(line) for line in january.RETRY.read_text().splitlines() if line)]
    return {record['ticker']: record for record in records if record['status'] == 'downloaded'}
