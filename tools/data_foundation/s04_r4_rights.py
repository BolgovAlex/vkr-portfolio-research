"""Reproduce two event-level nominal rights reconciliations without release assumptions."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP
from io import StringIO
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from integration import corporate_events_i1 as ledger
from tools.data_foundation.s04_r3_market import digest, exact_cta
from tools.data_foundation.sources_cta_summary import INDEX, get
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s04/evidence_r4/rights'
PRIOR = ROOT / 'research/stages/s04/evidence_r3/market'
CLOSE_TRIAL = ROOT / 'research/stages/s04/evidence_r3/replay.json'
DEFENSIVE_TRIAL = ROOT / 'research/studies/drawdown_control/trial/result.json'
AGN = 'CUSIP.018490102'
ACT = 'CUSIP.G0083B108'
VNO = 'CUSIP.929042109'
UE = 'CUSIP.91704F104'
AGN_LAST_DAY = date(2015, 3, 16)
AGN_EVENT_DAY = date(2015, 3, 17)
SEC_FORM = 'https://www.sec.gov/Archives/edgar/data/1051578/000112760215012133/form4.xml'
SEC_SUBMISSIONS = 'https://data.sec.gov/submissions/CIK0000850693.json'
AGN_AGREEMENT = 'https://www.sec.gov/Archives/edgar/data/850693/000119312515021005/d838083ddefm14a.htm'
AGN_NOTICE = 'https://www.prnewswire.com/news-releases/actavis-completes-allergan-acquisition-300051633.html'
AGREEMENT_RATIO = Decimal('0.3683')
AGREEMENT_CASH = Decimal('129.22')
MIL = Decimal('0.001')
D = Decimal


def collect_cta(day):
    stem = day.strftime('%Y%m%d')
    body, receipt = get(f'{INDEX}CTA.Summary.EODSUM.{stem}.csv')
    lines = body.splitlines(keepends=True)
    banner, header = lines[0:2]
    normalized = ' '.join(banner.decode('ascii').split()).replace(' 0', ' ')
    assert f'{day:%b} {day.day} ' in normalized and str(day.year) in normalized
    assert next(csv.reader([header.decode('ascii')]))[5:8] == ['Symbol', 'Suffix', 'PartId']
    rows = []
    for number, line in enumerate(lines[2:], start=3):
        fields = line.split(b',', 8)
        if (len(fields) >= 8 and fields[0] == b'Equity' and fields[1] in (b'Con_EOD', b'Part_EOD')
                and fields[5].strip() in (b'ACT', b'AGN')):
            rows.append((number, line))
    subset = b''.join([banner, header, *(line for _, line in rows)])
    path = OUT / f'cta_{stem}.csv'
    path.write_bytes(subset)
    return {**receipt, 'filename': path.name, 'retained_sha256': digest(subset),
            'retained_original_lines': [number for number, _ in rows]}


def sec_document(url):
    request = Request(url, headers={'User-Agent': 'Thesis Research (contact@example.com)'})
    with urlopen(request, timeout=20) as response:
        body = response.read()
    return body, {'url': url, 'sha256': digest(body)}


def collect_vwap():
    form, form_receipt = sec_document(SEC_FORM)
    issuer, issuer_receipt = sec_document(SEC_SUBMISSIONS)
    root = ElementTree.fromstring(form)
    footnote = root.find('.//footnote[@id="F5"]').text
    vwap = re.search(r'\$([\d.]+) \(which represents the 10-day volume weighted average price', footnote)
    assert root.findtext('periodOfReport') == '2015-03-17'
    assert vwap is not None and '11th trading day prior to the closing' in footnote
    recent = json.loads(issuer)['filings']['recent']
    i = recent['accessionNumber'].index('0001127602-15-012133')
    return {'form': form_receipt, 'catalog': issuer_receipt, 'footnote': 'F5', 'vwap_usd': vwap[1],
            'acceptance_utc': recent['acceptanceDateTime'][i], 'form_date': recent['filingDate'][i]}


def freeze_sources():
    OUT.mkdir(parents=True, exist_ok=True)
    days = [AGN_LAST_DAY, AGN_EVENT_DAY]
    with ThreadPoolExecutor(max_workers=3) as pool:
        vwap = pool.submit(collect_vwap)
        cta = dict(zip((day.isoformat() for day in days), pool.map(collect_cta, days), strict=True))
    receipts = {'cta': cta, 'merger_vwap': vwap.result()}
    save_json(OUT / 'receipts.json', receipts)
    return receipts


def read_cta(receipt):
    path = OUT / receipt['filename']
    body = path.read_bytes()
    assert digest(body) == receipt['retained_sha256']
    rows = csv.DictReader(StringIO(body.decode('ascii').split('\n', 1)[1]))
    return list(zip(receipt['retained_original_lines'], rows, strict=True))


def cta_close(receipt, symbol, value, volume):
    rows = read_cta(receipt)
    original_line, row = exact_cta(rows, symbol, '', 'Con_EOD')
    _, nyse = exact_cta(rows, symbol, '', 'Part_EOD', 'NYSE')
    assert row['Network'] == nyse['Network'] == 'A'
    assert row['PrClsDate'].strip() == nyse['PrClsDate'].strip() == ''
    assert D(row['LastPrice'].strip('_')) == D(nyse['LastPrice'].strip('_')) == D(value)
    assert int(row['TotVolume']) == volume and int(nyse['TotVolume']) > 0
    return {'symbol': symbol, 'usd': value, 'volume': volume, 'cta_line': original_line,
            'source': receipt['url']}


def moment(day, phase=ledger.Phase.CLOSE, sequence=0):
    return ledger.Moment(day, phase, sequence)


def mark(when, amount, source):
    evidence = ledger.Evidence(ledger.EvidenceStatus.VERIFIED, source, when)
    return ledger.Price(D(amount), ledger.PriceBasis.NOMINAL, evidence, observed_at=when)


def portfolio(instruments, when, holdings, quotes, *, sellable=None):
    return ledger.Ledger(instruments, cash='0', positions=holdings, sellable=sellable, marks=quotes,
                         data_mode=ledger.DataMode.HISTORICAL, as_of=when)


def nominal_agn_rights(quantity):
    """One beneficial holder's aggregate whole-share nominal lot before the merger."""
    quantity = ledger.D(quantity)
    if quantity < 0 or quantity != quantity.to_integral_value():
        raise ledger.NonIntegralNominalQuantity('Expected a nonnegative whole AGN position')
    shares = quantity * AGREEMENT_RATIO
    whole = shares.to_integral_value(rounding=ROUND_FLOOR)
    fractional = (shares - whole).quantize(MIL, rounding=ROUND_HALF_UP)
    return whole, fractional, quantity * AGREEMENT_CASH


