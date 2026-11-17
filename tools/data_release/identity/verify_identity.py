"""Check release identities and bounds against saved source evidence. No fits."""
from pathlib import Path
import csv,json,hashlib
from collections import defaultdict,Counter
from build_identity import ROOT,DATA,OUT,FIRST,BASE,END,dump

def read(p):return list(csv.DictReader(p.open(encoding='utf8',newline='')))
def main():
    master=read(DATA/'security_master.csv');links=read(DATA/'issuer_links.csv');aliases=read(DATA/'symbol_alias_intervals.csv')
    bysymbol={r['source_symbol']:r for r in master};checks=[]
    def check(name,passed,details=None):checks.append({'check':name,'passed':bool(passed),'details':details})
    check('all_634_originals_plus_6_unavailable_have_one_decision',len(master)==640 and len(bysymbol)==640)
    check('source_keys_are_class_sensitive',len({r['security_id'] for r in master})==640)
    check('every_master_interval_nonempty',all(r['valid_from']<r['valid_to_exclusive'] for r in master))
    check('execution_not_admitted_by_identity_evidence',all(r['execution_admitted']=='False' and r['requires_price_gate']=='True' for r in master))
    check('historical_permanence_not_asserted',all(r['historical_continuity_proven']=='False' and r['membership_publication_asof_verified']=='False' for r in master))
    admitted=[r for r in master if r['identity_admitted']=='True']
    check('admitted_all_have_primary_SEC_and_pre2022_span',all(r['SEC_source_file'] and r['SEC_source_sha256'] and r['pre2022_issuer_evidence_present']=='True' for r in admitted))
    check('admitted_all_have_matching_provider_and_name_gate',all(r['provider_source_file'] and r['SEC_ticker_match']=='True' and (float(r['name_similarity'])>=.7 or r['evidence_status'] in {'primary_alias_and_SEC_provider_link','primary_predecessor_CIK_and_provider_link'}) for r in admitted))
    check('admitted_provider_reports_exact_symbol_USD_EQUITY',all(r['provider_symbol_matches']=='True' and r['provider_currency']=='USD' and r['provider_instrument_type']=='EQUITY' for r in admitted))
    raw_meta_ok=[]
    for r in admitted:
        raw=json.loads((ROOT/r['provider_source_file']).read_text(encoding='utf8'))
        observed=raw['chart']['result'][0]['meta']
        raw_meta_ok.append(observed.get('symbol')==r['provider_reported_symbol'] and observed.get('currency')==r['provider_currency'] and observed.get('instrumentType')==r['provider_instrument_type'])
    check('provider_evidence_matches_saved_raw_HTTP_body',all(raw_meta_ok))
    check('SEC_body_CIK_matches_assigned_issuer',all(str(json.loads((ROOT/r['SEC_source_file']).read_text(encoding='utf8'))['cik']).zfill(10)==r['issuer_cik'] for r in admitted))
    check('primary_SEC_body_hashes_match',all(hashlib.sha256((ROOT/r['SEC_source_file']).read_bytes()).hexdigest()==r['SEC_source_sha256'] for r in admitted))
    snapshot_hash=hashlib.sha256((DATA/'provider_metadata_snapshot.csv').read_bytes()).hexdigest()
    check('provider_snapshot_identical_across_all_rows',all(r['provider_metadata_snapshot_sha256']==snapshot_hash for r in master))
    check('quarantined_all_have_reason',all(r['exclusion_reason'] for r in master if r['identity_admitted']=='False'))
    grouped=defaultdict(list)
    for r in links:grouped[r['source_symbol']].append(r)
    check('issuer_intervals_cover_all_series',set(grouped)==set(bysymbol))
    check('issuer_intervals_nonoverlapping',all(all(a['valid_to_exclusive']<=b['valid_from'] for a,b in zip(sorted(v,key=lambda x:x['valid_from']),sorted(v,key=lambda x:x['valid_from'])[1:])) for v in grouped.values()))
    for symbol in ['CTRA','ADCT','VIAC']:
        check(symbol+'_known_conflict_quarantined',bysymbol[symbol]['identity_admitted']=='False',bysymbol[symbol]['exclusion_reason'])
    for symbol,(lo,url,reason) in FIRST.items():check(symbol+'_primary_lower_bound_applied',bysymbol[symbol]['identity_admitted']=='False' or bysymbol[symbol]['valid_from']>=lo)
    for a,b in [('UA','UAA'),('GOOG','GOOGL'),('FOX','FOXA'),('NWS','NWSA')]:check(a+'_'+b+'_distinct_share_classes',bysymbol[a]['security_id']!=bysymbol[b]['security_id'])
    check('XOM_pre2022_old_issuer',bysymbol['XOM']['issuer_cik']=='0000034088')
    check('BLK_pre2022_old_issuer',bysymbol['BLK']['issuer_cik']=='0001364742')
    check('APA_predecessor_successor_separated',[r['issuer_cik'] for r in sorted(grouped['APA'],key=lambda x:x['valid_from'])]==['0000006769','0001841666'])
    for symbol in ['GOOG','GOOGL']:check(symbol+'_Google_Alphabet_separated',[r['issuer_cik'] for r in sorted(grouped[symbol],key=lambda x:x['valid_from'])]==['0001288776','0001652044'])
    quality=read(ROOT/'research/iterations/data_bottlenecks_20261117/series_quality.csv')
    zeros=[r['ticker'] for r in quality if r['no_price_membership_overlap']=='True']
    check('all_23_zero_overlap_are_explicitly_quarantined',len(zeros)==23 and all(bysymbol[s]['identity_admitted']=='False' and 'no_price_membership_overlap' in bysymbol[s]['exclusion_reason'] for s in zeros))
    named=sorted(set(zeros)|{'CTRA','FB','BHF','AIV','ANTM','VIAC','XOM','BLK','GOOG','GOOGL','UA','UAA'})
    dispositions=[{k:bysymbol[s][k] for k in ['source_symbol','security_id','issuer_cik','provider_symbol','valid_from','valid_to_exclusive','identity_admitted','evidence_status','exclusion_reason']} for s in named]
    with (DATA/'known_problem_dispositions.csv').open('w',encoding='utf8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(dispositions[0]));writer.writeheader();writer.writerows(dispositions)
    report={'status':'PASS' if all(x['passed'] for x in checks) else 'FAIL','checks':checks,'check_count':len(checks),'failed_checks':sum(not x['passed'] for x in checks),'original_zero_overlap_count':len(zeros),'admitted_identity_count':len(admitted),'not_an_execution_or_market_PIT_certificate':True,'models_fitted':0}
    dump(OUT/'verification.json',report)
    print(json.dumps({k:v for k,v in report.items() if k!='checks'}))
    if report['failed_checks']:raise SystemExit(1)

if __name__=='__main__':main()
