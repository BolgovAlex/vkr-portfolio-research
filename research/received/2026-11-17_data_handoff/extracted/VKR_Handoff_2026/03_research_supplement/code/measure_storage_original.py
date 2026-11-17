import sys, json, hashlib, datetime
from pathlib import Path
sys.path.insert(0, '/workspace/scratch/bc5c30f14ab4/tmp/expansion_pydeps')
import duckdb
import pandas as pd
import numpy as np

ROOT=Path('/workspace/scratch/bc5c30f14ab4')
OUT=ROOT/'global_price_checks'
con=duckdb.connect()
records=[]
def save(name, frame, kind, origin, notes, casts=None):
    con.register('frame_input',frame)
    select='*' if not casts else ', '.join(f'{casts.get(c, chr(34)+c+chr(34))} AS "{c}"' for c in frame.columns)
    con.execute('CREATE OR REPLACE TABLE sample AS SELECT '+select+' FROM frame_input')
    csv=OUT/(name+'.csv'); pq=OUT/(name+'.parquet')
    con.execute("COPY sample TO ? (FORMAT CSV, HEADER TRUE)",[str(csv)])
    con.execute("COPY sample TO ? (FORMAT PARQUET, COMPRESSION ZSTD, COMPRESSION_LEVEL 3, ROW_GROUP_SIZE 122880)",[str(pq)])
    n=len(frame)
    rec={'name':name,'kind':kind,'rows':n,'columns':len(frame.columns),'schema':con.execute('DESCRIBE sample').fetchall(),'origin':origin,'csv_bytes':csv.stat().st_size,'parquet_zstd3_bytes':pq.stat().st_size,'csv_bytes_per_row':csv.stat().st_size/n,'parquet_bytes_per_row':pq.stat().st_size/n,'notes':notes}
    records.append(rec)
    return rec

p=ROOT/'prices_samples/eodhd_aapl.response'; raw=json.loads(p.read_text()); df=pd.DataFrame(raw)
df.insert(0,'instrument_id',1)
casts={'date':'CAST(date AS DATE)','volume':'CAST(volume AS BIGINT)'}
for c in ['open','high','low','close','adjusted_close']:casts[c]=f'CAST({c} AS DOUBLE)'
save('actual_aapl_daily_1990_2026',df,'actual_download_reencoded','https://eodhd.com/api/eod/AAPL.US?api_token=demo&from=1990-01-01&to=2026-11-12&fmt=json','9285 real downloaded observations, one instrument. Source JSON '+str(p.stat().st_size)+' bytes; min/max '+df.date.min()+'/'+df.date.max()+'. One-symbol sample does not establish global coverage or general compression.',casts)
facts=json.loads((ROOT/'expansion_work/apple_companyfacts.json').read_text()); rows=[]
for tax,tags in facts['facts'].items():
    for tag,item in tags.items():
        for unit,obs in item['units'].items():
            for o in obs:
                r={'cik':int(facts['cik']),'taxonomy':tax,'tag':tag,'unit':unit}
                r.update({k:o.get(k) for k in ['start','end','val','accn','fy','fp','form','filed','frame']})
                rows.append(r)
