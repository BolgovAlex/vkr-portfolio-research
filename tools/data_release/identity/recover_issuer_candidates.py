"""Resolve remaining direct issuer candidates using two metadata sources + SEC.

Known reuse/no-overlap/corporate-transition cases are not resolved this way.
This produces current-source candidates, never historical security proof.
"""
from pathlib import Path
import csv,json,time,urllib.request,hashlib
from datetime import datetime,timezone
from difflib import SequenceMatcher
from build_identity import normname,ROOT,DATA,OUT,dump

DENY={'ADCT','ADT','ASH','BEAM','BUD','CCEP','DELL','EQ','FTI','GHC','ITT','JEF','KDP','LB','MMI','MTW','NAVI','NE','OI','PD','SE','SII','SLM','SSP','SUN'}

def main():
    master=list(csv.DictReader((DATA/'security_master.csv').open(encoding='utf8')))
    hf_path=ROOT/'.research_work/community_data_audit/hf_defeatbeta_tickers.json'
    hf={x['ticker']:x for x in json.loads(hf_path.read_text()).values()}
    chosen=[]
    for row in master:
        symbol=row['source_symbol']
        if row['issuer_cik'] or symbol in DENY or 'no_price_membership_overlap' in row['exclusion_reason']:continue
        if row['provider_or_primary_lower_bound']>='2022-01-01':continue
        if symbol not in hf or not row['provider_name']:continue
        match=SequenceMatcher(None,normname(hf[symbol]['title']),normname(row['provider_name'])).ratio()
        if match<.8:continue
        cik=str(hf[symbol]['cik_str']).zfill(10)
        destination=DATA/'source_submissions_new'/f'CIK{cik}.json'
        status='cached'
        if not destination.exists():
            request=urllib.request.Request(f'https://data.sec.gov/submissions/CIK{cik}.json',headers={'User-Agent':'VKR educational issuer research identity audit academic research'})
            try:
                with urllib.request.urlopen(request,timeout=45) as response:body=response.read()
                parsed=json.loads(body)
                if str(parsed.get('cik','')).zfill(10)!=cik:raise ValueError('CIK mismatch')
                destination.write_bytes(body);status='downloaded_HTTP200'
            except Exception as error:status='download_failed:'+str(error)
            time.sleep(.55)
        chosen.append({'source_symbol':symbol,'issuer_cik':cik,'HF_provider_name_similarity':round(match,6),'download_status':status,'evidence_status':'current_metadata_candidate_requires_SEC_provider_gate','HF_source':hf_path.relative_to(ROOT).as_posix(),'HF_sha256':hashlib.sha256(hf_path.read_bytes()).hexdigest()})
    dump(OUT/'recovered_current_issuer_candidates.json',{'created_utc':datetime.now(timezone.utc).isoformat(),'excluded_known_cases':sorted(DENY),'candidates':chosen})
    print(json.dumps({'candidates':len(chosen),'download_statuses':{s:sum(x['download_status']==s for x in chosen) for s in sorted({x['download_status'] for x in chosen})}}))

if __name__=='__main__':main()
