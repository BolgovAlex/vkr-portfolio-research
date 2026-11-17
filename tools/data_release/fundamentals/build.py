"""Data-only annual SEC release with independent concepts and explicit absence.

No estimator imports, return targets, imputation or outcome-dependent selection.
"""
from pathlib import Path
from collections import defaultdict, Counter
from datetime import date, timedelta, datetime, timezone
from decimal import Decimal as D
import hashlib, json, csv, argparse, math
import pandas as pd

ROOT=Path(__file__).resolve().parents[3]
DATA=ROOT/'data/release_v1/fundamentals'
REPORT=ROOT/'research/data_release_v1/fundamentals'
SOURCES=[ROOT/'data/first_research_us/fundamental_inputs/raw_sec/companyfacts',
         ROOT/'data/iterations/fundamentals_20261117/predecessor_raw',DATA/'raw_sec']
INSTANT={'Assets','StockholdersEquity','StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest',
         'MinorityInterest','CashAndCashEquivalentsAtCarryingValue','Liabilities'}
FLOW={'NetIncomeLoss','ProfitLoss','NetIncomeLossAttributableToNoncontrollingInterest',
      'NetCashProvidedByUsedInOperatingActivities','NetCashProvidedByUsedInOperatingActivitiesContinuingOperations',
      'CashProvidedByUsedInOperatingActivitiesDiscontinuedOperations'}
DEFS={
 'equity_parent_to_assets':{'unit':'ratio','direct':'StockholdersEquity','derived':['StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest','MinorityInterest'],'operation':'subtract','meaning':'Permanent equity attributable to parent / period-end assets'},
 'net_income_parent_to_assets_end':{'unit':'ratio','direct':'NetIncomeLoss','derived':['ProfitLoss','NetIncomeLossAttributableToNoncontrollingInterest'],'operation':'subtract','meaning':'Annual profit attributable to parent / period-end assets; not average-assets ROA'},
 'operating_cashflow_total_to_assets_end':{'unit':'ratio','direct':'NetCashProvidedByUsedInOperatingActivities','derived':['NetCashProvidedByUsedInOperatingActivitiesContinuingOperations','CashProvidedByUsedInOperatingActivitiesDiscontinuedOperations'],'operation':'add','meaning':'Annual operating cash flow including discontinued activities / period-end assets'},
 'cash_to_assets':{'unit':'ratio','direct':'CashAndCashEquivalentsAtCarryingValue','meaning':'Cash and equivalents excluding separately tagged restricted cash / assets'},
 'liabilities_to_assets':{'unit':'ratio','direct':'Liabilities','meaning':'Reported total liabilities / assets; never inferred as Assets minus equity'},
 'equity_total_including_nci_to_assets':{'unit':'ratio','direct':'StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest','meaning':'Permanent equity including noncontrolling interest / assets'},
 'profit_consolidated_to_assets_end':{'unit':'ratio','direct':'ProfitLoss','meaning':'Annual consolidated profit including noncontrolling interests / period-end assets'},
 'asset_growth_same_filing':{'unit':'ratio','direct':'Assets','meaning':'Assets / unique comparable prior Assets in the SAME filing minus one'},
 'assets_reference_age_days':{'unit':'days','direct':'Assets','meaning':'Signal date minus latest available annual Assets period-end; distinct from each ratio age'},
}


def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,data):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
def parquet(name,rows):
    frame=pd.DataFrame(rows);frame.to_parquet(DATA/name,index=False,compression='zstd');return frame