def agn_control(receipts):
    before, after = (receipts['cta'][day.isoformat()] for day in (AGN_LAST_DAY, AGN_EVENT_DAY))
    old_quote = cta_close(before, 'AGN', '240.22', 7503601)
    new_quote = cta_close(after, 'ACT', '307.51', 3943695)
    assert all(row['Symbol'].strip() != 'AGN' for _, row in read_cta(after))
    disclosed = receipts['merger_vwap']
    assert disclosed['acceptance_utc'] == '2015-03-19T23:45:28.000Z' and disclosed['vwap_usd'] == '294.1509'

    # Illustrative whole nominal lot. The trial uses fractional proxy units.
    quantity = D(17)
    whole, fractional, cash_right = nominal_agn_rights(quantity)
    agn = ledger.Instrument(AGN, 'AGN (legacy)')
    act = ledger.Instrument(ACT, 'ACT')
    old = portfolio([agn, act], moment(AGN_LAST_DAY), {AGN: quantity},
                    {AGN: mark(moment(AGN_LAST_DAY), old_quote['usd'], old_quote['source'])})
    # Reconstitute the event slice because Ledger has no mandatory merger action.
    # ACT is economic inventory with zero saleable shares. Cash rights stay outside spendable cash.
    current = portfolio([agn, act], moment(AGN_EVENT_DAY), {ACT: whole},
                        {ACT: mark(moment(AGN_EVENT_DAY), new_quote['usd'], new_quote['source'])},
                        sellable={ACT: D(0)})
    locked_equity = current.valuation().total
    known = locked_equity + cash_right
    contemporaneous_proxy = fractional * D(new_quote['usd'])
    contract_cil = fractional * D(disclosed['vwap_usd'])
    assert old.valuation().total == D('4083.74')
    assert current.state.cash == old.state.cash == D(0) and current.state.sellable == {ACT: D(0)}
    assert AGN not in current.state.positions and AGN not in current.state.marks
    assert (whole, fractional, locked_equity, cash_right) == (D(6), D('.261'), D('1845.06'), D('2196.74'))
    assert known == D('4041.80') and known + contemporaneous_proxy == D('4122.06011')
    assert known + contract_cil == D('4118.5733849')

    full = load_json(DEFENSIVE_TRIAL)['periods']['full']
    stops = [row['stop'] for row in full['arms'] if row['stop']]
    matching = [row for row in stops if row['security_id'] == AGN and row['day'] == AGN_EVENT_DAY.isoformat()]
    assert full['common_end'] == AGN_LAST_DAY.isoformat() and len(matching) == 18
    assert all(row['units'] != int(row['units']) for row in matching)
    return {'event': 'mandatory_cash_and_stock_merger', 'effective_day': AGN_EVENT_DAY.isoformat(),
            'public_completion_utc': '2015-03-17T12:55:00Z', 'completion_source': AGN_NOTICE,
            'agreement_source': AGN_AGREEMENT, 'retiring_security_id': AGN, 'receivable_security_id': ACT,
            'old_close': old_quote, 'new_close': new_quote, 'illustrative_nominal_agn_shares': str(quantity),
            'retiring_stock_units_after': '0', 'locked_act_units': str(whole), 'confirmed_saleable_act_units': '0',
            'available_cash_delta_usd': '0', 'cash_consideration_receivable_usd': str(cash_right),
            'cash_consideration_available_date': None, 'whole_act_available_date': None,
            'cil_fraction_used': str(fractional), 'cil_available_date': None,
            'locked_act_market_value_usd': str(locked_equity), 'cil_exact_amount_admitted_on_event_day': None,
            'known_event_day_subtotal_usd': str(known), 'strict_complete_event_day_nav_usd': None,
            'indicative_event_day_cil_using_act_close_usd': str(contemporaneous_proxy),
            'indicative_event_day_bundle_usd': str(known + contemporaneous_proxy),
            'calculated_contract_cil_before_cash_rounding_usd': str(contract_cil),
            'contract_vwap_evidence_available_utc': disclosed['acceptance_utc'],
            'retrospective_bundle_using_contract_cil_usd': str(known + contract_cil),
            'prior_close_bundle_usd': str(old.valuation().total), 'proxy_trial_matching_stops': len(matching),
            'strict_cash_replay_may_advance': False}


