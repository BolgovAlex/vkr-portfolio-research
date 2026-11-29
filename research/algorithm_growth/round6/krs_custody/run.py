"""Reproduce the dated KRS transaction extract and the conditional RJF ledger case."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import re

from integration import corporate_events_i1 as ledger
from tools.s04_final.terminal import FractionRounding, TerminalFractionValuation, TerminalLedger

HERE = Path(__file__).resolve().parent
FIELDS = ('report', 'page', 'line', 'account', 'code', 'security_id', 'shares', 'description',
          'reported_date', 'trade_date', 'contract_settle_date', 'base_price', 'base_amount')
PARENTS = {'MRK': '58933Y105', 'DTE': '233331107', 'RJF': '754730109', 'IBM': '459200101',
           'IP': '460146103', 'O': '756109104'}
CHILDREN = {'MRK': '68622V106', 'DTE': '23345M107', 'IBM': '50155Q100',
            'IP': '871332102', 'O': '68629Y103'}
DATE = r'\d{1,2}/\d{1,2}/\d{4}'
NUMBER = r'-?\d[\d,]*\.\d+'
LEAD = re.compile(r'^\s*(?P<account>KR[A-Z0-9]+)\s{2,}.*?\s{2,}'
                  r'(?P<code>CD|SW|SS)\s{2,}(?P<security_id>[A-Z0-9]{9})\s{2,}(?P<body>.+)$')
TAIL = re.compile(
    rf'(?P<shares>{NUMBER})\s+(?P<description>.+?)\s{{2,}}'
    rf'(?P<reported_date>{DATE})\s{{2,}}(?P<trade_date>{DATE})\s{{2,}}'
    rf'(?:(?P<contract_settle_date>{DATE})\s{{2,}})?'
    rf'(?P<base_price>{NUMBER})\s{{2,}}{NUMBER}\s{{2,}}(?P<base_amount>{NUMBER})\s{{2,}}{NUMBER}\s*$'
)


def from_pdfs(directory, reports):
    from pypdf import PdfReader

    for report in reports:
        name = report['name']
        raw = (directory / name).read_bytes()
        if len(raw) != report['bytes'] or sha256(raw).hexdigest() != report['sha256']:
            raise ValueError(f'Unexpected PDF bytes for {name}')
        document = PdfReader(BytesIO(raw))
        if len(document.pages) != report['pages']:
            raise ValueError(f'Unexpected page count for {name}')
        for page, sheet in enumerate(document.pages, 1):
            layout = sheet.extract_text(extraction_mode='layout')
            for line, content in enumerate(layout.splitlines(), 1):
                part = LEAD.match(content)
                if not part:
                    continue
                account, code, security_id, body = part.groups()
                relevant = (
                    (code == 'CD' and security_id in PARENTS.values() and 'Cash in Lieu' in body)
                    or (code == 'SW' and security_id in CHILDREN.values() and body.startswith('-'))
                    or (code == 'SS' and security_id == PARENTS['RJF'])
                )
                if not relevant:
                    continue
                detail = TAIL.fullmatch(body)
                if not detail:
                    raise ValueError(f'Unparsed selected row in {name}:{page}:{line}')
                row = detail.groupdict()
                for field in ('reported_date', 'trade_date', 'contract_settle_date'):
                    row[field] = datetime.strptime(row[field], '%m/%d/%Y').date().isoformat() if row[field] else ''
                for field in ('shares', 'base_price', 'base_amount'):
                    row[field] = row[field].replace(',', '')
                yield dict(report=name, page=str(page), line=str(line), account=account,
                           code=code, security_id=security_id, **row)


def csv_text(rows):
    output = StringIO()
    writer = csv.DictWriter(output, FIELDS, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def matched_account_rates(rows, ticker):
    cash = [row for row in rows if row['code'] == 'CD' and row['security_id'] == PARENTS[ticker]]
    shares = [row for row in rows if row['code'] == 'SW' and row['security_id'] == CHILDREN[ticker]]
    if (len({row['account'] for row in cash}) != len(cash)
            or len({row['account'] for row in shares}) != len(shares)):
        raise ValueError(f'No unique account match for {ticker}')
    amounts = {row['account']: Decimal(row['base_amount']) for row in cash}
    fractions = {row['account']: -Decimal(row['shares']) for row in shares}
    if amounts.keys() != fractions.keys():
        raise ValueError(f'Different accounts in corresponding records for {ticker}')
    return {account: f'{amount / fractions[account]:.2f}' for account, amount in amounts.items()}


def rjf_marks(spec):
    security_id = 'CUSIP.' + spec['cusip']
    with (HERE / spec['post_split_close_path']).open() as file:
        mark, = (row for row in csv.DictReader(file)
                 if (row['date'], row['security_id']) == (spec['ex_date'], security_id))
    if mark['scope'] != 'valuation_only' or mark['execution_allowed'] != 'False':
        raise ValueError('RJF is a valuation observation')
    return Decimal(mark['nominal_close_usd'])


def rjf_ledger_case(spec, close, quantity, price_fraction):
    issue = 'CUSIP.' + spec['cusip']
    ex = date.fromisoformat(spec['ex_date'])
    ratio = Decimal(spec['ratio'])
    name = 'rjf-fraction'
    case = TerminalLedger([ledger.Instrument(issue, 'RJF')], cash=0, positions={issue: quantity})
    evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC,
                               'Retrospective case on a hypothetical lot with published RJF terms')
    split = ledger.Moment(ex, ledger.Phase.BEFORE_OPEN)
    case.apply(ledger.Split(event_id='rjf-split', when=split, evidence=evidence,
                            instrument_id=issue, ratio=ratio, trading_effective_date=ex,
                            fraction_claim_id=name))
    if price_fraction:
        case.apply(TerminalFractionValuation(
            event_id='rjf-conditional-value', when=ledger.Moment(ex, ledger.Phase.BEFORE_OPEN, 1),
            evidence=evidence, claim_id=name, cash_per_share=Decimal(spec['pre_split_reference_usd']) / ratio,
            rounding=FractionRounding.NEAREST_CENT,
        ))
    at_close = ledger.Moment(ex, ledger.Phase.CLOSE)
    case.apply(ledger.SetMark(event_id='rjf-ex-close', when=at_close, evidence=evidence, instrument_id=issue,
                              price=ledger.Price(close, ledger.PriceBasis.NOMINAL, evidence,
                                                 observed_at=at_close)))
    value = case.valuation(allow_incomplete=True)
    state = case.state
    claim = state.receivables.get(name)
    payment_error = None
    if claim:
        try:
            case.apply(ledger.PayClaim(event_id='unproved-payment', when=ledger.Moment(
                date(2021, 10, 1), ledger.Phase.PAYMENT), evidence=evidence, claim_id=name))
        except (ledger.PaymentNotDue, ledger.UnknownClaimAmount) as exc:
            payment_error = type(exc).__name__
        else:
            raise ValueError('No confirmed payment date for this hypothetical holder')
        if case.state != state:
            raise ValueError('Rejected payment changed the account')
    return {
        'old_shares': quantity, 'position': str(state.positions[issue]), 'saleable': str(state.sellable[issue]),
        'fraction_shares': str(claim.underlying_quantity) if claim else None,
        'conditional_claim_usd': str(claim.amount) if claim and claim.amount is not None else None,
        'available_cash_usd': str(state.cash), 'claim_credit_date': None,
        'nav_usd': str(value.total) if value.total is not None else None,
        'known_subtotal_usd': str(value.known_subtotal), 'unknown_components': list(value.unknown_components),
        'attempted_payment_2021_10_01': payment_error,
    }


def result(rows, sources, contents):
    parents = {issue: ticker for ticker, issue in PARENTS.items()}
    amounts = [row for row in rows if row['code'] == 'CD']
    if len({(row['report'], row['page'], row['line']) for row in rows}) != len(rows):
        raise ValueError('Duplicate report lines')
    if any(row['contract_settle_date'] or Decimal(row['base_amount']) <= 0
           or Decimal(row['shares']) or Decimal(row['base_price']) for row in amounts):
        raise ValueError('Cash-in-lieu rows do not match the expected cash observations')
    cases = {
        ticker: [{key: row[key] for key in ('account', 'trade_date', 'reported_date', 'base_amount')}
                 for row in amounts if parents[row['security_id']] == ticker]
        for ticker in PARENTS
    }
    spec = sources['rjf']
    close = rjf_marks(spec)
    priced = rjf_ledger_case(spec, close, 3, True)
    if {row['base_amount'] for row in cases['RJF']} != {priced['conditional_claim_usd']}:
        raise ValueError('Observed RJF amounts disagree with the conditional half-share case')
    return {
        'scope': 'retrospective institutional records and hypothetical RJF lots; no cash release or window admission',
        'transactions_sha256': sha256(contents.encode()).hexdigest(),
        'row_counts': dict(sorted(Counter(row['code'] for row in rows).items())),
        'cash_in_lieu_rows_without_contract_settle_date': len(amounts),
        'cash_in_lieu_by_parent': cases,
        'implied_rates_if_account_records_match': {ticker: matched_account_rates(rows, ticker)
                                                    for ticker in ('MRK', 'DTE')},
        'rjf_ex_close_usd': str(close),
        'rjf_ledger': {'even': rjf_ledger_case(spec, close, 2, False),
                       'odd_unpriced': rjf_ledger_case(spec, close, 3, False),
                       'odd_conditional': priced},
    }


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('--pdf-dir', type=Path)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    flags = cli.parse_args()
    sources = json.loads((HERE / 'sources.json').read_text())
    extract = HERE / 'transactions.csv'
    output = HERE / 'result.json'
    if flags.pdf_dir:
        rows = list(from_pdfs(flags.pdf_dir, sources['reports']))
        contents = csv_text(rows)
    else:
        contents = extract.read_text()
        rows = list(csv.DictReader(StringIO(contents)))
    report = result(rows, sources, contents)
    if flags.check:
        if contents != extract.read_text() or report != json.loads(output.read_text()):
            raise SystemExit('KRS custody extract or replay changed')
    else:
        extract.write_text(contents)
        output.write_text(json.dumps(report, indent=2) + '\n')
    print(f"{report['row_counts']} / RJF conditional NAV {report['rjf_ledger']['odd_conditional']['nav_usd']}")


if __name__ == '__main__':
    main()