def build():
    DATA.mkdir(parents=True,exist_ok=True);REPORT.mkdir(parents=True,exist_ok=True)
    if (DATA/'annual_feature_versions.parquet').exists():raise FileExistsError('Preserve release; choose a new version rather than overwrite')
    calendar=ROOT/'data/release_v1/market_inputs/monthly_signals.csv'
    signals=[r['session_date'] for r in csv.DictReader(calendar.open(encoding='utf8'))]
    assert len(signals)==180 and max(signals)<'2022-01-01'
    sources={}
    for folder in SOURCES:
        for p in folder.glob('CIK*.json'):
            if not p.stem[3:].isdigit():continue
            cik=p.stem[3:].zfill(10)
            if cik in sources:assert digest(p)==digest(sources[cik]),('Conflicting snapshot',cik)
            sources[cik]=p
    facts=[];versions=[];source_register=[];diagnostics=Counter();reconciliation=[];coverage=[];concepts={}
    version_by_cik=defaultdict(lambda:defaultdict(list))
    for index,(cik,p) in enumerate(sorted(sources.items())):
        payload=p.read_bytes();raw=json.loads(payload,parse_float=D);assert int(raw['cik'])==int(cik)
        source_hash=hashlib.sha256(payload).hexdigest()
        seen_forms=sorted({pt.get('form','') for tag in INSTANT|FLOW for pt in raw.get('facts',{}).get('us-gaap',{}).get(tag,{}).get('units',{}).get('USD',[])})
        source_register.append({'cik':cik,'entity_name':raw.get('entityName'),'path':p.relative_to(ROOT).as_posix(),'bytes':len(payload),'sha256':source_hash,'url':f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json','vintage':'current retrieved snapshot, not first-vintage archive','forms_seen_target_tags_USD':seen_forms})
        groups=defaultdict(lambda:defaultdict(dict));annual_ends=set();raw_counts=Counter()
        for tag in sorted(INSTANT|FLOW):
            concept=raw.get('facts',{}).get('us-gaap',{}).get(tag,{})
            if concept.get('description') and tag not in concepts:concepts[tag]={'description':concept['description'],'label':concept.get('label'),'source_cik':cik,'source_sha256':source_hash}
            for pt in concept.get('units',{}).get('USD',[]):
                end,filed,start,acc=pt.get('end',''),pt.get('filed',''),pt.get('start',''),pt.get('accn','')
                if pt.get('form') not in {'10-K','10-K/A'} or not acc or not ('2005-01-01'<=end<'2022-01-01') or not filed or filed>='2022-01-01':continue
                if filed<end:diagnostics['filed_before_period_end_rejected']+=1;continue
                if tag in INSTANT:
                    if start:continue
                else:
                    if not start:continue
                    duration=(date.fromisoformat(end)-date.fromisoformat(start)).days+1
                    if not 330<=duration<=400:continue
                try:value=D(str(pt['val']))
                except Exception:continue
                if not value.is_finite():continue
                raw_counts[tag]+=1;annual_ends.add(end)
                key=(acc,end);cell=(tag,start);string=str(value)
                old=groups[key][cell].get(string)
                if old is None:
                    row={'cik':cik,'accession':acc,'tag':tag,'unit':'USD','period_start':start,'period_end':end,'value':string,'source_filed':filed,'form':pt['form'],'source_fy':str(pt.get('fy','')),'source_fp':pt.get('fp',''),'source_frame':pt.get('frame',''),'source_sha256':source_hash,'source_path':p.relative_to(ROOT).as_posix()}
                    groups[key][cell][string]=row;facts.append(row)
                elif filed>old['source_filed']:
                    old['source_filed']=filed
        def unique(cells,tag,start=''):
            values=cells.get((tag,start),{})
            return next(iter(values.values())) if len(values)==1 else None
        for (acc,end),cells in groups.items():
            assets=unique(cells,'Assets')
            if assets is None or D(assets['value'])<=0:continue
            # A 10-K also mentions interim balance-sheet dates. FY filing
            # metadata does not make every instant an annual balance sheet.
            # Require a coherent full-year flow ending on this exact date.
            if not any(tag in FLOW and start for tag,start in cells):
                diagnostics['instant_context_without_same_accession_annual_flow_rejected']+=1
                continue
            for feature,definition in DEFS.items():
                if feature=='asset_growth_same_filing':
                    candidates=[]
                    for (pa,pe),pc in groups.items():
                        if pa!=acc or pe>=end or not 330<=(date.fromisoformat(end)-date.fromisoformat(pe)).days<=400:continue
                        prior=unique(pc,'Assets')
                        if prior and D(prior['value'])>0:candidates.append(prior)
                    if len(candidates)!=1:continue
                    numerator=D(assets['value']);denominator=D(candidates[0]['value']);parts=[assets,candidates[0]];method='same_filing_comparable_assets';start='';prior_end=candidates[0]['period_end'];value=numerator/denominator-1
                    items=[(start,numerator,denominator,parts,method,value,prior_end)]
                elif feature=='assets_reference_age_days':
                    items=[('',D(assets['value']),D(1),[assets],'annual_assets_reference',None,'')]
                else:
                    direct=definition['direct'];derived=definition.get('derived',[])
                    starts=sorted({st for (tag,st) in cells if tag==direct or tag in derived})
                    items=[]
                    for start in starts:
                        if (direct in FLOW)!=(bool(start)):continue
                        direct_fact=unique(cells,direct,start)
                        operands=[unique(cells,t,start) for t in derived]
                        alternative=None
                        if operands and all(operands):
                            a,b=[D(x['value']) for x in operands]
                            alternative=a-b if definition['operation']=='subtract' else a+b
                        if direct_fact and alternative is not None:
                            reconciliation.append({'cik':cik,'accession':acc,'feature':feature,'period_end':end,'period_start':start,'source_filed':max(x['source_filed'] for x in [direct_fact]+operands),'reported':direct_fact['value'],'derived':str(alternative),'difference':str(D(direct_fact['value'])-alternative),'exact_match':D(direct_fact['value'])==alternative})
                        if direct_fact:
                            numerator=D(direct_fact['value']);parts=[direct_fact,assets];method='reported_exact_concept'
                        elif alternative is not None:
                            numerator=alternative;parts=operands+[assets];method='derived_'+definition['operation']+'_exact_components'
                        else:continue
                        denominator=D(assets['value']);value=numerator/denominator
                        items.append((start,numerator,denominator,parts,method,value,''))
                for start,numerator,denominator,parts,method,value,prior_end in items:
                    filed=max(x['source_filed'] for x in parts)
                    row={'cik':cik,'feature':feature,'accession':acc,'period_start':start,'period_end':end,'prior_period_end':prior_end,'source_filed':filed,'available_date':(date.fromisoformat(filed)+timedelta(days=1)).isoformat(),'numerator':str(numerator),'denominator':str(denominator),'annual_value':None if value is None else float(value),'derivation':method,'components_json':json.dumps(parts,ensure_ascii=False,sort_keys=True),'source_sha256':source_hash,'source_path':p.relative_to(ROOT).as_posix()}
                    row['version_id']=hashlib.sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()
                    versions.append(row);version_by_cik[cik][feature].append(row)
        coverage.append({'cik':cik,'entity_name':raw.get('entityName'),'annual_facts':sum(raw_counts.values()),'earliest_annual_filed':min((x['source_filed'] for x in facts if x['cik']==cik),default=''),'feature_version_counts':dict(Counter(x['feature'] for x in versions if x['cik']==cik)),'raw_tag_counts':dict(raw_counts)})
        if index%50==0:print(json.dumps({'issuers_processed':index+1,'total':len(sources),'annual_versions':len(versions)}),flush=True)
    # Admission uses evidence already available by the candidate filing date,
    # never reconciliation outcomes from a later reporting vintage.
    for v in versions:
        if not v['derivation'].startswith('derived_'):
            v['annual_admitted']=True;v['admission_basis']='reported_exact_concept_or_assets_comparison'
            continue
        history=[r for r in reconciliation if r['cik']==v['cik'] and r['feature']==v['feature'] and r['source_filed']<=v['source_filed']]
        manual=v['feature']=='equity_parent_to_assets' and v['cik'] in {'0000007084','0000018230'}
        admitted=manual or (any(r['exact_match'] for r in history) and all(r['exact_match'] for r in history))
        v['annual_admitted']=admitted
        v['admission_basis']='primary_statement_scope_ADM_CAT' if manual else ('prior_exact_identity_no_prior_conflict' if admitted else 'unverified_or_prior_conflicting_derived_identity')
    fact_frame=parquet('annual_fact_components.parquet',facts)
    annual_frame=parquet('annual_feature_versions.parquet',versions)
    parquet('direct_derived_reconciliation.parquet',reconciliation)
    dump(REPORT/'source_register.json',source_register);dump(REPORT/'concept_definitions.json',concepts);dump(REPORT/'issuer_coverage.json',coverage)
    # Once-only data quality policy: a derived identity with a conflicting
    # directly reported counterpart is not silently treated as interchangeable.
    bad_derived={(r['cik'],r['accession'],r['feature'],r['period_end'],r['period_start']) for r in reconciliation if not r['exact_match']}
    diagnostics['reported_derived_reconciliation_rows']=len(reconciliation)
    diagnostics['reported_derived_nonexact_rows']=len(bad_derived)
    monthly=[];counts=Counter();co={x['cik']:x for x in coverage}
    for cik in sorted(sources):
        for signal in signals:
            sigdate=date.fromisoformat(signal)
            for feature in DEFS:
                candidates=[x for x in version_by_cik[cik][feature] if x['available_date']<=signal and x['source_filed']<signal]
                row={'issuer_id':'SEC.CIK'+cik,'cik':cik,'signal_date':signal,'feature':feature,'value':None,'status':'missing','absence_type':'','version_id':None,'period_end':None,'source_filed':None,'available_date':None,'reporting_age_days':None,'research_mask_allowed':False,'source_first_vintage_proven':False}
                if not candidates:
                    if not co[cik]['earliest_annual_filed'] or signal<=co[cik]['earliest_annual_filed']:reason='outside_observed_source_coverage_asof'
                    else:reason='no_exact_concept_or_coherent_context_observable_asof'
                    row['absence_type']=reason
                else:
                    end=max(x['period_end'] for x in candidates);candidates=[x for x in candidates if x['period_end']==end]
                    filed=max(x['source_filed'] for x in candidates);candidates=[x for x in candidates if x['source_filed']==filed]
                    values={(x['annual_value'],x['period_start'],x['derivation']) for x in candidates}
                    # Equivalent same-day filings are deterministic duplicates;
                    # conflicting values or annual starts remain absent.
                    numeric={(x['annual_value'],x['period_start']) for x in candidates}
                    age=(sigdate-date.fromisoformat(end)).days
                    if age>550:row['absence_type']='stale_reporting_period_over_550_days'
                    elif len(numeric)!=1:row['absence_type']='ambiguous_latest_filing_or_annual_context'
                    else:
                        selected=sorted(candidates,key=lambda x:x['accession'])[-1]
                        if not selected['annual_admitted']:
                            row['absence_type']='unverified_or_prior_conflicting_derived_identity'
                        else:
                            value=age if feature=='assets_reference_age_days' else selected['annual_value']
                            assert value is not None and math.isfinite(value)
                            row.update(status='observed_asof_in_saved_snapshot',value=float(value),absence_type='',version_id=selected['version_id'],period_end=end,source_filed=filed,available_date=selected['available_date'],reporting_age_days=age)
                counts[(feature,row['status'],row['absence_type'])]+=1;monthly.append(row)
    frame=parquet('issuer_monthly_values_and_reasons.parquet',monthly)
    wide=frame.pivot(index=['issuer_id','cik','signal_date'],columns='feature',values='value').reset_index()
    wide.to_parquet(DATA/'issuer_numeric_view.parquet',index=False,compression='zstd')
    dump(REPORT/'absence_counts.json',[{'feature':f,'status':s,'absence_type':r,'cells':n} for (f,s,r),n in sorted(counts.items())])
    config={'feature_schema_version':'SEC_annual_independent_v1','features':DEFS,'denominator':'same issuer,accession,period-end,USD; annual flow330-400days; Assets positive','reported_priority':'Exact reported concept wins; alternate scopes never silently substituted. Parent/total distinctions retained. Derived parent/CFO arithmetic is explicitly recorded.','latest_version':'Latest eligible period-end then latest source_filed; ambiguous same-day numeric/context rejected','availability':'filed strictly before signal and filed+one calendar day<=signal; date-only conservative, not exact acceptance timestamp','max_reporting_age_days':550,'absence_policy':'No fabricated zeros, no future fill, missing-reason fields excluded from model features by default; absence does not establish economic non-reporting','default_predictor_fields':list(DEFS),'forbidden_predictor_fields':['absence_type','research_mask_allowed','source_first_vintage_proven','source paths/hashes','currentSIC'],'original_old4_difference':'Ratios are independent per-feature as-of observations, no requirement that all4concepts coexist. Age is latest annualAssets reference; each ratio also has its own reporting age. Not byte-equivalent to original coupled4.','excluded_features':['E/P','B/P','historical SIC/sectors','quarterly reconstructed CFO','market capitalization/shares without basis admission'],'source_limit':'Current CompanyFacts snapshot filtered by original filed dates, not a first-vintage exhaustive historical feed','models_fitted':0}
    dump(REPORT/'field_contract.json',config)
    observed=frame[frame.status=='observed_asof_in_saved_snapshot']
    summary={'status':'issuer_layer_built_pending_security_join','source_CIKs':len(sources),'source_annual_facts':len(fact_frame),'annual_feature_versions':len(annual_frame),'issuer_month_feature_cells':len(frame),'observed_cells':len(observed),'issuer_month_rows':len(wide),'observed_CIKs':int(observed.cik.nunique()),'feature_counts':{k:int(v) for k,v in observed.groupby('feature').size().items()},'diagnostics':dict(diagnostics),'calendar_sha256':digest(calendar),'no_price_targets_read':True,'models_fitted':0}
    dump(REPORT/'issuer_summary.json',summary);print(json.dumps(summary),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--build-id',default='issuer_layer_v2');args=parser.parse_args()
    if not args.build_id.replace('_','').isalnum():raise ValueError('Invalid build-id')
    DATA=DATA/args.build_id;REPORT=REPORT/args.build_id
    build()