def vno_control():
    terms = load_json(PRIOR / 'vno_ue_distribution.json')
    with (PRIOR / 'verified_daily_marks.csv').open(newline='', encoding='utf-8') as stream:
        quotes = {(r['date'], r['security_id']): r for r in csv.DictReader(stream)}
    before = moment('2015-01-15')
    booking = moment(terms['ex_date'], ledger.Phase.BEFORE_OPEN)
    stay = D(terms['accrual_and_market_valuation']['parent_units'])
    fund = portfolio([ledger.Instrument(VNO, 'VNO'), ledger.Instrument(UE, 'UE')], before, {VNO: stay},
                     {VNO: mark(before, quotes['2015-01-15', VNO]['nominal_close_usd'],
                                quotes['2015-01-15', VNO]['evidence_url'])})
    first_nav = fund.valuation().total
    claim_id = 'vno-ue-2015-01:cil'
    action = ledger.SpinOff(event_id='vno-ue-2015-01', when=booking, parent_id=VNO, child_id=UE,
                            evidence=ledger.Evidence(ledger.EvidenceStatus.VERIFIED,
                                                     terms['sources']['issuer_announcement'], booking),
                            ratio=D(terms['child_quantity_per_parent_share']), ex_date=booking.day,
                            legal_distribution_date=date.fromisoformat(terms['distribution_date']),
                            delivered=False, fraction_claim_id=claim_id)
    assert fund.apply(action).cash_delta == 0
    for sequence, key in enumerate((VNO, UE)):
        close = moment(terms['ex_date'], sequence=sequence)
        q = quotes[terms['ex_date'], key]
        price = mark(close, q['nominal_close_usd'], q['evidence_url'])
        fund.apply(ledger.SetMark(event_id=f'close:{key}', instrument_id=key, when=close,
                                  price=price, evidence=price.evidence))
    state = fund.state
    claim = state.receivables[claim_id]
    valuation = fund.valuation(allow_incomplete=True)
    cil_proxy = claim.underlying_quantity * state.marks[UE].value
    assert state.positions == {VNO: D(29), UE: D(14)} and state.sellable == {VNO: D(29), UE: D(0)}
    assert state.cash == 0 and claim.amount is None and claim.pay_date is None
    assert valuation.total is None and valuation.unknown_components == (f'claim:{claim_id}',)
    assert first_nav == D('3654') and valuation.known_subtotal == D('3649.55')
    assert valuation.known_subtotal + cil_proxy == D('3661.54')
    payment = moment(terms['ex_date'], ledger.Phase.PAYMENT)
    try:
        fund.apply(ledger.PayClaim(event_id='unconfirmed-payment', claim_id=claim_id, when=payment,
                                   evidence=action.evidence))
    except ledger.UnknownClaimAmount:
        assert fund.state == state
    else:
        raise AssertionError('A claim with unknown proceeds must not be paid')
    matching = [row for row in load_json(CLOSE_TRIAL)['runs'] if row['unknown']
                and row['unknown']['key'] == VNO and row['unknown']['day'] == terms['ex_date']]
    assert len(matching) == 2 and all(D(row['unknown']['held_units']) == stay for row in matching)
    return {'event': terms['event'], 'ex_day': terms['ex_date'], 'legal_distribution_day': terms['distribution_date'],
            'parent_id': VNO, 'remaining_parent_units': str(stay), 'child_id': UE,
            'locked_child_units': str(state.positions[UE]), 'confirmed_saleable_child_units': '0',
            'child_available_date': None, 'available_cash_delta_usd': '0',
            'cil_fraction_used': str(claim.underlying_quantity), 'confirmed_cil_amount_usd': None,
            'cil_available_date': None, 'known_event_day_subtotal_usd': str(valuation.known_subtotal),
            'strict_complete_event_day_nav_usd': None, 'indicative_cil_using_child_close_usd': str(cil_proxy),
            'indicative_event_day_bundle_usd': str(valuation.known_subtotal + cil_proxy),
            'prior_close_bundle_usd': str(first_nav), 'nominal_trial_matching_stops': len(matching),
            'strict_cash_replay_may_advance': False}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--refresh', action='store_true', help='Download primary CTA and SEC evidence')
    args = parser.parse_args()
    receipts = freeze_sources() if args.refresh else load_json(OUT / 'receipts.json')
    inputs = [CLOSE_TRIAL, DEFENSIVE_TRIAL, PRIOR / 'vno_ue_distribution.json', PRIOR / 'verified_daily_marks.csv',
              Path(ledger.__file__), Path(__file__), OUT / 'receipts.json',
              *(OUT / row['filename'] for row in receipts['cta'].values())]
    payload = {'status': 'verified_event_level_valuation', 'reserved_outcomes_read': False,
               'agn': agn_control(receipts), 'vno': vno_control(), 'inputs': [file_info(p) for p in inputs]}
    save_json(OUT / 'result.json', payload)
    print('Reconciled old AGN on 2015-03-17 and VNO / UE on 2015-01-16.')


if __name__ == '__main__':
    main()
