"""Match nominal October cash terms without inferring fills or opening new signal keys."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
from zoneinfo import ZoneInfo

import pandas as pd

from tools.s09 import m06_october_rights as inventory
from tools.stage_close.s03 import file_info, load_json, save_json


OUT = inventory.OUT
SOURCES = OUT / 'issuer_cash_terms.csv'
EVENTS = OUT / 'rights.csv'
PRICES = inventory.quotes.january.PRICES / 'raw'
KEY = ['ticker', 'ex_date']


def iso(value):
    return datetime.strptime(value, '%m/%d/%Y').date().isoformat()


def nasdaq_term(path, ex_date):
    if not path.exists():
        return None
    payload = load_json(path)
    data = payload.get('data') or {}
    rows = ((data.get('dividends') or {}).get('rows')) or []
    entries = [row for row in rows if row.get('exOrEffDate') and iso(row['exOrEffDate']) == ex_date]
    if not entries:
        return None
    row, = entries
    assert row['currency'] == 'USD' and row['type'] == 'Cash'
    return {
        'announcement_date': iso(row['declarationDate']),
        'record_date': iso(row['recordDate']),
        'pay_date': iso(row['paymentDate']),
        'cash_usd': str(Decimal(row['amount'].removeprefix('$'))),
    }


def provider_amount(path, ticker, ex_date, expected_hash):
    raw = path.read_bytes()
    assert sha256(raw).hexdigest() == expected_hash
    source, = json.loads(raw, parse_float=Decimal)['chart']['result']
    meta = source['meta']
    assert meta['symbol'] == ticker or meta['symbol'].replace('-', '.') == ticker
    assert meta['currency'] == 'USD'
    timezone = ZoneInfo(meta['exchangeTimezoneName'])
    event, = [row for row in source['events']['dividends'].values()
              if datetime.fromtimestamp(row['date'], timezone).date().isoformat() == ex_date]
    return Decimal(event['amount'])


def build():
    flags = pd.read_csv(EVENTS, dtype=str).rename(columns={'date': 'ex_date'})
    issuer = pd.read_csv(SOURCES, dtype=str).set_index(KEY, verify_integrity=True)
    known = pd.read_csv(inventory.settlement.DIVIDENDS, dtype=str).set_index(KEY, verify_integrity=True)
    calendar = pd.read_csv(inventory.settlement.OUT / 'trade_dates.csv', dtype=str).set_index(
        'trade_date', verify_integrity=True)
    assert issuer.index.difference(flags.set_index(KEY).index).empty
    assert issuer.index.intersection(known.index).empty
    records, _ = inventory.archive_records()
    paths = [SOURCES, EVENTS, inventory.settlement.DIVIDENDS, inventory.settlement.OUT / 'trade_dates.csv']
    result = []
    for flag in flags.itertuples(index=False):
        assert flag.flag_types == 'dividends'
        ex_date, ticker = flag.ex_date, flag.ticker
        key = ticker, ex_date
        path = PRICES / f'nasdaq_div_{ticker}.json'
        exchange = nasdaq_term(path, ex_date)
        if exchange:
            paths.append(path)
        chart = PRICES / PureWindowsPath(records[ticker]['file']).name
        archive = provider_amount(chart, ticker, ex_date, flag.archive_sha256)
        terms = None
        if key in known.index:
            terms = known.loc[key]
            assert terms.security_id == flag.security_id
            status = 'published_entry_cash_terms'
        elif key in issuer.index:
            terms = issuer.loc[key]
            status = 'issuer_and_archive_ex_date'
            if exchange:
                assert all(terms[term] == exchange[term] for term in ('record_date', 'pay_date'))
                assert Decimal(terms.cash_usd) == Decimal(exchange['cash_usd'])
        elif exchange and Decimal(exchange['cash_usd']) == archive:
            terms = exchange
            status = 'nasdaq_and_provider_agree'
        else:
            status = 'needs_issuer_or_exchange_terms'

        values = dict.fromkeys(['announcement_date', 'record_date', 'pay_date', 'cash_usd'], '')
        source = ''
        reconciliation = ''
        if terms is not None:
            values = {field: terms[field] for field in values}
            assert date.fromisoformat(values['announcement_date']) < date.fromisoformat(ex_date)
            assert ex_date <= values['record_date'] <= values['pay_date']
            amount = Decimal(values['cash_usd'])
            assert amount > 0
            source = terms.get('issuer_source', f'https://www.nasdaq.com/market-activity/stocks/{ticker.lower()}/dividend-history')
            reconciliation = 'nominal_equals_provider' if amount == archive else 'issuer_nominal_differs_from_provider'
            assert reconciliation == 'nominal_equals_provider' or key in issuer.index
        result.append({
            'ex_date': ex_date, 'security_id': flag.security_id, 'ticker': ticker,
            'joint_candidate': flag.joint_candidate == 'True', 'status': status, **values,
            'provider_archive_usd': str(archive), 'nominal_reconciliation': reconciliation,
            'standard_ex_date_purchase_settlement': calendar.at[ex_date, 'candidate_settlement_date'],
            'source_url': source,
            'nasdaq_announcement_date': exchange['announcement_date'] if exchange else '',
            'nasdaq_snapshot': path.relative_to(inventory.ROOT).as_posix() if exchange else '',
        })

    counts = Counter(row['status'] for row in result)
    joint = Counter(row['status'] for row in result if row['joint_candidate'])
    csv = pd.DataFrame(result).to_csv(index=False, lineterminator='\n').encode()
    return {
        'scope': 'Cash terms only, using condition flags and dated identities of the registered October pilot.',
        'flags': len(result),
        'status_counts': dict(sorted(counts.items())),
        'joint_candidate_status_counts': dict(sorted(joint.items())),
        'nominal_differences': {row['ticker']: [row['provider_archive_usd'], row['cash_usd']] for row in result
                                if row['nominal_reconciliation'] == 'issuer_nominal_differs_from_provider'},
        'strict_months_admitted': 0,
        'cash_terms_csv_sha256': sha256(csv).hexdigest(),
        'inputs': list(map(file_info, [*dict.fromkeys(paths), Path(__file__)])),
    }, csv


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    summary, table = build()
    records, report = OUT / 'cash_terms.csv', OUT / 'cash_terms_verification.json'
    if args.check:
        assert load_json(report) == summary
        assert records.read_bytes() == table
    else:
        save_json(report, summary)
        records.write_bytes(table)
    print(summary['status_counts'], summary['joint_candidate_status_counts'])


if __name__ == '__main__':
    main()
