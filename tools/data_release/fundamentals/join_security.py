"""Dated security/issuer join. No labels, prices, estimator or outcome filtering."""
from pathlib import Path
from collections import defaultdict, Counter
from datetime import date
import json,hashlib,csv,math,argparse
import pandas as pd
from build import DEFS,digest,ROOT

def main(build_id):
    base=ROOT/'data/release_v1/fundamentals';data=base/build_id
    report=ROOT/'research/data_release_v1/fundamentals'/build_id
    annual=pd.read_parquet(data/'annual_feature_versions.parquet')
    grouped=defaultdict(list)
    for v in annual.to_dict('records'):grouped[(v['cik'],v['feature'])].append(v)
    master=list(csv.DictReader((ROOT/'data/release_v1/identity/security_master.csv').open(encoding='utf8')))
    links=list(csv.DictReader((ROOT/'data/release_v1/identity/issuer_links.csv').open(encoding='utf8')))
    bysymbol=defaultdict(list)
    for x in links:
        if x['identity_admitted']=='True':bysymbol[x['source_symbol']].append(x)
    signals=[x['session_date'] for x in csv.DictReader((ROOT/'data/release_v1/market_inputs/monthly_signals.csv').open(encoding='utf8'))]
    source_register=json.loads((report/'source_register.json').read_text(encoding='utf8'))
    source_ciks={x['cik'] for x in source_register}
    allrows=[];annualrows=[];counts=Counter()
    for security in master:
        symbol=security['source_symbol'];secid=security['security_id']
        symbol_links=bysymbol[symbol]
        for link in symbol_links:
            for feature in DEFS:
                for v in grouped[(link['issuer_cik'],feature)]:
                    if link['valid_from']<=v['available_date']<link['valid_to_exclusive']:
                        annualrows.append(dict(v,security_id=secid,source_symbol=symbol,issuer_id='SEC.CIK'+link['issuer_cik'],link_valid_from=link['valid_from'],link_valid_to_exclusive=link['valid_to_exclusive']))
        for signal in signals:
            active=[l for l in symbol_links if l['valid_from']<=signal<l['valid_to_exclusive']]
            assert len(active)<=1,(symbol,signal,active)
            link=active[0] if active else None
            for feature in DEFS:
                row=dict(security_id=secid,source_symbol=symbol,issuer_id=None,issuer_cik=None,signal_date=signal,feature=feature,value=None,status='missing',absence_type='',version_id=None,period_end=None,source_filed=None,available_date=None,reporting_age_days=None,identity_eligible_asof=bool(link),research_mask_allowed=False,source_first_vintage_proven=False)
                if link is None:
                    row['absence_type']='identity_unresolved_or_outside_admitted_interval'
                else:
                    cik=link['issuer_cik'];row.update(issuer_id='SEC.CIK'+cik,issuer_cik=cik)
                    candidates=[v for v in grouped[(cik,feature)] if link['valid_from']<=v['available_date']<link['valid_to_exclusive'] and v['available_date']<=signal and v['source_filed']<signal]
                    if not candidates:
                        any_observed=any(v['available_date']<=signal and link['valid_from']<=v['available_date']<link['valid_to_exclusive'] for f in DEFS for v in grouped[(cik,f)])
                        row['absence_type']='source_not_collected_or_endpoint_unavailable' if cik not in source_ciks else ('no_exact_concept_or_coherent_context_observable_asof' if any_observed else 'outside_observed_source_or_issuer_interval_asof')
                    else:
                        end=max(v['period_end'] for v in candidates);candidates=[v for v in candidates if v['period_end']==end]
                        filed=max(v['source_filed'] for v in candidates);candidates=[v for v in candidates if v['source_filed']==filed]
                        age=(date.fromisoformat(signal)-date.fromisoformat(end)).days
                        values={(v['annual_value'] if not pd.isna(v['annual_value']) else None,v['period_start']) for v in candidates}
                        if age>550:row['absence_type']='stale_reporting_period_over_550_days'
                        elif len(values)!=1:row['absence_type']='ambiguous_latest_filing_or_annual_context'
                        else:
                            v=sorted(candidates,key=lambda z:z['accession'])[-1]
                            if not v['annual_admitted']:row['absence_type']='unverified_or_prior_conflicting_derived_identity'
                            else:
                                value=age if feature=='assets_reference_age_days' else v['annual_value']
                                assert math.isfinite(value)
                                row.update(value=float(value),status='observed_asof_in_saved_snapshot',version_id=v['version_id'],period_end=end,source_filed=filed,available_date=v['available_date'],reporting_age_days=age)
                counts[(feature,row['status'],row['absence_type'])]+=1;allrows.append(row)
    frame=pd.DataFrame(allrows);frame.to_parquet(data/'security_monthly_values_and_reasons.parquet',index=False,compression='zstd')
    pd.DataFrame(annualrows).to_parquet(data/'security_annual_versions.parquet',index=False,compression='zstd')
    wide=frame.pivot(index=['security_id','source_symbol','signal_date'],columns='feature',values='value').reset_index()
    eligible=frame.groupby(['security_id','source_symbol','signal_date']).identity_eligible_asof.first().reset_index()
    # Numeric view retains all 640 symbols and every date. Missingness is not
    # turned into a predictive indicator or an outcome-dependent row selector.
    wide.to_parquet(data/'security_numeric_view.parquet',index=False,compression='zstd')
    eligible.to_parquet(data/'identity_eligibility_diagnostic.parquet',index=False,compression='zstd')
    coverage=frame.groupby(['signal_date','feature']).agg(observed_cells=('value','count'),identity_eligible_cells=('identity_eligible_asof','sum'),all_cells=('value','size')).reset_index()
    coverage.to_csv(report/'coverage_by_signal.csv',index=False)
    (report/'security_absence_counts.json').write_text(json.dumps([dict(feature=f,status=s,absence_type=r,cells=n) for (f,s,r),n in sorted(counts.items())],indent=2)+'\n',encoding='utf8')
    summary=dict(securities=len(master),admitted_issuer_links=sum(len(v) for v in bysymbol.values()),raw_CIKs=len(source_ciks),missing_admitted_CIKs=sorted({l['issuer_cik'] for l in links if l['identity_admitted']=='True'}-source_ciks),cells=len(frame),observed_cells=int(frame.value.count()),security_month_rows=len(wide),annual_security_versions=len(annualrows),identity_master_sha256=digest(ROOT/'data/release_v1/identity/security_master.csv'),issuer_links_sha256=digest(ROOT/'data/release_v1/identity/issuer_links.csv'),models_fitted=0)
    (report/'security_summary.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf8');print(json.dumps(summary),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--build-id',default='issuer_layer_v5');main(p.parse_args().build_id)
