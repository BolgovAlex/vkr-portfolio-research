"""Release separate NYSE market evidence for the DTE and IP distribution sessions."""

import argparse
import csv
from datetime import date, datetime
from decimal import Decimal
import gzip
from hashlib import file_digest, sha256
import json
from pathlib import Path

import pandas as pd

from tools.data_foundation import s04_close_replay as s04
from tools.data_foundation.sources_cta_summary import parse_summary


HERE = Path(__file__).resolve().parent
ROOT = s04.ROOT
EVIDENCE = HERE / 'evidence.json'
TRANSFER = HERE.parent / 'transfer_inputs_2021/result.json'
VOLUME_SOURCES = s04.VOLUME.with_name('volume_luld_run.json')


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def load_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def whole_shares(raw):
    value = Decimal(raw)
    if not value.is_finite() or value <= 0 or value != value.to_integral_value():
        raise ValueError(f'Некорректный дневной объем {raw}')
    return int(value)


def cta_evidence(symbol, case, raw_dir):
    day = date.fromisoformat(case['session'])
    stamp = day.strftime('%Y%m%d')
    receipt = load_json(ROOT / case['cta_receipt'])[stamp]
    records = list(receipt['rows'])
    if 'additional_cta_nyse_participant' in case:
        records.append(case['additional_cta_nyse_participant'])
    chosen = {}
    for row in records:
        source, = csv.DictReader([receipt['header'], row['raw']])
        if source['Symbol'] != symbol or source['partiId'] != 'NYSE':
            continue
        message = source['Msg Cat/Type']
        if (message in chosen or source['instrumentType'] != 'Equity'
                or source['prevClosePriceDate'].strip('_ ') or Decimal(source['lastClosePrice']) <= 0):
            raise ValueError(f'{stamp} {symbol}: неоднозначная или устаревшая цена CTA')
        chosen[message] = (row, source)
    primary_row, primary = chosen['ParticipantEODSummary']
    consol_row, consolidated = chosen['ConsolidatedEODSummary']
    price = Decimal(primary['lastClosePrice'])
    primary_volume = whole_shares(primary['totalVolume'])
    consolidated_volume = whole_shares(consolidated['totalVolume'])
    if (consolidated['primaryListingMarketPartiId'] != 'NYSE' or price != Decimal(consolidated['lastClosePrice'])
            or primary_volume > consolidated_volume):
        raise ValueError(f'{stamp} {symbol}: расходятся данные основной площадки и сводной ленты')
    if raw_dir is not None:
        filename = f'CTA.Summary.EODSUM.{stamp}.csv'
        body = (raw_dir / filename).read_bytes()
        if sha256(body).hexdigest() != receipt['sha256']:
            raise ValueError(f'{filename}: SHA-256 не совпал')
        lines = body.splitlines()
        extracted, _, _, _ = parse_summary(body, {symbol}, day)
        parsed, = extracted
        if (parsed['cta_primary_source_line'] != primary_row['line']
                or parsed['cta_consolidated_source_line'] != consol_row['line']
                or lines[primary_row['line'] - 1].decode('ascii') != primary_row['raw']
                or lines[consol_row['line'] - 1].decode('ascii') != consol_row['raw']):
            raise ValueError(f'{filename}: финальные строки CTA расходятся с выписками')
    return {'price_class': 'regular_way_ex_distribution_close', 'primary_market': 'NYSE',
            'regular_way_close_usd': f'{price:.2f}', 'nyse_daily_volume_shares': primary_volume,
            'consolidated_daily_volume_shares': consolidated_volume,
            'cta': {'receipt': case['cta_receipt'], 'url': receipt['url'], 'sha256': receipt['sha256'],
                    'header': receipt['header'], 'nyse_participant': primary_row, 'consolidated': consol_row}}


def source_tables(cases):
    days = {case['session'] for case in cases.values()}
    with s04.SESSIONS.open(encoding='utf-8', newline='') as stream:
        sessions = {row['session_date']: row for row in csv.DictReader(stream) if row['session_date'] in days}
    keys = {(case['session'], case['security_id']) for case in cases.values()}
    with gzip.open(s04.VOLUME, 'rt', encoding='utf-8', newline='') as stream:
        matched = [row for row in csv.DictReader(stream) if (row['day'], row['security_id']) in keys]
    if len(matched) != len(keys):
        raise ValueError('Ожидалось по одной строке дневного объема на ключ')
    matches = {(row['day'], row['security_id']): row for row in matched}
    source_receipts = {row['name']: row for row in load_json(VOLUME_SOURCES)['source_receipts']}
    return sessions, matches, source_receipts