f=pd.DataFrame(rows)
casts={c:f'CAST("{c}" AS DATE)' for c in ['start','end','filed']}
casts.update({'val':'CAST(val AS DOUBLE)','fy':'CAST(fy AS INTEGER)'})
save('actual_sec_apple_long_facts',f,'actual_download_reencoded','https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json','All numeric observations preserved, including duplicate-period reports and amendments; not a PIT deduplicated panel. Sample of one company. DOUBLE used only as benchmark storage representation; canonical values/units must retain original precision. Source JSON '+str((ROOT/'expansion_work/apple_companyfacts.json').stat().st_size)+' bytes.',casts)
d=df.set_index(pd.to_datetime(df.date)).sort_index()
m=d.resample('ME').agg({'adjusted_close':'last','volume':'sum','high':'max','low':'min','close':'last','open':'first'})
m['ret_1m']=m.adjusted_close.pct_change();m['ret_3m']=m.adjusted_close.pct_change(3);m['ret_12m']=m.adjusted_close.pct_change(12);m['vol_12m']=m.ret_1m.rolling(12).std();m['instrument_id']=1;m['date']=m.index.date
save('actual_derived_aapl_monthly_10_numeric',m.reset_index(drop=True),'derived_from_actual_price_sample','Same EODHD AAPL download','Storage illustration of 10 numeric monthly columns, not our approved strategy feature matrix; incomplete final month retained only to measure serialization.',{'date':'CAST(date AS DATE)'})
rng=np.random.default_rng(20261113)
ni,nq,nt,nv=250,20,20,2
ii,qq,tt,vv=np.meshgrid(np.arange(ni),np.arange(nq),np.arange(nt),np.arange(nv),indexing='ij')
iv,qv,tv,vv=[x.ravel() for x in [ii,qq,tt,vv]]
ends=pd.date_range('2021-03-31',periods=nq,freq='QE')
f=pd.DataFrame({'cik':iv+1000000,'taxonomy':'us-gaap','tag':['SyntheticMetric%03d'%x for x in tv],'unit':'USD','start':(ends[qv]-pd.Timedelta(days=89)).date,'end':ends[qv].date,'val':rng.lognormal(20,3,size=len(iv)),'accn':['%010d-%02d-%06d'%(a+1000000,21+b//4,b*2+c+1) for a,b,c in zip(iv,qv,vv)],'fy':2021+qv//4,'fp':['Q'+str(x%4+1) for x in qv],'form':np.where(qv%4==3,'10-K','10-Q'),'filed':(ends[qv]+pd.to_timedelta(45+vv*90,unit='D')).date,'frame':None})
save('synthetic_multi_issuer_long_facts',f,'SYNTHETIC_BENCHMARK','numpy RNG seed 20261113','250 issuers x 20 quarters x 20 numeric tags x 2 filings = 200000 long rows. Values random high-entropy DOUBLE; all names/IDs/accessions synthetic. Used to test multi-issuer cardinality, not observed filing coverage.',{'start':'CAST(start AS DATE)','end':'CAST("end" AS DATE)','filed':'CAST(filed AS DATE)'})
ni,nd=100,1000
sid=np.repeat(np.arange(1,ni+1),nd); dates=np.tile(pd.bdate_range('2020-01-01',periods=nd).date,ni)
base=np.exp(4+np.cumsum(rng.normal(0,.02,(ni,nd)),axis=1)).ravel()
pr=pd.DataFrame({'instrument_id':sid,'date':dates,'open':np.round(base,4),'high':np.round(base*(1+rng.uniform(0,.03,len(sid))),4),'low':np.round(base*(1-rng.uniform(0,.03,len(sid))),4),'close':np.round(base*(1+rng.normal(0,.005,len(sid))),4),'adjusted_close':np.round(base*.93,4),'volume':rng.integers(100,100000000,len(sid)),'currency':np.repeat(np.array(['USD','EUR','JPY','RUB','GBP']*20),nd),'source_id':1,'quality_flags':0})
save('synthetic_multi_security_daily',pr,'SYNTHETIC_BENCHMARK','numpy RNG seed 20261113','100 securities x 1000 business dates; synthetic random-walk OHLC rounded to four decimals, random volume, currency/source/quality fields. Business dates are not an actual exchange calendar. One authoritative price representation plus adjusted_close; separate adjustment/events table not included.',{'date':'CAST(date AS DATE)'})
for count in [100,300]:
    base=pd.DataFrame({'instrument_id':np.repeat(np.arange(1,101),100),'month':np.tile(pd.date_range('2015-01-31',periods=100,freq='ME').date,100),'sector_id':np.repeat(np.arange(100)%11,100)})
    vals=rng.normal(size=(10000,count)); vals[rng.random(vals.shape)<.05]=np.nan
    for dtype in ['float32','float64']:
        wide=pd.concat([base,pd.DataFrame(vals.astype(dtype),columns=[f'f_{i:03d}' for i in range(count)])],axis=1)
        save(f'synthetic_monthly_{count}features_{dtype}',wide,'SYNTHETIC_BENCHMARK','numpy RNG seed 20261113','100 instruments x 100 months; independent normally distributed feature values, 5% missing. These are NOT observed securities or returns. Random values are relatively high entropy; actual engineered features can compress differently.',{'month':'CAST(month AS DATE)'})
out={'measured_at':'2026-11-13','engine':'DuckDB '+duckdb.__version__,'settings':{'format':'CSV UTF-8 header; Parquet ZSTD level 3','row_group_size':122880,'all_single_file':True,'includes_schema_footer_and_header':True,'no_packages_installed':True},'measurements':records,'limits':['Not a measure of full-world availability.','Single-file small sample overhead and real feature entropy matter.','No price samples synthetically duplicated to claim empirical world data.','Compression ratios do not estimate PDF/OCR/document corpus sizes.','Parquet compressed disk bytes are not RAM requirements.','Versioned revisions, raw source retention, staging, backups, indexes and model checkpoints must be budgeted separately.']}
(OUT/'storage_measurements.json').write_text(json.dumps(out,ensure_ascii=False,indent=2))
print(json.dumps(out,ensure_ascii=False,indent=2))
