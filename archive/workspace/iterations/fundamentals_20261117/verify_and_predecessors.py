"""Separate reread/source arithmetic checks and a non-stitched predecessor probe."""
from pathlib import Path
from collections import defaultdict,Counter
from datetime import date
import csv,gzip,json,hashlib,math

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/fundamentals_20261117'
DATA=ROOT/'data/iterations/fundamentals_20261117'
RAW=ROOT/'data/first_research_us/fundamental_inputs/raw_sec/companyfacts'


def dump(name,obj):
 (OUT/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')


def main():
 seen=set();n=0;counts=Counter();cases=[];extremes=[]
 with gzip.open(DATA/'monthly_features_long.csv.gz','rt',encoding='utf8') as stream:
  for x in csv.DictReader(stream):
   key=(x['instrument_id'],x['signal_date'],x['feature']);assert key not in seen;seen.add(key)
   value=float(x['value']);expected=float(x['numerator'])/float(x['denominator'])-(1 if x['feature']=='asset_growth_same_filing' else 0)
   assert math.isclose(value,expected,abs_tol=1e-12,rel_tol=1e-12)
   age=(date.fromisoformat(x['signal_date'])-date.fromisoformat(x['period_end'])).days
   assert age==int(x['reporting_age_days']) and 0<=age<=550
   assert x['source_filed']<x['signal_date']<'2022-01-01' and x['available_date']<=x['signal_date']
   assert x['ticker'] not in {'CTRA','FB'} and math.isfinite(value)
   counts[x['feature']]+=1;n+=1
   if abs(value)>10:extremes.append(x)
   if x['ticker'] in {'AAPL','CAT','ADM','TGT'} and x['signal_date']=='2020-11-30':cases.append(x)
 cache={};matched=0
 for x in cases+extremes:
  cik=x['cik']
  if cik not in cache:cache[cik]=json.loads((RAW/f'CIK{cik}.json').read_text(encoding='utf8'))['facts']['us-gaap']
  facts=cache[cik]
  def match(tag,end,start,value):
   values={float(p['val']) for p in facts[tag]['units']['USD'] if p.get('accn')==x['accn'] and p.get('end')==end and p.get('start','')==start and p.get('filed','')<x['signal_date']}
   assert len(values)==1 and math.isclose(next(iter(values)),float(value),rel_tol=1e-12)
  if x['feature']=='asset_growth_same_filing':
   match('Assets',x['period_end'],'',x['numerator']);match('Assets',x['prior_period_end'],'',x['denominator'])
  else:
   match(x['tag'],x['period_end'],x['period_start'],x['numerator']);match('Assets',x['period_end'],'',x['denominator'])
  matched+=1
 dump('independent_checks.json',{'status':'passed','monthly_feature_rows_checked':n,'checks':['unique instrument/month/feature','arithmetic from stored sums','exact reporting age','source filing before signal','availability before signal','age<=550','no2022features','CTRA/FBexcluded'],
  'feature_counts':dict(counts),'source_raw_cases_checked':matched,'large_absolute_values_retained':len(extremes),'large_value_tickers':sorted({x['ticker'] for x in extremes}),'models_fitted':0})
 dump('extreme_value_cases.json',{'policy':'Retained and source-matched, not clipped based on outcomes','cases':extremes})
 predecessors=[]
 for cik,symbol in [('0000034088','XOM'),('0001364742','BLK')]:
  p=DATA/'predecessor_raw'/f'CIK{cik}.json';d=json.loads(p.read_text(encoding='utf8'));groups=defaultdict(lambda:defaultdict(set));dates=[]
  tags=['Assets','StockholdersEquity','NetIncomeLoss','NetCashProvidedByUsedInOperatingActivities']
  tagcounts=Counter()
  for tag in tags:
   for point in d.get('facts',{}).get('us-gaap',{}).get(tag,{}).get('units',{}).get('USD',[]):
    end,filed,start=point.get('end',''),point.get('filed',''),point.get('start','')
    if point.get('form') not in {'10-K','10-K/A'} or not('2005-01-01'<=end<'2022-01-01' and filed and filed<'2022-01-01'):continue
    if tag in {'Assets','StockholdersEquity'}:
     if start:continue
    elif not start or not 330<=(date.fromisoformat(end)-date.fromisoformat(start)).days+1<=400:continue
    groups[(point['accn'],end)][(tag,start)].add(float(point['val']));tagcounts[tag]+=1;dates.append(end)
  cohortcount=0
  for (acc,end),cells in groups.items():
   if len(cells.get(('Assets',''),set()))!=1 or len(cells.get(('StockholdersEquity',''),set()))!=1:continue
   for tag,start in cells:
    if tag=='NetIncomeLoss' and len(cells[(tag,start)])==1 and len(cells.get(('NetCashProvidedByUsedInOperatingActivities',start),set()))==1:cohortcount+=1
  predecessors.append({'ticker_candidate':symbol,'old_cik':cik,'entity_name':d.get('entityName'),'source_url':f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json','sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'pre2022_annual_tag_rows':dict(tagcounts),'coherent_four_tag_annual_versions':cohortcount,'first_period_end':min(dates) if dates else None,'last_period_end':max(dates) if dates else None,'integration_status':'separate_predecessor_probe_not_stitched_to_current_security'})
 dump('predecessor_probe.json',{'status':'two_free_historical_companyfacts_received','cases':predecessors,'identity_evidence_links':['https://www.sec.gov/Archives/edgar/data/2115436/000119312526291990/d71068d8k12b.htm','https://www.sec.gov/Archives/edgar/data/1364742/000119312524230229/d871701dex51.htm'],'scope':'Separate old-issuer data proves accessible history. Price/security continuity and date-effective mapping must be admitted before joining.'})
 print(json.dumps({'checks':'passed','rows':n,'sourcecases':matched,'predecessors':predecessors}))


if __name__=='__main__':main()
