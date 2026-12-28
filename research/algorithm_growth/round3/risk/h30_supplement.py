"""Repair one evidenced frozen mark and isolate the cash arithmetic of recorded fees."""

import argparse
import csv
from decimal import Decimal as D, localcontext
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path

import pandas as pd


HERE = Path(__file__).resolve().parent
ORIGIN = '2017-03-31'
METHOD = 'markowitz'
ID = 'CUSIP.74251V102'
DAY = '2017-12-18'
SYMBOL = 'PFG'
FEE = D('.0003')
BRIDGE = 'research/completion/m03_quote_bridge'
SOURCES = {
    'bridge': f'{BRIDGE}/valuation_marks.csv',
    'nasdaq': f'{BRIDGE}/sources/nasdaq_PFG_2017-12-14.json',
    'identity': 'research/stages/s04/close_acceptance/terminal/bar_gap_evidence.json',
}


def load_reference(path):
    spec = spec_from_file_location('h30_reference', path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def resolve(root, local, path):
    full = root / path
    return full if full.is_file() else local / full.name


def checked_overlay(root, local):
    files = {key: resolve(root, local, path) for key, path in SOURCES.items()}
    with files['bridge'].open(newline='') as stream:
        row, = [row for row in csv.DictReader(stream) if (row['security_id'],row['date'])==(ID, DAY)]
    assert row['ticker'] == SYMBOL and row['nominal_multiplier'] == '1' and row['scope'] == 'valuation_only'
    assert row['price_basis'] == 'nasdaq_archive_positive_volume_vs_yahoo_carry'
    assert row['execution_allowed'] == 'False' and row['source_file'] == files['nasdaq'].name
    basis = json.loads(files['identity'].read_text())
    identity, = [item for item in basis if item['security_id'] == ID and item['date'] == DAY]
    assert identity['classification'] == 'same_issue_venue_transfer_at_missing_bar'
    assert identity['listing_mic'] == 'XNAS' and identity['venue_transfer_at'] == DAY

    capture = json.loads(files['nasdaq'].read_text())
    assert capture['provider'] == 'nasdaq' and capture['symbol'] == SYMBOL
    assert capture['git_blob_sha1'] == row['source_blob_sha1']
    recorded, = [s for i,s in capture['kept'] if str(i) == row['source_line']]
    observed_day, dollars, volume, *_ = next(csv.reader([recorded]))
    assert observed_day == '12/18/2017'
    assert D(dollars.strip('$')) == D(row['nominal_close_usd']) == D(row['observed_source_close_usd']) == D('70.61')
    assert int(volume.replace(',','')) == int(row['source_volume']) == 1190647
    return row, {
        'isolated_valuation_record': row, 'identity': identity,
        'canonical_bridge_row_sha256': sha256(json.dumps(row,sort_keys=True).encode()).hexdigest(),
        'nasdaq_file_sha256': sha256(files['nasdaq'].read_bytes()).hexdigest(),
        'identity_file_sha256': sha256(files['identity'].read_bytes()).hexdigest(),
    }


def complete_pair(ref, work, methods, previous, overlay):
    live = methods[METHOD]
    calendar = [row['date'] for row in live['daily_common'][:253]]
    assert len(calendar) == 253 and calendar[0] == ORIGIN
    signal = live['decisions'][ORIGIN]
    assert signal['after_trade']['execution_session'] == calendar[1]
    names = {row[1] for row in live['fills_common'] if row[0] == calendar[1]}
    filters = [('signal_date','>=',pd.Timestamp(ORIGIN)),('signal_date','<=',pd.Timestamp(calendar[-1]))]
    quotes = pd.read_parquet(work['marks'],filters=filters)
    quotes = quotes[quotes.nominal_mark_admitted & quotes.security_id.isin(names)]
    opening = quotes[quotes.signal_date.eq(pd.Timestamp(ORIGIN))].set_index('security_id',verify_integrity=True)
    assert opening.loc[ID,'source_symbol'] == SYMBOL
    names = list(opening.source_symbol)
    raw = pd.read_parquet(work['archive'],columns=['date','ticker','close','dividends','stock_splits','source'],
                          filters=[('date','>=',pd.Timestamp(ORIGIN)),('date','<=',pd.Timestamp(calendar[-1])),
                                   ('ticker','in',names)])
    one_patch = raw.ticker.eq(SYMBOL)&raw.date.eq(pd.Timestamp(DAY))&raw.source.eq('nasdaq-patch')
    item, = raw.loc[one_patch].itertuples(index=False)
    assert ref.quote(item.close)==D(overlay['nominal_close_usd'])
    assert item.dividends == 0 and item.stock_splits == 1
    # The Nasdaq valuation patch uses a neutral 1:1 ratio, whereas the raw replay uses zero for no split.
    raw.loc[one_patch, 'stock_splits'] = 0.0
    raw = raw[raw.source.isin(ref.SOURCES)|one_patch].set_index(['date','ticker'],verify_integrity=True).sort_index()
    sorted_quotes = {str(d.date()): {r.security_id:ref.quote(r.close_nominal_candidate_usd) for r in t.itertuples()}
                     for d,t in quotes.groupby('signal_date')}
    events = pd.read_csv(work['events'],dtype={'event_date':str,'payment_date':str})
    events = events[events.event_date.between(ORIGIN,calendar[-1])]
    assert not (events.security_id.eq(opening.loc[ID, 'v1_security_id']) & events.event_date.eq(DAY)).any()
    halts = pd.read_csv(work['halts'],usecols=['date','ticker'],parse_dates=['date'])
    missing = set(map(tuple,halts[['date','ticker']].to_numpy()))
    result, full = ref.freeze(live,calendar,raw,events,opening,sorted_quotes,ORIGIN,missing)

    baseline = previous['outcomes'][ORIGIN]['methods'][METHOD]
    pre_overlay = [row for row in full if row['date'] < DAY]
    unamended = raw.drop((pd.Timestamp(DAY),SYMBOL))
    rejected, original_prefix = ref.freeze(live,calendar,unamended,events,opening,sorted_quotes,ORIGIN,missing)
    assert original_prefix == pre_overlay and rejected['first_stop'] == baseline['first_stop']
    assert baseline['first_stop']['day'] == DAY and baseline['first_stop']['key'] == ID
    assert len(pre_overlay)==baseline['common_marks'] and pre_overlay[-1]['date']==baseline['last_common_mark']
    assert pre_overlay[-1]['nav']==D(baseline['frozen_nav_usd'])
    assert ref.prefix_and_maxdraw([row['nav'] for row in pre_overlay])==D(baseline['frozen_drawdown_fraction'])
    assert result['initial_fills_receipt']==baseline['initial_fills_receipt']
    assert result['completed'] and result['common_marks']==253 and result['first_stop'] is None
    return result


def commission_only(tape, result, origin, method):
    mark = result['last_common_mark']
    inception = result['initial_fill_day']
    assert result['completed']
    records = [row for row in tape['fills_common'] if origin < row[0] <= mark]
    assert len({(day,key) for day,key,*_ in records}) == len(records)
    initial = [row for row in records if row[0] == inception]
    assert len(initial) == result['initial_fills']
    initial_receipt = sha256(json.dumps(initial,separators=(',',':')).encode()).hexdigest()
    assert initial_receipt == result['initial_fills_receipt']
    fees = [D(fee) for _,_,q,price,fee in records if D(fee) == abs(D(q))*D(price)*FEE]
    assert len(fees) == len(records)
    live_fees = sum(fees, D(0))
    common_initial_fees = sum((D(row[-1]) for row in initial),D(0))
    incremental = live_fees - common_initial_fees
    assert incremental >= 0
    live,end_hold = D(result['live_nav_usd']),D(result['frozen_nav_usd'])
    raw_gap = end_hold-live
    adjusted = end_hold-(live+incremental)
    assert adjusted == raw_gap-incremental
    return {'origin':origin,'method':method,'terminal':mark,'starting_common_fees_usd':str(common_initial_fees),
            'frozen_book_total_fees_usd':str(common_initial_fees),'adaptive_book_total_fees_usd':str(live_fees),
            'adaptive_only_fee_outlay_usd':str(incremental),
            'original_nav_difference_frozen_minus_adaptive_usd':str(raw_gap),
            'nav_difference_after_full_rebate_of_incremental_fees_usd':str(adjusted),
            'adaptive_nav_after_inert_cash_rebate_usd':str(live+incremental),
            'percentage_of_nav_gap_due_to_separately_refunded_fee_outlay': str(100*incremental/raw_gap),
            'archived_total_fills':len(records),'initial_fill_receipt':initial_receipt}


def run(args):
    ref = load_reference(args.reference/'risk_h30.py')
    prior = json.loads((args.reference/'h30_result.json').read_text())
    work = {key:ref.resolve(args.root,args.inputs,key) for key in ref.FILES}
    books = ref.load_books(work)
    row, proof = checked_overlay(args.root,args.bridge_inputs)
    updated = complete_pair(ref,work,books['holding_edition'],prior,row)
    fee_effects = []
    for label,key in ref.ORIGINS.items():
        for method in ref.METHODS:
            result=updated if (key,method)==(ORIGIN,METHOD) else prior['outcomes'][key]['methods'][method]
            fee_effects.append(commission_only(books[label][method],result,key,method))
    return {'study':'H30 supplement','pfg_valuation_overlay':proof,'prior_181_mark_prefix_reproduced_exactly':True,
            'completed_2017_markowitz':updated,'all_paired_fees':fee_effects,
            'protocol_sha256':sha256((HERE/'h30_protocol.json').read_bytes()).hexdigest(),
            'previous_result_sha256':sha256((args.reference/'h30_result.json').read_bytes()).hexdigest(),
            'price_archive_sha256':sha256(work['archive'].read_bytes()).hexdigest()}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--reference',type=Path,required=True)
    parser.add_argument('--inputs',type=Path,required=True)
    parser.add_argument('--bridge-inputs',type=Path,default=HERE/'inputs')
    parser.add_argument('--output',type=Path,default=HERE/'h30_supplement.json')
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    with localcontext() as dec:
        dec.prec=40
        outcome=run(args)
    value=json.dumps(outcome,indent=2)+'\n'
    if args.check:
        assert args.output.read_text()==value
    else:
        args.output.write_text(value)
    print(outcome['completed_2017_markowitz']['last_common_mark'],outcome['completed_2017_markowitz']['common_marks'])
    for row in outcome['all_paired_fees']:
        print(row['origin'],row['method'],row['adaptive_only_fee_outlay_usd'],
              row['nav_difference_after_full_rebate_of_incremental_fees_usd'])


if __name__=='__main__':
    main()
