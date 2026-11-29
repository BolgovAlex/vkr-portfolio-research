"""Extract custodian evidence for selected S01 corporate events from three KRS reports."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re

from research.algorithm_growth.round6.krs_custody.run import DATE, LEAD, NUMBER, TAIL
from research.completion.s01_monthly_paths.audit import csv_text

HERE = Path(__file__).resolve().parent
OLD_ROW = re.compile(LEAD.pattern.replace('CD|SW|SS', 'CD|SW|SNT'))
NEW_ROW = re.compile(rf'^\s*(CD|SW|SNT|S)\s{{2,}}({NUMBER})\s{{2,}}(.+?)\s{{2,}}'
                     rf'({DATE})\s{{2,}}({NUMBER})\s{{2,}}{NUMBER}\s{{2,}}({NUMBER})\s{{2,}}{NUMBER}\s*$')
NEW_ID = re.compile(r'^\s*([A-Z0-9]{9})\s{2,}')
NEW_BASE = re.compile(rf'({NUMBER})\s{{2,}}{NUMBER}\s{{2,}}({NUMBER})\s{{2,}}{NUMBER}\s*$')
NEW_REF = re.compile(r'^\s*(\d{8}[A-Z]\d{6})(?:\s+/\s+(\S+))?')
ACCOUNT = re.compile(r'^\s*(KR[A-Z0-9]+)\s+-\s+')
FAMILIES = {
    '2023-December.pdf': {('235851102', 'CD'): 'DHR_VLTO', ('92338C103', 'SW'): 'DHR_VLTO',
                          ('92338C103', 'SNT'): 'DHR_VLTO', ('487836108', 'CD'): 'K_KLG',
                          ('92942W107', 'SW'): 'K_KLG', ('92942W107', 'SNT'): 'K_KLG'},
    '2025-December.pdf': {('487836108', 'S'): 'KELLANOVA_CASH_MERGER'},
    '2026-March.pdf': {('20030N101', 'CD'): 'CMCSA_VSNT', ('925283103', 'SW'): 'CMCSA_VSNT',
                        ('925283103', 'SNT'): 'CMCSA_VSNT'},
}


def iso(value):
    return datetime.strptime(value, '%m/%d/%Y').date().isoformat() if value else ''


def old_rows(lines, families):
    for n, line in enumerate(lines, 1):
        part = OLD_ROW.match(line)
        if not part:
            continue
        account, code, issue, body = part.groups()
        family = families.get((issue, code))
        if family:
            detail = TAIL.fullmatch(body)
            if not detail:
                raise ValueError(f'Unparsed selected legacy row {n}')
            row = detail.groupdict()
            yield n, family, account, code, issue, row['shares'], row['trade_date'], (
                row['contract_settle_date']), row['reported_date'], row['base_price'], row['base_amount'], ''


def new_rows(lines, families):
    account = next((m[1] for line in lines[:12] if (m := ACCOUNT.match(line))), None)
    for i, line in enumerate(lines[:-2]):
        part = NEW_ROW.match(line)
        if not part:
            continue
        code, quantity, _, trade, local_price, local_amount = part.groups()
        raw = NEW_ID.match(lines[i + 1])
        if not raw or (raw[1], code) not in families:
            continue
        issue = raw[1]
        settle = re.search(DATE, lines[i + 1])
        reported = re.search(DATE, lines[i + 2])
        reference = NEW_REF.match(lines[i + 2])
        base_values = NEW_BASE.search(lines[i + 1])
        if not (account and reference and reported and base_values):
            raise ValueError(f'Missing selected custody row fields at line {i + 1}')
        price, amount = base_values.groups()
        if (price, amount) != (local_price, local_amount):
            raise ValueError(f'Expected equal local and base values at line {i + 1}')
        yield i + 1, families[issue, code], account, code, issue, quantity, trade, (
            settle[0] if settle else ''), reported[0], price, amount, reference[1]


def extract(raw, receipts):
    from pypdf import PdfReader

    for receipt in receipts:
        report = receipt['name']
        body = (raw / report).read_bytes()
        if len(body) != receipt['bytes'] or sha256(body).hexdigest() != receipt['sha256']:
            raise ValueError(f'Unexpected bytes: {report}')
        document = PdfReader(BytesIO(body))
        if len(document.pages) != receipt['pages']:
            raise ValueError(f'Unexpected page count: {report}')
        read = old_rows if report.startswith('2023-') else new_rows
        for page, sheet in enumerate(document.pages, 1):
            lines = sheet.extract_text(extraction_mode='layout').splitlines()
            for n, family, account, code, issue, qty, trade, settle, reported, price, cash, ref in read(
                lines, FAMILIES[report],
            ):
                yield dict(report=report, page=page, line=n, event=family, account=account, code=code,
                           security_id=issue, shares=qty.replace(',', ''), trade_date=iso(trade),
                           contract_settle_date=iso(settle), reported_date=iso(reported),
                           base_price=price.replace(',', ''), base_amount=cash.replace(',', ''), reference=ref)


def result(rows):
    counts = Counter((r['event'], r['code']) for r in rows)
    cash_lieu = [r for r in rows if r['code'] == 'CD']
    if any(r['contract_settle_date'] or Decimal(r['shares']) or Decimal(r['base_price']) for r in cash_lieu):
        raise ValueError('Unexpected cash-in-lieu row quantities or dates')
    merger = [r for r in rows if r['event'] == 'KELLANOVA_CASH_MERGER']
    if any(r['trade_date'] != '2025-12-11' or r['contract_settle_date'] != '2025-12-11'
           or r['reported_date'] != '2025-12-11' or Decimal(r['base_price']) != Decimal('83.50')
           or -Decimal(r['shares']) * Decimal(r['base_price']) != Decimal(r['base_amount']) for r in merger):
        raise ValueError('Kellanova statement entries differ from the published fixed merger consideration')
    net_shares = defaultdict(lambda: defaultdict(Decimal))
    for row in rows:
        if row['code'] in {'SNT', 'SW'}:
            net_shares[row['event']][row['account']] += Decimal(row['shares'])
    return {
        'scope': 'selected custodian account records, no strategy cash or trade postings',
        'sum_distributions_and_fraction_adjustments_by_account': {
            event: {account: str(shares) for account, shares in sorted(accounts.items())}
            for event, accounts in sorted(net_shares.items())
        },
        'row_counts': {event + ':' + code: count for (event, code), count in sorted(counts.items())},
        'cash_in_lieu_rows_without_contract_settle_date': len(cash_lieu),
        'cash_in_lieu_by_event': {event: sorted(r['base_amount'] for r in cash_lieu if r['event'] == event)
                                  for event in sorted({r['event'] for r in cash_lieu})},
        'kellanova_cash_merger_total_usd': str(sum(Decimal(r['base_amount']) for r in merger)),
    }


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('--raw', type=Path)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = cli.parse_args()
    table = HERE / 'transactions.csv'
    evidence = HERE / 'evidence.json'
    if args.raw:
        rows = list(extract(args.raw, json.loads((HERE / 'sources.json').read_text())))
        contents = csv_text(rows)
    else:
        if args.write:
            cli.error('--write requires --raw')
        contents = table.read_text()
        with table.open() as stream:
            rows = list(csv.DictReader(stream))
    summary = result(rows)
    if args.check:
        if contents != table.read_text() or summary != json.loads(evidence.read_text()):
            raise SystemExit('S01 KRS statements changed')
    else:
        table.write_text(contents)
        evidence.write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
