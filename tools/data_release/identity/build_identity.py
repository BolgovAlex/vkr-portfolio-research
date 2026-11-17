"""Build explicit issuer/class identities and bounded analytical joins.

No model is fitted. A conditional issuer-linked analytical admission is not a
proof of a permanent historical identifier, a point-in-time universe or trade
price admission. Unknown correspondence is quarantined, never guessed.
"""
from pathlib import Path
from datetime import datetime,timezone,timedelta
import csv,json,hashlib,re,gzip,io
from collections import Counter,defaultdict
from difflib import SequenceMatcher

ROOT=Path(__file__).resolve().parents[3]
DATA=ROOT/'data/release_v1/identity'
OUT=ROOT/'research/data_release_v1/identity'
BASE='2007-01-01';END='2022-01-01'

# Facts below are primary-source excerpts, not prediction-time features.
ALIASES={
 'ABC':('COR','0001140859','2023-08-30','https://www.cencora.com/newsroom/amerisourcebergen-becomes-cencora'),
 'ANTM':('ELV','0001156039','2022-06-28','https://www.elevancehealth.com/newsroom/elevance-health-rings-in-rebrand-with-nyse-opening-bell'),
 'PKI':('RVTY','0000031791','2023-05-16','https://ir.revvity.com/news/investor-news/news-details/2023/Launching-Revvity-A-Scientific-Solutions-Company-Powering-Innovation-from-Discovery-to-Cure/default.aspx'),
 'WLTW':('WTW','0001140536','2022-01-10','https://investors.wtwco.com/news-releases/news-release-details/willis-towers-watson-announces-nasdaq-ticker-symbol-change-wltw'),
 'FB':('META','0001326801','2022-06-09','https://investor.atmeta.com/investor-news/press-release-details/2022/Meta-Platforms-Inc.-to-Change-Ticker-Symbol-to-META-on-June-9/default.aspx'),
 'VIAC':('PARA','0000813828','2022-02-17','https://ir.paramount.com/node/67291/html'),
 'BLL':('BALL','0000009389','2022-05-10','https://www.ball.com/our-company/ball-stories/ticker-symbol-changed-to-ball'),
 'NLOK':('GEN','0000849399','2022-11-08','https://www.sec.gov/Archives/edgar/data/849399/000110465922115277/tm2229813d1_8k.htm'),
 'FBHS':('FBIN','0001519751','2022-12-15','https://ir.fbin.com/investor-faqs'),
 'RE':('EG','0001095073','2023-07-10','https://investors.everestglobal.com/news/news-details/2023/Everest-Re-Group-to-Hold-Second-Quarter-2023-Earnings-Conference-Call-on-Thursday-July-27-2023/default.aspx'),
 'GPS':('GAP','0000039911','2024-08-22','https://investors.gapinc.com/press-releases/news-details/2024/Gap-Inc.-To-Change-Ticker-Symbol-to-GAP-on-August-22-To-Report-Second-Quarter-Fiscal-2024-Results-on-August-29/default.aspx'),
 'ADS':('BFH','0001101215','2022-04-04','https://www.sec.gov/Archives/edgar/data/1101215/000110121523000049/bfh-20221231.htm'),
}
EXPLICIT_CIK={'XOM':'0000034088','BLK':'0001364742','APA':'0000006769','BK':'0001390777','AVB':'0000915912','AIV':'0000922864','BHF':'0001685040'}
FIRST={
 'AIV':('2020-12-15','https://www.sec.gov/Archives/edgar/data/1820878/000119312520317477/d772672dex991.htm','Post-AIRC-separation Aimco scope only; earlier source anomaly excluded, reset warmup'),
 'VIAC':('2019-12-05','https://www.sec.gov/Archives/edgar/data/813828/000119312519306227/d843789d8a12b.htm','Post-CBS/Viacom combined ClassB only; preceding CBS/VIAB are not a silent rename'),
 'DXC':('2017-04-03','https://www.sec.gov/Archives/edgar/data/1688568/000168856818000036/dxcfy1810-k.htm','Post-CSC/HPES combination regular-way only; no CSC prehistory join'),
 'LIN':('2018-10-31','https://www.sec.gov/Archives/edgar/data/1707925/000119312518313073/d643979dex992.htm','Post-Praxair/Linde combination only; prehistory and subsequent parent reorganization require separate issuer bridges'),
 'LHX':('2019-07-01','https://www.sec.gov/Archives/edgar/data/202058/000114036119012139/ex99_1.htm','Post-Harris/L3 combination; reset earlier Harris warmup'),
 'TT':('2020-03-02','https://www.sec.gov/Archives/edgar/data/1466258/000114036120004470/nc10009348x1_ex99-1.htm','Post-industrial-separation Trane scope only; earlier IR scope excluded conservatively'),
 'IR':('2020-03-02','https://www.sec.gov/Archives/edgar/data/1466258/000114036120004470/nc10009348x1_ex99-1.htm','Post-GardnerDenver/industrial combination scope; former IR belonged to different retained parent'),
 'DOW':('2019-04-02','https://www.sec.gov/Archives/edgar/data/1751788/000119312519095067/d716962dex991.htm','Regular-way new Dow only; when-issued excluded'),
 'CTVA':('2019-06-03','https://www.sec.gov/Archives/edgar/data/1755672/000119312519163314/d753864dex991.htm','Regular-way Corteva only; when-issued excluded'),
 'OTIS':('2020-04-03','https://www.sec.gov/Archives/edgar/data/1781335/000114036120007885/nc10010458x4_ex99-1.htm','Regular-way standalone Otis only; when-issued excluded'),
 'CARR':('2020-04-03','https://www.sec.gov/Archives/edgar/data/101829/000114036120005677/nc10009877x2_ex99-1.htm','Regular-way standalone Carrier only; when-issued excluded'),
 'OGN':('2021-06-03','https://www.sec.gov/Archives/edgar/data/1821825/000182182521000005/R26.htm','Regular-way standalone Organon only; when-issued excluded'),
 'FOX':('2019-03-19','https://www.sec.gov/Archives/edgar/data/1754301/000119312519079678/d721949d8k.htm','New Fox ClassB regular-way; older FOX was 21CF, not this issuer'),
 'FOXA':('2019-03-19','https://www.sec.gov/Archives/edgar/data/1754301/000119312519079678/d721949d8k.htm','New Fox ClassA regular-way; older FOXA was 21CF, not this issuer'),
 'AAL':('2013-12-09','https://americanairlines.gcs-web.com/faqs','AMR equity cancelled and LCC exchange; do not attach pre-merger LCC prices to AMR facts'),
 'DD':('2019-06-03','https://www.sec.gov/Archives/edgar/data/1666700/000119312519163322/d715311dex991.htm','Post-separations DD; prior DowDuPont/HistoricalDuPont not silently joined'),
 'RTX':('2020-04-03','https://www.sec.gov/Archives/edgar/data/101829/000010182921000008/rtx-20201231.htm','Post-UTC distributions/Raytheon merger; reset historical feature warmup'),
 'HWM':('2020-04-01','https://www.sec.gov/Archives/edgar/data/4281/000110465920044246/tm2015195d1_ex99-1.htm','Post-Arconic separation retained parent; pre-separation row scope excluded conservatively'),
 'HPE':('2015-11-02','https://www.sec.gov/Archives/edgar/data/47217/000119312515368382/d86365d8k.htm','First regular-way HPE after separation'),
 'HPQ':('2015-11-02','https://www.sec.gov/Archives/edgar/data/47217/000119312515368382/d86365d8k.htm','HPQ post-HPE separation scope; pre-separation feature warmup excluded conservatively'),
 'KHC':('2015-07-06','https://www.sec.gov/Archives/edgar/data/1545158/000119312515244355/d36612dex991.htm','Post-merger KHC; KRFT included cash consideration, not a silent rename'),
 'WLTW':('2016-01-05','https://www.sec.gov/Archives/edgar/data/1140536/000119312516420642/d113564d8k.htm','Post-Willis/TowersWatson combination; preceding WSH or TW not the same named combined scope'),
 'GOOG':('2014-04-03','https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2014-24','GOOG ClassC starts; earlier ticker GOOG represented ClassA'),
 'UA':('2016-04-08','https://www.sec.gov/Archives/edgar/data/1336917/000133691716000068/exhibit991march162016.htm','ClassC first issuance/trading; pre-issue UA was ClassA, not this security'),
 'BHF':('2017-08-07','https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2017-155','Regular-way BHF starts; early cents series or when-issued history excluded'),
}
CLASS={'GOOG':'CLASS_C','GOOGL':'CLASS_A','UA':'CLASS_C','UAA':'CLASS_A','BRK.B':'CLASS_B','BF.B':'CLASS_B','FOX':'CLASS_B','FOXA':'CLASS_A','NWS':'CLASS_B','NWSA':'CLASS_A','VIAC':'CLASS_B','FB':'CLASS_A','AIV':'CLASS_A'}


