"""Independent full-release arithmetic and temporal audit against saved SEC JSON."""
from pathlib import Path
from decimal import Decimal as D
from datetime import date,timedelta
from collections import defaultdict,Counter
import pandas as pd
import json,hashlib,math,csv,argparse

ROOT=Path(__file__).resolve().parents[3]
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main(build_id):
    data=ROOT/'data/release_v1/fundamentals'/build_id;report=ROOT/'research/data_release_v1/fundamentals'/build_id
    register=json.loads((report/'source_register.json').read_text(encoding='utf8'))
    facts=pd.read_parquet(data/'annual_fact_components.parquet');annual=pd.read_parquet(data/'annual_feature_versions.parquet')
    checked=Counter();factkeys=set()
    factgroups={str(k):v for k,v in facts.groupby('cik')};tags=set(facts.tag)
    for src in register:
        p=ROOT/src['path'];assert digest(p)==src['sha256']
        raw=json.loads(p.read_bytes(),parse_float=D);assert str(raw['cik']).zfill(10)==src['cik']
        original=set()
        for tag,concept in raw.get('facts',{}).get('us-gaap',{}).items():
            if tag not in tags:continue
            for v in concept.get('units',{}).get('USD',[]):
                original.add((tag,v.get('accn',''),v.get('start',''),v.get('end',''),str(D(str(v['val']))),v.get('filed',''),v.get('form','')))
        for v in factgroups.get(src['cik'],pd.DataFrame()).to_dict('records'):
            key=(v['tag'],v['accession'],v['period_start'],v['period_end'],v['value'],v['source_filed'],v['form'])
            assert key in original,(src['cik'],key)
            factkeys.add((src['cik'],)+key);checked['raw_fact_components']+=1
        checked['raw_sources']+=1
    annual_records=annual.to_dict('records');byid={v['version_id']:v for v in annual_records}
    assert len(byid)==len(annual_records)
    reconciliation=pd.read_parquet(data/'direct_derived_reconciliation.parquet').to_dict('records')
    for v in annual_records:
        parts=json.loads(v['components_json']);method=v['derivation'];feature=v['feature']
        assert len({x['accession'] for x in parts})==1 and parts[0]['accession']==v['accession']
        for part in parts:
            key=(v['cik'],part['tag'],part['accession'],part['period_start'],part['period_end'],part['value'],part['source_filed'],part['form'])
            assert key in factkeys,key
        assert v['source_filed']==max(x['source_filed'] for x in parts)
        assert v['available_date']==(date.fromisoformat(v['source_filed'])+timedelta(days=1)).isoformat()
        if method=='annual_assets_reference':num=D(parts[0]['value']);den=D(1);expected=None
        elif method=='same_filing_comparable_assets':
            num=D(parts[0]['value']);den=D(parts[1]['value']);expected=num/den-1
            assert 330<=(date.fromisoformat(parts[0]['period_end'])-date.fromisoformat(parts[1]['period_end'])).days<=400
        elif method=='reported_exact_concept':num=D(parts[0]['value']);den=D(parts[1]['value']);expected=num/den
        else:
            a,b=[D(x['value']) for x in parts[:2]];num=a-b if method.startswith('derived_subtract') else a+b
            den=D(parts[2]['value']);expected=num/den
            history=[r for r in reconciliation if r['cik']==v['cik'] and r['feature']==feature and r['source_filed']<=v['source_filed']]
            manual=feature=='equity_parent_to_assets' and v['cik'] in {'0000007084','0000018230'}
            admitted=manual or (any(r['exact_match'] for r in history) and all(r['exact_match'] for r in history))
            assert bool(v['annual_admitted'])==admitted
        assert str(num)==v['numerator'] and str(den)==v['denominator']
        if expected is not None:assert math.isclose(float(expected),v['annual_value'],rel_tol=1e-14,abs_tol=1e-15)
        if v['period_start']:assert 330<=(date.fromisoformat(v['period_end'])-date.fromisoformat(v['period_start'])).days+1<=400
        checked['annual_versions_recomputed']+=1
    monthly=pd.read_parquet(data/'security_monthly_values_and_reasons.parquet')
    assert not monthly.duplicated(['security_id','source_symbol','signal_date','feature']).any()
    assert monthly.value.notna().equals(monthly.status.eq('observed_asof_in_saved_snapshot'))
    assert not monthly.research_mask_allowed.any() and not monthly.source_first_vintage_proven.any()
    links=list(csv.DictReader((ROOT/'data/release_v1/identity/issuer_links.csv').open(encoding='utf8')))
    lmap=defaultdict(list)
    for l in links:
        if l['identity_admitted']=='True':lmap[l['source_symbol']].append(l)
    grouped=defaultdict(list)
    for v in annual_records:grouped[(v['cik'],v['feature'])].append(v)
    observed=monthly[monthly.value.notna()]
    for item in observed.itertuples(index=False):
        row=item._asdict()
        v=byid[row['version_id']];signal=row['signal_date'];assert v['annual_admitted']
        link=[l for l in lmap[row['source_symbol']] if l['valid_from']<=signal<l['valid_to_exclusive']]
        assert len(link)==1;link=link[0]
        assert row['security_id']==link['security_id'] and row['issuer_cik']==link['issuer_cik']==v['cik']
        assert link['valid_from']<=v['available_date']<link['valid_to_exclusive']
        assert v['source_filed']<signal and v['available_date']<=signal
        age=(date.fromisoformat(signal)-date.fromisoformat(v['period_end'])).days
        assert 0<=age<=550 and age==row['reporting_age_days']
        expected=age if row['feature']=='assets_reference_age_days' else v['annual_value']
        assert row['value']==expected
        eligible=[z for z in grouped[(v['cik'],row['feature'])] if link['valid_from']<=z['available_date']<link['valid_to_exclusive'] and z['available_date']<=signal and z['source_filed']<signal]
        assert (v['period_end'],v['source_filed'])==max((z['period_end'],z['source_filed']) for z in eligible)
        checked['security_month_values_verified']+=1
    for item in monthly[monthly.value.isna()].itertuples(index=False):
        active=[l for l in lmap[item.source_symbol] if l['valid_from']<=item.signal_date<l['valid_to_exclusive']]
        if not active:continue
        link=active[0]
        eligible=[z for z in grouped[(link['issuer_cik'],item.feature)] if link['valid_from']<=z['available_date']<link['valid_to_exclusive'] and z['available_date']<=item.signal_date and z['source_filed']<item.signal_date]
        if not eligible:continue
        last=max((z['period_end'],z['source_filed']) for z in eligible)
        latest=[z for z in eligible if (z['period_end'],z['source_filed'])==last]
        age=(date.fromisoformat(item.signal_date)-date.fromisoformat(last[0])).days
        values={(None if pd.isna(z['annual_value']) else z['annual_value'],z['period_start']) for z in latest}
        selected=sorted(latest,key=lambda z:z['accession'])[-1]
        assert age>550 or len(values)!=1 or not selected['annual_admitted'],('Unexpected missing',item)
        checked['missing_candidate_gates_recomputed']+=1
    wide=pd.read_parquet(data/'security_numeric_view.parquet').set_index(['security_id','source_symbol','signal_date'])
    reconstructed=monthly.pivot(index=['security_id','source_symbol','signal_date'],columns='feature',values='value')
    pd.testing.assert_frame_equal(wide.sort_index().sort_index(axis=1),reconstructed.sort_index().sort_index(axis=1),check_names=False)
    # Independent SEC/raw hard cases and anti-blind-stitch checks.
    assert observed[(observed.source_symbol=='AAL') & (observed.signal_date<'2013-12-09')].empty
    assert observed[(observed.source_symbol=='XOM') & (observed.issuer_cik!='0000034088')].empty
    assert observed[(observed.source_symbol=='BLK') & (observed.issuer_cik!='0001364742')].empty
    tgt=annual[(annual.cik=='0000027419') & (annual.feature=='net_income_parent_to_assets_end') & annual.annual_admitted]
    assert tgt.empty,'TGT parent scope must not be inferred by setting absent NCI to zero'
    hard=observed[observed.source_symbol.isin(['AAPL','ADM','CAT','TGT','XOM','BLK','APA','AAL','GOOG','GOOGL','VIAC'])].groupby(['source_symbol','feature']).size().reset_index(name='observed_cells')
    hard.to_csv(report/'hard_case_coverage.csv',index=False)
    checked['missing_cells_checked_for_status']=int(monthly.value.isna().sum());checked['numeric_rows']=len(wide)
    result=dict(status='PASS',build_id=build_id,checks=dict(checked),models_fitted=0,targets_read=False,source_snapshot_first_vintage_proven=False)
    (report/'verification.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf8');print(json.dumps(result),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--build-id',default='issuer_layer_v5');main(p.parse_args().build_id)
