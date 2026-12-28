"""Сверить номинальные биржевые отметки вокруг корпоративных событий 2026 года."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal
from hashlib import file_digest
import json
from pathlib import Path

from tools.data_foundation.sources_cta_summary import parse_summary


HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / 'nasdaq_historical/result.json'
PERCENT = Decimal(100)
PRECISION = Decimal('0.000001')


def verify(path, receipt):
    with path.open('rb') as stream:
        digest = file_digest(stream, 'sha256').hexdigest()
    if path.stat().st_size != receipt['bytes'] or digest != receipt['sha256']:
        raise ValueError(f'Отличается файл {path.name}')


def marks(raw, receipts, name, day, tickers):
    path = raw / name
    verify(path, receipts[name])
    data = path.read_bytes()
    data = data.replace(b'\nFractionalConsolidatedEODSummary,', b'\nConsolidatedEODSummary,')
    data = data.replace(b'\nFractionalParticipantEODSummary,', b'\nParticipantEODSummary,')
    quotes, _, _, _ = parse_summary(data, set(tickers), date.fromisoformat(day))
    output = {}
    for row in quotes:
        symbol = row['source_symbol']
        primary, consolidated = row['cta_primary_close_usd'], row['cta_consolidated_close_usd']
        if row['cta_primary_listing_market'] != 'NYSE' or primary is None or primary <= 0 or primary != consolidated:
            raise ValueError(f'Нет согласованной номинальной цены NYSE {day} {symbol}')
        output[symbol] = {'date': day, 'symbol': symbol, 'file': name, 'primary_usd': str(Decimal(str(primary))),
                          'cta_consolidated_line': row['cta_consolidated_source_line'],
                          'cta_nyse_participant_line': row['cta_primary_source_line']}
    return output


def percent(start, finish):
    return str(((finish / start - 1) * PERCENT).quantize(PRECISION))


def warrant_marks(raw, cta, event, prior):
    before = marks(raw, cta, 'CTA.Summary.EODSUM.20261013.csv', '2026-10-13', ['SKYD', 'SKYD.WSw'])
    after = marks(raw, cta, 'CTA.Summary.EODSUM.20261014.csv', '2026-10-14', ['SKYD', 'SKYD.WS'])
    close = Decimal(before['SKYD']['primary_usd'])
    venue_adjustment = Decimal(event['nyse_disclosed_adjustment_usd'])
    if close != Decimal(str(prior['skyd_cta_before_warrant_ex_date']['close_usd'])):
        raise ValueError('Не совпало закрытие SKYD предыдущей сверки')
    return {'before': before, 'ex_date': after, 'primary_cta_prior_after_disclosed_adjustment_usd': str(close - venue_adjustment),
            'disclosed_nyse_adjustment_usd': str(venue_adjustment),
            'nasdaq_prior_usd': str(prior['scale_cases']['SKYD']['nasdaq_close_before_event']),
            'stock_only_change_pct': percent(close, Decimal(after['SKYD']['primary_usd'])),
            'common_right_for_all_holders': False, 'issuer_urls': event['issuer_urls']}


def corteva_basis(example):
    corteva = Decimal(example['corteva_average_high_low_usd'])
    vylor = Decimal(example['vylor_average_high_low_usd'])
    percentages = [str((value / (corteva + vylor) * PERCENT).quantize(Decimal('0.00001'))) for value in (corteva, vylor)]
    if percentages != [example['published_corteva_basis_pct'], example['published_vylor_basis_pct']]:
        raise ValueError('Не совпало распределение налоговой базы из Form 8937')
    return example


def audit(raw):
    manifest = json.loads((HERE / 'sources.json').read_bytes())
    verify(PREVIOUS, manifest['previous'])
    prior = json.loads(PREVIOUS.read_bytes())
    previous = prior['scale_cases']
    for receipt in manifest['issuer_files']:
        verify(raw / receipt['file'], receipt)
    results = {}
    for parent, event in manifest['events'].items():
        pre, post = event['previous_session'], event['ex_session']
        if (pre, post) != (previous[parent]['last_session_before_event'], previous[parent]['event_effective_date']):
            raise ValueError(f'Изменены даты предыдущей проверки {parent}')
        child = event['distributed_symbol']
        ratio = Decimal(event['distributed_shares_per_parent'])
        before = marks(raw, manifest['cta_files'], f"CTA.Summary.EODSUM.{pre.replace('-', '')}.csv", pre, [parent])[parent]
        after = marks(raw, manifest['cta_files'], f"CTA.Summary.EODSUM.{post.replace('-', '')}.csv", post, [parent, child])
        start = Decimal(before['primary_usd'])
        parent_close = Decimal(after[parent]['primary_usd'])
        right_mark = Decimal(after[child]['primary_usd']) * ratio
        total = parent_close + right_mark
        vendor_nasdaq = Decimal(str(previous[parent]['nasdaq_close_before_event']))
        vendor_yahoo = Decimal(str(previous[parent]['yahoo_close_before_event']))
        results[parent] = {'before': before, 'parent_ex': after[parent], 'distributed_ex': after[child],
                           'distributed_per_parent': str(ratio), 'distributed_right_mark_usd_per_parent': str(right_mark),
                           'gross_mark_usd_per_parent': str(total), 'price_only_change_pct': percent(start, parent_close),
                           'gross_mark_change_pct': percent(start, total), 'before_nasdaq_usd': str(vendor_nasdaq),
                           'before_yahoo_usd': str(vendor_yahoo), 'nasdaq_vs_cta_before_pct': percent(start, vendor_nasdaq),
                           'yahoo_vs_cta_before_pct': percent(start, vendor_yahoo),
                           'issuer_urls': event['issuer_urls'],
                           'integer_parent_lot_can_create_fractional_cash_entitlement': ratio != ratio.to_integral_value()}
    return {'event_keys': [*results, 'SKYD'], 'nominal_prices_source': 'CTA and NYSE participant agree',
            'mode': 'gross_mark_of_parent_and_distributed_rights_per_parent_share',
            'pre_signal_availability_proven': False, 'strict_admission_change': 0, 'observed_account_cash': False,
            'original_vendor_scale_use': 'comparison_only', 'events': results,
            'corteva_issuer_basis_example': corteva_basis(manifest['corteva_basis_example']),
            'skyd_nonuniform_entitlement': warrant_marks(raw, manifest['cta_files'], manifest['warrant_event'], prior)}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = audit(args.raw)
    rendered = json.dumps(result, indent=2, ensure_ascii=False) + '\n'
    destination = HERE / 'result.json'
    if args.check:
        if destination.read_text() != rendered:
            raise ValueError('Не совпал итог сверки CTA')
    else:
        destination.write_text(rendered)
    print({name: (row['price_only_change_pct'], row['gross_mark_change_pct'])
           for name, row in result['events'].items()})


if __name__ == '__main__':
    main()