def dump(p,d):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def readcsv(p):return list(csv.DictReader(p.open(encoding='utf8',newline='')))
def normticker(t):return t.upper().replace('.','-').replace(' ','-')
def normname(s):
    words=re.sub('[^A-Z0-9 ]',' ',s.upper()).split()
    return ' '.join(sorted(x for x in words if x not in {'INC','INCORPORATED','CORP','CORPORATION','CO','COMPANY','PLC','LTD','LIMITED','THE','HOLDINGS','HOLDING','GROUP','DE','COMMON','STOCK'}))
def csvout(p,rows,cols=None):
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open('w',encoding='utf8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=cols or list(rows[0]));w.writeheader();w.writerows(rows)


def main():
    DATA.mkdir(parents=True,exist_ok=True);OUT.mkdir(parents=True,exist_ok=True)
    quality=readcsv(ROOT/'research/iterations/data_bottlenecks_20261117/series_quality.csv')
    assert len(quality)==634
    mapping={x['ticker']:x for x in readcsv(ROOT/'data/first_research_us/fundamental_inputs/issuer_mapping_candidates.csv')}
    recovered_path=OUT/'recovered_current_issuer_candidates.json'
    recovered_map={x['source_symbol']:x['issuer_cik'] for x in json.loads(recovered_path.read_text(encoding='utf8')).get('candidates',[]) if not x['download_status'].startswith('download_failed')} if recovered_path.exists() else {}
    # Six series unavailable in the earlier snapshot still require a release
    # decision; fresh aliases may restore them. Preserve all original 634.
    present={q['ticker'] for q in quality}
    quality += [{'ticker':s,'panel_source':'previously_unavailable_505_candidate','no_price_membership_overlap':'False'} for s in sorted(set(mapping)-present)]
    submissions={};source_files={}
    directories=[ROOT/'data/first_research_us/fundamental_inputs/raw_sec/submissions',ROOT/'data/iterations/data_bottlenecks_20261117/identity_sources',DATA/'source_submissions_new']
    for directory in directories:
        for p in sorted(directory.glob('CIK*.json')):
            if p.name.endswith('.meta.json'):continue
            try:d=json.loads(p.read_text(encoding='utf8'))
            except (ValueError,UnicodeError):continue
            if 'filings' not in d:continue
            cik=str(d['cik']).zfill(10);submissions[cik]=d;source_files[cik]=p
    provider_bytes=(ROOT/'data/release_v1/prices/provider_metadata.csv').read_bytes()
    (DATA/'provider_metadata_snapshot.csv').write_bytes(provider_bytes)
    meta=list(csv.DictReader(io.StringIO(provider_bytes.decode('utf8'))))
    metas=defaultdict(list)
    for m in meta:metas[normticker(m['requested_ticker'])].append(m)
    master=[];links=[];aliasrows=[];decisions=[]
    for q in quality:
        symbol=q['ticker'];provider=ALIASES.get(symbol,(symbol,))[0]
        if symbol in {'VIAC'}:provider=symbol  # Do not query today's colliding PARA.
        if symbol in {'BF.B','BRK.B'}:provider=normticker(symbol)
        cik=EXPLICIT_CIK.get(symbol,ALIASES.get(symbol,('',mapping.get(symbol,{}).get('cik','')))[1] if symbol in ALIASES else mapping.get(symbol,{}).get('cik','')) or recovered_map.get(symbol,'')
        sec=submissions.get(cik,{})
        choices=[x for x in meta if normticker(x.get('symbol',''))==normticker(provider)
                 and normticker(x['requested_ticker']) in {normticker(provider),normticker(symbol)}]
        if not choices:choices=metas.get(normticker(provider),[])
        choices=sorted(choices,key=lambda x:(x.get('snapshot')=='old_yahoo',x.get('raw_file','')))
        m=choices[0] if choices else {}
        if not m and provider==symbol:
            matches=[d for d in meta if normticker(d['requested_ticker'])==normticker(symbol)]
            m=matches[-1] if matches else {}
        current_names=[sec.get('name','')]+[x.get('name','') for x in sec.get('formerNames',[])]
        pname=m.get('longName') or m.get('shortName') or ''
        score=max([SequenceMatcher(None,normname(pname),normname(n)).ratio() for n in current_names] or [0.]) if pname else 0.
        primary_alias=symbol in ALIASES
        sec_tickers={normticker(t) for t in sec.get('tickers',[])}
        ticker_match=normticker(provider) in sec_tickers or primary_alias
        historic_override=symbol in {'XOM','BLK','APA'}
        if historic_override and sec and m: ticker_match=True
        provider_symbol_matches=normticker(m.get('symbol',''))==normticker(provider)
        sourceproof=bool(sec and ticker_match and m and provider_symbol_matches and m.get('currency')=='USD' and m.get('instrumentType')=='EQUITY')
        historical_filing_dates=sorted(x for x in sec.get('filings',{}).get('recent',{}).get('filingDate',[]) if x<END)
        historical_archive_files=[x for x in sec.get('filings',{}).get('files',[]) if x.get('filingFrom','9999')<END]
        # The SEC index is explicit about archived ranges. A missing pre2022
        # row in the latest 1000 is not evidence of a missing historical issuer.
        historical_evidence=bool(historical_filing_dates or historical_archive_files)
        name_ok=score>=.7 or (symbol=='APA' and historic_override)
        identity_ok=sourceproof and name_ok and historical_evidence
        start=BASE;start_reason='analysis_period_start; current-source issuer linkage conditional, no historical permanence proof'
        if m.get('firstTradeDate'):
            ipo=(datetime(1970,1,1,tzinfo=timezone.utc)+timedelta(seconds=int(float(m['firstTradeDate'])))).date().isoformat()
            if ipo>start:start=ipo;start_reason='provider_firstTradeDate_lower_bound_not_independent_IPO_evidence'
        if symbol in FIRST and FIRST[symbol][0]>start:start=FIRST[symbol][0];start_reason=FIRST[symbol][2]
        provider_bound=start
        if start>=END:identity_ok=False
        reasons=[]
        if not cik:reasons.append('issuer_cik_unresolved')
        if cik and not sec:reasons.append('SEC_primary_submission_missing')
        if cik and sec and not historical_evidence:reasons.append('SEC_pre2022_filing_span_missing')
        if start>=END:reasons.append('security_first_trade_bound_after_analytical_period')
        if not m:reasons.append('provider_security_metadata_missing')
        if m and not sourceproof:reasons.append('SEC_provider_symbol_type_or_currency_unmatched')
        if m and not name_ok:reasons.append('issuer_provider_name_conflict')
        if q['no_price_membership_overlap']=='True':reasons.append('no_price_membership_overlap_in_original_snapshot')
        if symbol=='CTRA':identity_ok=False;reasons.append('known_source_identity_merger_and_price_conflict_unresolved')
        if symbol=='ADCT':identity_ok=False;reasons.append('current_ADCT_IPO2020_not_historical_registry_ADCT2007')
        if symbol=='FB' and m.get('symbol')!='META':identity_ok=False;reasons.append('old_FB_source_not_Meta; require named_META_snapshot')
        if symbol=='AIV':reasons.append('original_recovered_price_drop_unexplained; price_gate_must_revalidate_fresh_source')
        if symbol=='BHF':reasons.append('pre_regular_way_BHF_history_excluded; post_start_price_source_still_requires_gate')
        if start>=END:start=BASE # Entire analysis interval quarantined, not a reversed interval.
        security=f'US.CIK{cik}.{CLASS.get(symbol,"COMMON")}' if cik else 'UNRESOLVED.REGISTRY.'+symbol
        status='conditional_SEC_provider_issuer_link' if identity_ok else 'quarantined_identity_correspondence'
        if identity_ok and primary_alias:status='primary_alias_and_SEC_provider_link'
        if identity_ok and historic_override:status='primary_predecessor_CIK_and_provider_link'
        row={'source_symbol':symbol,'security_id':security,'issuer_cik':cik,'provider_symbol':provider,'valid_from':start,'valid_to_exclusive':END,
             'identity_admitted':identity_ok,'analytical_admitted':identity_ok,'execution_admitted':False,'evidence_status':status,
             'exclusion_reason':';'.join(reasons),'share_class':CLASS.get(symbol,'COMMON_UNCLASSIFIED'),
             'requires_price_gate':True,'historical_continuity_proven':False,'first_trade_bound_reason':start_reason,
             'provider_or_primary_lower_bound':provider_bound,
             'SEC_name':sec.get('name',''),'provider_name':pname,'name_similarity':round(score,6),'SEC_ticker_match':ticker_match,
             'provider_reported_symbol':m.get('symbol',''),'provider_symbol_matches':provider_symbol_matches,'provider_currency':m.get('currency',''),'provider_instrument_type':m.get('instrumentType',''),
             'SEC_source_file':source_files[cik].relative_to(ROOT).as_posix() if cik in source_files else '',
             'SEC_source_sha256':sha(source_files[cik]) if cik in source_files else '',
             'SEC_pre2022_filing_count_in_snapshot':len(historical_filing_dates),
             'SEC_pre2022_first_filing_in_snapshot':historical_filing_dates[0] if historical_filing_dates else '',
             'SEC_pre2022_last_filing_in_snapshot':historical_filing_dates[-1] if historical_filing_dates else '',
             'SEC_archive_ranges_pre2022':json.dumps(historical_archive_files,separators=(',',':')),
             'pre2022_issuer_evidence_present':historical_evidence,
             'provider_source_file':m.get('raw_file',''),'source_group':q['panel_source'],
             'provider_metadata_snapshot_sha256':hashlib.sha256(provider_bytes).hexdigest(),
             'identity_link_method':'SEC-primary + current-HF-CIK + provider symbol/type/name; current-source conditional' if symbol in recovered_map else 'SEC-primary + existing-CIK/explicit-primary-alias + provider symbol/type/name; current-source conditional',
             'membership_publication_asof_verified':False,'signal_universe':'provider/registry_candidate_only_until_separate_universe_gate'}
        # The predecessor fact issuer is time-bounded while the stock lineage
        # stays class-sensitive. Do not carry parent facts across an unchecked
        # legal successor boundary.
        segments=[(start,END,cik)]
        if symbol=='APA':segments=[(start,'2021-03-02','0000006769'),('2021-03-02',END,'0001841666')]
        if symbol in {'GOOG','GOOGL'}:
            segments=[(start,'2015-10-05','0001288776'),('2015-10-05',END,'0001652044')]
        master.append(row)
        for lo,hi,ic in segments:
            if lo>=hi:continue
            links.append({'source_symbol':symbol,'security_id':security,'issuer_cik':ic,'valid_from':lo,'valid_to_exclusive':hi,'identity_admitted':identity_ok,
                          'fundamental_join_rule':'fact_available_date and signal must fall in link interval; do not bridge an unavailable predecessor fact automatically',
                          'historical_continuity_proven':False,'evidence_status':status})
        if symbol in ALIASES:
            successor,ic,effective,url=ALIASES[symbol]
            aliasrows.extend([{'source_symbol':symbol,'observed_symbol':symbol,'provider_lookup':provider,'issuer_cik':cik,'valid_from':start,'valid_to_exclusive':effective,'primary_url':url,'event_type':'ticker_alias_forensic_not_predictor'},
                              {'source_symbol':symbol,'observed_symbol':successor,'provider_lookup':provider,'issuer_cik':cik,'valid_from':effective,'valid_to_exclusive':'','primary_url':url,'event_type':'ticker_alias_forensic_not_predictor'}])
        decisions.append({'source_symbol':symbol,'identity_status':status,'admitted_from':start if identity_ok else None,'reasons':reasons,'start_reason':start_reason,'price_admission_is_separate':True})
    # Registry aliases can be hindsight normalized. Preserve actual observed
    # ticker intervals separately from provider lookup keys.
    more_aliases={
        'ANTM':[('WLP',BASE,'2014-12-03','https://www.miaxglobal.com/sites/default/files/alert-files/WLP_NameSymbol_change_ANTM.pdf'),('ANTM','2014-12-03','2022-06-28',ALIASES['ANTM'][3]),('ELV','2022-06-28','',ALIASES['ANTM'][3])],
        'NLOK':[('SYMC',BASE,'2019-11-05','https://www.sec.gov/Archives/edgar/data/849399/000110465919059239/tm1921662d1_8k.htm'),('NLOK','2019-11-05','2022-11-08',ALIASES['NLOK'][3]),('GEN','2022-11-08','',ALIASES['NLOK'][3])],
        'GOOGL':[('GOOG',BASE,'2014-04-03','https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2014-24'),('GOOGL','2014-04-03','','https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2014-24')],
        'GOOG':[('GOOG','2014-04-03','','https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2014-24')],
        'UA':[('UA.C','2016-04-08','2016-12-07','https://www.sec.gov/Archives/edgar/data/1336917/000133691716000068/exhibit991march162016.htm'),('UA','2016-12-07','','https://www.sec.gov/Archives/edgar/data/1336917/000133691716000116/november282016form8-k.htm')],
        'UAA':[('UA',BASE,'2016-12-07','https://www.sec.gov/Archives/edgar/data/1336917/000133691716000116/november282016form8-k.htm'),('UAA','2016-12-07','','https://www.sec.gov/Archives/edgar/data/1336917/000133691716000116/november282016form8-k.htm')]
    }
    bysymbol={x['source_symbol']:x for x in master}
    for symbol,intervals in more_aliases.items():
        aliasrows=[x for x in aliasrows if x['source_symbol']!=symbol]
        for observed,lo,hi,url in intervals:
            aliasrows.append({'source_symbol':symbol,'observed_symbol':observed,'provider_lookup':bysymbol[symbol]['provider_symbol'],'issuer_cik':bysymbol[symbol]['issuer_cik'],'valid_from':lo,'valid_to_exclusive':hi,'primary_url':url,'event_type':'ticker_alias_forensic_not_predictor'})
    csvout(DATA/'security_master.csv',master)
    csvout(DATA/'issuer_links.csv',links)
    csvout(DATA/'provider_aliases.csv',[{'source_symbol':x['source_symbol'],'provider_symbol':x['provider_symbol'],'issuer_cik':x['issuer_cik'],'valid_from':x['valid_from'],'identity_admitted':x['identity_admitted'],'evidence_status':x['evidence_status']} for x in master])
    csvout(DATA/'symbol_alias_intervals.csv',aliasrows)
    source_register=[{'issuer_cik':ic,'url':f'https://data.sec.gov/submissions/CIK{ic}.json','local_file':p.relative_to(ROOT).as_posix(),'sha256':sha(p),'access_scope':'current SEC submissions snapshot; pre2022 filings list examined, not historical metadata vintage','read_status':'parsed metadata and recent filing dates, not full filing text','captured_file_mtime_utc':datetime.fromtimestamp(p.stat().st_mtime,timezone.utc).isoformat()} for ic,p in sorted(source_files.items())]
    dump(OUT/'SEC_source_register.json',source_register)
    dump(OUT/'case_decisions.json',{'scope':'Row-level identities and interval decisions, never selection by model performance','cases':decisions})
    prior_case_path=ROOT/'research/iterations/data_identity_20261117/named_identity_cases.json'
    prior_cases=json.loads(prior_case_path.read_text(encoding='utf8'))
    dump(OUT/'primary_case_register.json',{'aliases':ALIASES,'independent_start_boundaries':FIRST,
        'issuer_transitions':[
            {'source_symbol':'APA','predecessor_cik':'0000006769','successor_cik':'0001841666','first_successor_trading_date':'2021-03-02','source':'https://www.sec.gov/Archives/edgar/data/1841666/000119312521204668/d176801ds3asr.htm','scope':'1:1 holding reorganization; separate reporting availability gate required'},
            {'source_symbols':['GOOG','GOOGL'],'predecessor_cik':'0001288776','successor_cik':'0001652044','effective_after_close':'2015-10-02','first_successor_trading_date':'2015-10-05','source':'https://www.sec.gov/Archives/edgar/data/1652044/000119312515336577/d82837d8k12b.htm','scope':'equivalent corresponding share classes; does not create GOOGClassC before2014'}],
        'previously_read_primary_case_records':prior_cases,'previous_case_file':prior_case_path.relative_to(ROOT).as_posix(),'previous_case_file_sha256':sha(prior_case_path),
        'read_status':'relevant primary indexed excerpts and previously read local primary case records; not a full audit of every filing','late_documents':'Forensic identity references only, not historical decision features'})
    summary={'status':'built_identity_components_for_release','source_series':len(master),'unique_internal_security_ids':len({x['security_id'] for x in master}),
             'identity_components_admitted':sum(x['identity_admitted'] for x in master),'identity_components_quarantined':sum(not x['identity_admitted'] for x in master),
             'evidence_counts':dict(Counter(x['evidence_status'] for x in master)),'issuer_link_intervals':len(links),'alias_intervals':len(aliasrows),
             'price_gate_required_for_every_admitted_identity':True,'global_execution_admitted':False,'global_PIT_universe_certified':False,
             'admission_definition':'SEC/provider issuer and class correspondence with explicit bounds and unresolved continuity caveat; not a permanent global security identifier or proof of historical ticker/publication timeline.',
             'models_fitted':0,'source_CIKs':len(submissions),'derived_period':[BASE,END]}
    dump(OUT/'summary.json',summary)
    inputs=[ROOT/'research/iterations/data_bottlenecks_20261117/series_quality.csv',ROOT/'data/first_research_us/fundamental_inputs/issuer_mapping_candidates.csv',DATA/'provider_metadata_snapshot.csv',Path(__file__).resolve()]
    if recovered_path.exists():inputs.append(recovered_path)
    dump(OUT/'build_manifest.json',{'built_utc':datetime.now(timezone.utc).isoformat(),'input_versions':[{'file':p.relative_to(ROOT).as_posix(),'sha256':sha(p),'bytes':p.stat().st_size} for p in inputs],'outputs':[{'file':p.relative_to(ROOT).as_posix(),'sha256':sha(p),'bytes':p.stat().st_size} for p in sorted(DATA.glob('*.csv'))],'source_register':'research/data_release_v1/identity/SEC_source_register.json','models_fitted':0})
    print(json.dumps(summary))


if __name__=='__main__':main()
