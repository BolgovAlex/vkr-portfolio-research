"""Audit observed exchange closing prices separately from S09 trade-state gates."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date
from decimal import Decimal
import csv
import hashlib
import json
from pathlib import Path
import re

from research.algorithm_growth.round6.apa_identity import run as apa
from tools.data_foundation import sources_cta_summary as cta


HERE = Path(__file__).resolve().parent
ROOT = apa.ROOT
EXITS = ROOT / 'research/stages/s04/cash_continuity/exits/exit_execution.csv'
FINRA = EXITS.with_name('exit_finra_evidence.csv')
INDEX = ROOT / 'research/data_foundation/sources/cta_index_development.csv'
PROOF = HERE / 'cta_extracts.json'
RESULT = HERE / 'result.json'
GAP = 'off_roster_missing_trade_state'
NYSE = 'NYSE'


def candidates(gaps):
    selected = {}
    for row in apa.rows(EXITS):
        key = row['date'], row['security_id']
        if (key in gaps and row['quote_status'] == 'unresolved_price_basis'
                and row['nominal_close_candidate_usd'] == ''
                and row['identity_for_exit'] == 'True'
                and row['positive_regular_session_volume'] == 'True'
                and int(row['positive_finra_sources']) > 0
                and all(row[field] == 'False' for field in (
                    'blocks_close', 'cash_failure', 'basis_failure', 'sell_reference_supported'))):
            by_ticker = row['date'], row['source_symbol']
            assert by_ticker not in selected
            selected[by_ticker] = row
    volumes = Counter()
    for row in apa.rows(FINRA):
        by_ticker = row['date'], row['source_symbol']
        if by_ticker in selected and row['security_id'] == selected[by_ticker]['security_id']:
            assert int(row['total_volume']) > 0
            volumes[by_ticker] += 1
    assert volumes == {key: int(row['positive_finra_sources']) for key, row in selected.items()}
    return selected


def sha256(body):
    return hashlib.sha256(body).hexdigest()


def check_full_source(path, source):
    raw = path.read_bytes()
    assert len(raw) == source['bytes'] and sha256(raw) == source['sha256']
    lines = raw.decode('ascii').splitlines()
    assert lines[:2] == [source['banner'], source['header']]
    assert lines[-1].split() == ['total', str(len(lines) - 3)]
    return raw, lines


def nyse_rows(lines, header, tickers):
    positions = [header.index(name) for name in ('Symbol', 'instrumentType', 'partiId')]
    end = max(positions) + 1
    groups = {ticker: [] for ticker in tickers}
    for line in lines:
        fields = line.split(',', end)
        if len(fields) < end:
            continue
        ticker, instrument, market = (fields[i].strip() for i in positions)
        if ticker in groups and instrument == 'Equity' and market == NYSE:
            groups[ticker].append(line)
    return groups


def check_exchange_closes(selected, raw_dir=None):
    sources = json.loads(PROOF.read_text())
    index = {row['session']: row for row in apa.rows(INDEX)}
    accepted = []
    for day, source in sorted(sources.items()):
        listing = index[day]
        filename = listing['published_filename']
        assert source['url'] == cta.INDEX + filename
        assert source['bytes'] == int(listing['file_size_bytes'])
        assert re.fullmatch('[0-9a-f]{64}', source['sha256'])
        names = next(csv.reader([source['header']]))
        original, full_lines = check_full_source(raw_dir / filename, source) if raw_dir else (None, None)
        if original is not None:
            full_groups = nyse_rows(full_lines[2:-1], names, source['instruments'])
            full_outcomes, _, _, _ = cta.parse_summary(original, set(full_groups), date.fromisoformat(day))
            full_by_ticker = {row['source_symbol']: row for row in full_outcomes}
        for ticker, evidence in sorted(source['instruments'].items()):
            row = selected[day, ticker]
            assert row['latest_anchor_published_at_utc'][:10] <= row['signal_date'] < day
            raw = evidence['rows']
            assert raw and len(evidence['final_lines']) == 2
            assert all(2 < line < source['bytes'] for line in evidence['final_lines'])
            assert evidence['final_lines'] == sorted(set(evidence['final_lines']))
            observations = {'consolidated': {}, 'participant': {}}
            for entry in csv.reader(raw):
                fields = dict(zip(names, entry))
                kind = fields['Msg Cat/Type']
                assert fields['Symbol'].strip() == ticker and fields['instrumentType'] == 'Equity'
                assert fields['partiId'] == NYSE and fields['prevClosePriceDate'].strip('_ ') == ''
                if kind in ('ConsolidatedEODSummary', 'ConsEOD'):
                    assert fields['primaryListingMarketPartiId'] == NYSE
                    side = 'consolidated'
                else:
                    assert kind in ('ParticipantEODSummary', 'PartEOD')
                    side = 'participant'
                price = Decimal(fields['lastClosePrice'])
                assert price.is_finite() and price > 0 and int(fields['totalVolume']) > 0
                clock = fields['TransTime'].lstrip('_')
                assert clock >= '16:00'
                assert clock not in observations[side]
                observations[side][clock] = price
            assert len(observations['consolidated']) == len(observations['participant']) == 4
            prices = {price for messages in observations.values() for price in messages.values()}
            assert len(prices) == 1
            price = prices.pop()
            body = ('\n'.join((source['banner'], source['header'], *raw)) + '\n').encode('ascii')
            parsed, _, kept, schema = cta.parse_summary(body, {ticker}, date.fromisoformat(day))
            final = parsed[0]
            assert schema != 'legacy' and kept == len(raw) == 8
            assert final['cta_consolidated_price_iterations'] == 1
            assert final['cta_primary_listing_market'] == NYSE
            assert Decimal(final['cta_consolidated_close_raw']) == price
            assert Decimal(str(final['cta_primary_close_usd'])) == price
            assert sorted([final['cta_consolidated_source_line'], final['cta_primary_source_line']]) == [9, 10]
            if original is not None:
                complete = full_by_ticker[ticker]
                fields = ('cta_consolidated_source_line', 'cta_primary_source_line')
                assert [complete[name] for name in fields] == evidence['final_lines']
                assert {name: value for name, value in complete.items() if name not in fields} == {
                    name: value for name, value in final.items() if name not in fields}
                assert full_groups[ticker] == raw
                assert [full_lines[i - 1] for i in evidence['final_lines']] == raw[-2:]
            accepted.append({'date': day, 'security_id': row['security_id'], 'ticker': ticker,
                             'close_usd': format(price.normalize(), 'f'), 'cta_final_lines': evidence['final_lines'],
                             'regular_session_volume_sources': int(row['positive_finra_sources'])})
    return accepted


def state_gap_lower_bounds(windows, possible_replacements):
    """Credit a window for every replacement dated within it, even unused ones."""
    remaining = {}
    for window in windows:
        layer = window['layers']['continuity_and_cash']
        if layer['entry_support_complete']:
            available = sum(window['origin'] < day <= window['terminal'] for day, _ in possible_replacements)
            remaining[window['origin']] = max(0, layer['counts'][GAP] - available)
    return remaining


def audit(raw_dir=None):
    protocol, inputs = apa.disputed.coverage_inputs(include_receipts=True)
    inputs['valuation_paths'] = (*inputs['valuation_paths'], apa.MARKS)
    inputs['identity_path'] = (*inputs['identity_path'], apa.MOVES)
    baseline = apa.COVERAGE.run(ROOT, protocol, include_missing_trade_states=True, **inputs)
    counts = baseline['counts_by_layers']['continuity_and_cash']
    recorded = json.loads(apa.RESULT.read_text())['after_summary']
    assert json.loads(json.dumps(counts)) == recorded
    gaps = set(map(tuple, baseline['missing_off_roster_trade_states']))
    selected = candidates(gaps)
    candidate_keys = {(row['date'], row['security_id']) for row in selected.values()}
    accepted = check_exchange_closes(selected, raw_dir)
    verified_keys = {(row['date'], row['security_id']) for row in accepted}
    assert len(verified_keys) == len(accepted) and verified_keys <= candidate_keys <= gaps
    windows = baseline['windows']
    entry_states = {window['origin']: window['layers']['continuity_and_cash']['counts'][GAP]
                    for window in windows if window['layers']['continuity_and_cash']['entry_support_complete']}
    scenarios = {
        'with_observed_references_as_status': state_gap_lower_bounds(windows, verified_keys),
        'with_every_candidate_as_status': state_gap_lower_bounds(windows, candidate_keys),
    }
    return {
        'baseline_sha256': apa.digest(apa.RESULT),
        'source_sha256': {path.relative_to(ROOT).as_posix(): apa.digest(path) for path in (EXITS, FINRA, INDEX, PROOF)},
        'development_year_windows': len(windows),
        'entry_supported_windows': counts['entry_support_complete'],
        'strict_inventory_windows': counts['conservative_inventory_support_complete'],
        'unresolved_off_roster_trade_states': len(gaps),
        'candidates_with_regular_session_volume_and_no_original_price': len(selected),
        'candidate_sessions': len({day for day, _ in selected}),
        'observed_exchange_close_references': accepted,
        'remaining_state_keys_even_if_all_observed_references_resolve_status': len(gaps - verified_keys),
        'remaining_state_keys_even_if_every_candidate_resolves_status': len(gaps - candidate_keys),
        'entry_supported_window_state_gaps': entry_states,
        'entry_supported_window_state_gap_lower_bounds': scenarios,
        'window_upper_bound_if_all_hold_prices_and_rights_restored': {
            scenario: [origin for origin, gaps in bounds.items() if gaps == 0]
            for scenario, bounds in scenarios.items()
        },
        'status_or_broker_fill_rows_added': 0,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path)
    args = parser.parse_args()
    payload = json.dumps(audit(args.raw_dir), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
    else:
        print(payload, end='')


if __name__ == '__main__':
    main()