def calculate(raw_dir=None):
    cases = load_json(EVIDENCE)
    transfer = load_json(TRANSFER)['signals']
    marks, actions, signals, closes, settlement, _, halts, trade_keys, _, inputs = s04.load_inputs(False)
    if trade_keys is None:
        raise ValueError('Отсутствует проверка дневного объема S04')
    sessions, matches, source_receipts = source_tables(cases)
    rows = {}
    for symbol, case in cases.items():
        signal = date.fromisoformat(case['signal_date'])
        day, issue = date.fromisoformat(case['session']), case['security_id']
        key = day, issue
        reference = transfer[str(signal)]
        gaps = reference['coverage']['gaps']
        if (reference['execution'] != str(day) or issue not in gaps['positive_nominal_close']
                or issue not in gaps['without_event_conflict'] or key not in trade_keys or key in halts):
            raise ValueError(f'{key}: исходный пробел расходится с прежней квитанцией')
        parent = signals[signal].loc[lambda frame: frame.security_id.eq(issue)]
        prior, = parent.itertuples(index=False)
        mark = marks.loc[pd.Timestamp(day), issue]
        action = actions[day][issue]
        if (prior.source_symbol != symbol or prior.next_scheduled_session.date() != day
                or not pd.isna(mark.nominal_close_candidate_usd) or not mark.basis_failure or not action.basis_failure):
            raise ValueError(f'{key}: номинальная цена, базис или идентичность отличаются от архива S04')
        market = cta_evidence(symbol, case, raw_dir)
        volume = matches[str(day), issue]
        if (volume['signal_date'] != str(signal) or volume['source_symbol'] != symbol or volume['nyse_market'] != 'N'
                or whole_shares(volume['nyse_total_volume']) != market['nyse_daily_volume_shares']):
            raise ValueError(f'{key}: сходная строка NYSEshvol расходится с CTA')
        stamp = day.strftime('%Y%m%d')
        market.update(finra_cnms_daily_volume_shares=whole_shares(volume['finra_cnms_total_volume']),
                      daily_volume_s04_row=volume, daily_volume_sources={
                          'nyse': source_receipts[f'nyse_{stamp}'],
                          'finra_cnms': source_receipts[f'finra_cnms_{stamp}']},
                      closing_auction_volume_shares=None)
        distribution = case['distribution']
        opening = datetime.fromisoformat(sessions[str(day)]['open_at_utc'])
        if not prior.signal_at_utc < datetime.fromisoformat(distribution['effective_at_et']) < opening < closes[day]:
            raise ValueError(f'{key}: хронология сигнала, выделения и регулярной сессии расходится')
        rows.setdefault(str(day), {})[issue] = {
            'ticker': symbol, 'security_id': issue, 'market': market,
            'regular_session_open_utc': opening.isoformat(), 'regular_session_close_utc': closes[day].isoformat(),
            'prior_signal': {'date': str(signal), 'available_at_utc': prior.signal_at_utc.isoformat(),
                             'price_class': 'cum_distribution_reference',
                             'close_usd': f'{Decimal(str(prior.close_nominal_candidate_usd)):.2f}'},
            'distribution': distribution | {
                'entitlement_basis': 'previous_position_with_distribution_entitlement',
                'parent_shares_after_distribution_per_parent': 1,
                'cash_in_lieu': {'method': 'agent_aggregated_sale_net_of_costs_and_withholding',
                                 'confirmed_unit_price_usd': None, 'confirmed_payment_date': None}},
            'frozen_input_status': {'nominal_close_candidate_usd': None, 'quote_status': mark.quote_status,
                                    'basis_failure': bool(action.basis_failure), 'event_status': action.event_status,
                                    'positive_day_trade_evidence': True, 'known_close_halt': False,
                                    'model_settlement_date': str(settlement[day])},
        }
    baseline = {'passed': sum(row['coverage']['all_conditions'] for row in transfer.values()),
                'total': sum(row['eligible_ids'] for row in transfer.values())}
    if baseline != {'passed': 4029, 'total': 4031}:
        raise ValueError('Сдвинулась зафиксированная совместная приемка широкой базы')
    paths = {*inputs, EVIDENCE, TRANSFER, VOLUME_SOURCES, Path(s04.__file__), Path(__file__),
             *(ROOT / case['cta_receipt'] for case in cases.values())}
    return {'rows': rows, 'market_evidence_counts': {'requested': len(cases),
                                                   'price_and_daily_volume': sum(map(len, rows.values()))},
            'frozen_joint_admission': baseline, 'consumer_contract': 'market_inputs_only_requires_entitlement_and_order_basis',
            'input_sha256': {str(path.relative_to(ROOT)): digest(path) for path in sorted(paths)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cta-dir', type=Path, help='Directory with the two original CTA daily files')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    content = json.dumps(calculate(args.cta_dir), ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Рыночные входы DTE и IP расходятся с result.json\n')
        print('Сверены 2 из 2 цен, дневные объемы, права и исходный статус S04')
    else:
        args.output.write_text(content, encoding='utf-8')


if __name__ == '__main__':
    main()
