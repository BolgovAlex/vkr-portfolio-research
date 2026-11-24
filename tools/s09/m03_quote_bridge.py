"""Create source-pinned valuation candidates on original securities, never execution rows."""
import argparse
import csv
from collections import Counter
from datetime import datetime
from decimal import Decimal as D, ROUND_HALF_UP
from hashlib import sha256
import io
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'research/completion/m03_quote_bridge'
SOURCES=OUT/'sources'
END='2019-04-01'
CENT=D('.01')


def cents(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def read(provider,symbol,start):
    path=SOURCES/f'{provider}_{symbol}_{start}.json'
    payload=path.read_bytes()
    obj=json.loads(payload)
    assert (obj['provider'],obj['symbol'],obj['start'])==(provider,symbol,start)
    fields=csv.reader(io.StringIO('\n'.join(line for _,line in obj['kept'])))
    data={}
    for i,row in enumerate(fields):
        if provider=='nasdaq':
            mmdd,close,volume,opened,high,low=row
            stamp=datetime.strptime(mmdd,'%m/%d/%Y').date().isoformat()
            values=tuple(D(text.removeprefix('$')) for text in (opened,high,low,close))
            volume=int(volume.replace(',',''))
        else:
            stamp,opened,high,low,close,_,volume=row
            values=tuple(D(text) for text in (opened,high,low,close))
            volume=int(D(volume))
        assert stamp not in data and obj['start']<=stamp<=obj['end']
        assert min(values)>0 and values[1]>=max(values[0],values[3]) and values[2]<=min(values[0],values[3])
        data[stamp]={'ohlc':values,'close':cents(values[3]),'vol':volume,'line':obj['kept'][i][0]}
    provenance={'file':path.name,'sha256':sha256(payload).hexdigest(),'source_url':obj['source_url'],
                'git_blob_sha1':obj['git_blob_sha1']}
    return data, provenance


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--calendar',type=Path,default=ROOT/'data/long_history/market/sessions.csv')
    p.add_argument('--cta',type=Path,default=ROOT/'research/data_foundation/sources/cta_summary_all_rows.csv.gz')
    p.add_argument('--check',action='store_true')
    args=p.parse_args()
    from gzip import open as gzip_open
    with args.calendar.open(newline='') as f:
        sessions={row['date'] for row in csv.DictReader(f)}
    with gzip_open(args.cta,'rt',newline='') as f:
        cta={(row['next_scheduled_session'],row['security_id']):D(row['cta_consolidated_close_usd'])
             for row in csv.DictReader(f) if row['cta_consolidated_close_usd']}
    output=[]; comparisons={}; proven={}; conflicts=[]

    def add(ticker,cusip,date,quote,source,basis,multiplier=D(1),witness=None):
        assert date in sessions and quote['vol']>0 and cents(quote['ohlc'][3]*multiplier)>0
        output.append({'date':date,'security_id':'CUSIP.'+cusip,'ticker':ticker,
                       'nominal_close_usd':str(cents(quote['ohlc'][3]*multiplier)),
                       'observed_source_close_usd':str(quote['ohlc'][3]),'nominal_multiplier':str(multiplier),
                       'source_volume':quote['vol'],'source_file':source['file'],'source_line':quote['line'],
                       'source_blob_sha1':source['git_blob_sha1'],'witness_close_usd':str(witness) if witness else '',
                       'price_basis':basis,'scope':'valuation_only','execution_allowed':False})
        proven[source['file']]=source

    for symbol,cusip,target,begin in [('PFG','74251V102','2017-12-18','2017-12-14'),
                                      ('XEL','98389B100','2018-06-08','2018-06-06')]:
        nasdaq,n=read('nasdaq',symbol,begin); yahoo,y=read('yahoo',symbol,begin)
        proven[y['file']]=y
        assert set(nasdaq)==set(yahoo) and len(nasdaq)==5
        carry=yahoo[target]; before=yahoo[max(d for d in yahoo if d<target)]
        assert carry['vol']==0 and len(set(carry['ohlc']))==1 and carry['close']==before['close']
        assert all(nasdaq[date]['close']==yahoo[date]['close'] for date in nasdaq if date!=target)
        add(symbol,cusip,target,nasdaq[target],n,'nasdaq_archive_positive_volume_vs_yahoo_carry')
        comparisons[symbol]={'matching_adjacent_closes':4,'rejected_zero_volume_yahoo':str(carry['close'])}

    # Both frozen feeds have the same regular-way close to a cent in the admitted rows.
    pairs=[('PNR','G7S00T104','2018-04-30','2018-05-01'),('NVT','G6700G107','2018-04-30','2018-05-01'),
           ('DOV','260003108','2018-05-08','2018-05-09'),('GTX','366505105','2018-09-28','2018-10-01'),
           ('HON','438516106','2018-09-28','2018-10-29'),('REZI','76118Y104','2018-10-26','2018-10-29'),
           ('HSIC','806407102','2019-02-07','2019-02-08'),('FMC','302491303','2019-03-01','2019-03-04')]
    for symbol,cusip,begin,first in pairs:
        nasdaq,n=read('nasdaq',symbol,begin); yahoo,y=read('yahoo',symbol,begin)
        proven[y['file']]=y
        relevant={d for d in sessions if first<=d<=END}
        assert all(date in nasdaq and date in yahoo for date in relevant), symbol
        matched=0
        for date in sorted(relevant):
            if not nasdaq[date]['vol'] or not yahoo[date]['vol'] or nasdaq[date]['close']!=yahoo[date]['close']:
                conflicts.append({'ticker':symbol,'date':date,'nasdaq':str(nasdaq[date]['close']),
                                  'yahoo':str(yahoo[date]['close']),'vol':[nasdaq[date]['vol'],yahoo[date]['vol']]})
                continue
            add(symbol,cusip,date,nasdaq[date],n,'two_frozen_feeds_same_cent',witness=yahoo[date]['close'])
            matched+=1
        comparisons[symbol]={'expected':len(relevant),'matching_nominal_closes':matched,
                             'first_expected_session':first}
        if symbol in ('PNR','NVT'):
            assert nasdaq[first]['close']=={'PNR':D('44.82'),'NVT':D('22.72')}[symbol]
        if symbol=='DOV':
            o,h,l,c=nasdaq[first]['ohlc']; assert cents((h+l)/2)==D('76.56')
        if symbol=='REZI':
            o,h,l,c=nasdaq[first]['ohlc']; assert l<=D('25.80')<=h
        if symbol=='HON':
            o,h,l,c=nasdaq[first]['ohlc']; assert l<=D('143.06')<=h
        if symbol=='HSIC':
            o,h,l,c=nasdaq[first]['ohlc']; assert l<=D('58.91')<=h

    # Apergy's dated APY history is retained in the Yahoo successor archive; June 2020 rows are excluded.
    apy,a=read('yahoo','CHX','2018-04-27')
    assert apy['2018-05-09']['close']==D('40.91') and apy['2018-12-31']['close']==D('27.08')
    o,h,l,c=apy['2018-05-09']['ohlc']; assert cents((h+l)/2)==D('39.81')
    apy_days={day for day in sessions if '2018-05-09'<=day<=END}
    assert apy_days <= apy.keys()
    for day in sorted(apy_days):
        add('APY','03755L104',day,apy[day],a,'original_apy_interval_of_chx_archive')

    # Nasdaq's ALTM archive starts with the merger. This earlier Yahoo interval carries Livent prices in ALTM units.
    lthm,l=read('yahoo','ALTM','2018-10-11')
    ratio=D('2.406')
    benchmarks={'2018-10-11':D('16.97'),'2018-12-31':D('13.80'),'2019-01-02':D('13.99'),
                '2019-03-04':D('12.58'),'2019-03-25':D('12.71')}
    assert all(cents(lthm[day]['ohlc'][3]*ratio)==value for day,value in benchmarks.items())
    lthm_days={day for day in sessions if '2019-03-04'<=day<=END}
    assert lthm_days <= lthm.keys()
    for day in sorted(lthm_days):
        add('LTHM','53814L108',day,lthm[day],l,'conditional_lthm_reversal_of_altm_share_basis',ratio,
            benchmarks.get(day))

    # This sibling interval uses the initial exact-CUSIP CTA price to fix the common pre-REZI convention.
    hon,y=read('yahoo','HON','2018-09-28')
    ratio=D('1.032'); first='2018-10-01'; hon_id='438516106'
    independent=cta[first,'CUSIP.'+hon_id]
    assert independent==D('166.44') and cents(hon[first]['ohlc'][3]*ratio)==independent
    hon_days={day for day in sessions if first<=day<'2018-10-29'}
    assert hon_days<=hon.keys()
    for day in sorted(hon_days):
        add('HON',hon_id,day,hon[day],y,'conditional_pre_rezi_hon_scale_pinned_cta_october_1',ratio,
            independent if day==first else None)

    output.sort(key=lambda row:(row['date'],row['security_id']))
    assert len(output)==len({(row['date'],row['security_id']) for row in output})
    out=io.StringIO(newline=''); writer=csv.DictWriter(out,fieldnames=output[0].keys(),lineterminator='\n')
    writer.writeheader();writer.writerows(output); raw=out.getvalue().encode()
    evidence={'rows':len(output),'scope':'valuation only; no changes to order masks, trading status, rights or cash',
              'source_volume':'archive-basis volume, diagnostic only, especially ALTM and pre-REZI HON',
              'csv_sha256':sha256(raw).hexdigest(),'rows_per_ticker':dict(sorted(Counter(row['ticker'] for row in output).items())),
              'duplicate_sources_overlap':comparisons,'disagreements_excluded':conflicts,'inputs':list(proven.values()),
              'calendar_sha256':sha256(args.calendar.read_bytes()).hexdigest(),'cta_sha256':sha256(args.cta.read_bytes()).hexdigest(),
              'identity_and_anchor_evidence':{
                  'PFG':'https://www.nasdaqtrader.com/TraderNews.aspx?id=dtn2017-37',
                  'XEL':'https://www.nasdaqtrader.com/TraderNews.aspx?id=dtn2017-41',
                  'PNR_NVT':'https://pentair.gcs-web.com/static-files/45224141-93d2-4577-a0fd-8fdb014e36f5',
                  'DOV_APY':['https://investors.dovercorporation.com/static-files/2a4ee6ce-83f4-4e82-9df4-fe95a4571c08',
                             'https://www.sec.gov/Archives/edgar/data/1364742/000021545719006696/us03755l1044_020719.txt',
                             'https://infomemo.theocc.com/infomemos?number=47083','https://www.stocktitan.net/tools/stock-return-calculator/APY'],
                  'HON_GTX':['https://www.sec.gov/Archives/edgar/data/773840/000119312518288474/d584530d8k.htm',
                             'https://www.sec.gov/Archives/edgar/data/1735707/000114420418057305/tv506333_sc13g.htm'],
                  'HON_REZI':['https://investor.honeywell.com/static-files/55c45879-b11b-4342-a7c5-5e5a5a0c1a75',
                              'https://www.sec.gov/Archives/edgar/data/1740332/000093247119005790/resideotechnologiesinc.htm'],
                  'HSIC':'https://s206.q4cdn.com/399858780/files/doc_downloads/IRS-Form-8937.pdf',
                  'FMC_LTHM':['https://www.sec.gov/Archives/edgar/data/1742924/000095010319002911/dp102960_sc13ga.htm',
                             'https://www.sec.gov/Archives/edgar/data/876661/000087666124000021/ruleprovisionnotice.htm',
                             'https://www.stocktitan.net/tools/stock-return-calculator/LTHM',
                             'https://www.schwab.wallst.com/ser/perfMonitor/public/dmFetch.asp?doctag=SERP_C_887_20200304&feed=7276&pageID=C',
                             'https://www.schwab.wallst.com/ser/perfMonitor/marketplace/dmFetch.asp?doctag=SERP_C_890_20200325&feed=7276&pageID=C']},
              'lthm_verified_close_usd':{day:str(value) for day,value in benchmarks.items()}}
    manifest=(json.dumps(evidence,indent=2)+'\n').encode()
    for name,data in [('valuation_marks.csv',raw),('quote_evidence.json',manifest)]:
        path=OUT/name
        if args.check: assert path.read_bytes()==data,path
        else: path.write_bytes(data)
    print(evidence['rows_per_ticker'],len(conflicts),[(item['date'],item['ticker'],item['nasdaq'],item['yahoo']) for item in conflicts][:24])

if __name__=='__main__': main()
