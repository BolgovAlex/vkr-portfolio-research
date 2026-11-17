"""Capacity model for the VKR data warehouse; assumptions, not measured coverage.

Python standard library only. All sizes are decimal bytes/GB/TB.
Run: python storage_estimator.py --output storage_estimates.json
Override scenarios/assumptions with --config config.json.
"""
import argparse, json
from pathlib import Path

DEFAULT = {
    'as_of': '2026-11-13',
    'scope': 'Daily prices; versioned quarterly numeric facts; monthly 200-feature float32 panels; monthly fund holdings; selected source reports. Global scenarios already include US and Russia.',
    'assumptions': {
        'trading_days_per_year':252,
        'periods_per_year':4,
        'raw_metrics':300,
        'fact_versions':3,
        'feature_count':200,
        'feature_dtype_bytes':4,
        'months_per_year':12,
        'price_bytes_per_row':[25,60],
        'long_fact_bytes_per_row':[15,60],
        'monthly_feature_bytes_per_row':[600,1000],
        'holding_bytes_per_row':[30,70],
        'numeric_auxiliary_fraction':0.15,
        'working_space_multiplier':[2,3],
        'source_documents_per_issuer_year':6,
        'compressed_bytes_per_selected_document':[250000,2000000],
        'backup_copies':1,
        'notes':[
            'Byte-per-row ranges are design margins informed by samples, not a measured universal compression ratio.',
            'Average observed years allow IPOs, delistings and missing early history; they do not claim uniform coverage since 1990.',
            'Three numerical versions budget storage; they do not establish that three original vintages are downloadable.',
            '300 normalized raw metric values per quarter is a capacity assumption; real panels are sparse and regional coverage differs.',
            'Numeric auxiliary fraction covers additional reference, event, FX and quality tables only approximately.',
            'Working space multiplier includes the canonical numeric base plus transient copies and experimental extracts; full source documents are added separately.',
            'Selected document size is a planning assumption after storage compression; scanned/image-heavy reports may substantially exceed 2 MB.',
            'monthly_feature_bytes_per_row is calibrated as a design range for 200 float32 features. When changing feature_count or feature_dtype_bytes, revise that disk range separately; matrix RAM changes automatically.',
            'Permanent OCR/text copies, embeddings/vector indexes and model checkpoints are not separately sized.',
            'One backup covers canonical numeric data and raw documents, not reproducible temporary working files.',
            'A complete archive of every form, exhibit, image, news story or intraday trade is outside this finite model.'
        ]
    },
    'scenarios':[
        {'id':'US_RU','label':'US historical S&P universe plus Russia',
         'securities':1750,'issuers':1600,'average_price_years':25,'average_fundamental_years':15,
         'average_feature_years':15,'funds':40,'average_positions_per_fund':150,'average_holdings_years':10},
        {'id':'US_BROAD_RU','label':'Broad US stock history plus Russia; capacity assumption, not complete measured coverage',
         'securities':15000,'issuers':12000,'average_price_years':25,'average_fundamental_years':15,
         'average_feature_years':15,'funds':100,'average_positions_per_fund':500,'average_holdings_years':15},
        {'id':'WORLD_CORE','label':'Core global panel, includes US and Russia',
         'securities':20000,'issuers':16000,'average_price_years':20,'average_fundamental_years':12,
         'average_feature_years':12,'funds':250,'average_positions_per_fund':500,'average_holdings_years':10},
        {'id':'WORLD_WIDE','label':'Broad global historical panel, includes US and Russia',
         'securities':75000,'issuers':50000,'average_price_years':25,'average_fundamental_years':20,
         'average_feature_years':20,'funds':500,'average_positions_per_fund':600,'average_holdings_years':15}
    ]
}

def scale(rows, interval):
    return [round(rows*x) for x in interval]

def calculate(config):
    a=config['assumptions'];out=[]
    for s in config['scenarios']:
        nr={
            'price_rows':s['securities']*s['average_price_years']*a['trading_days_per_year'],
            'long_fact_rows':s['issuers']*s['average_fundamental_years']*a['periods_per_year']*a['raw_metrics']*a['fact_versions'],
            'monthly_feature_rows':s['securities']*s['average_feature_years']*a['months_per_year'],
            'holding_rows':s['funds']*s['average_positions_per_fund']*s['average_holdings_years']*a['months_per_year'],
            'selected_source_documents':s['issuers']*s['average_fundamental_years']*a['source_documents_per_issuer_year']
        }
        layer={
            'prices':scale(nr['price_rows'],a['price_bytes_per_row']),
            'fundamental_versions':scale(nr['long_fact_rows'],a['long_fact_bytes_per_row']),
            'monthly_features':scale(nr['monthly_feature_rows'],a['monthly_feature_bytes_per_row']),
            'fund_holdings':scale(nr['holding_rows'],a['holding_bytes_per_row'])
        }
        canonical=[round(sum(v[i] for v in layer.values())*(1+a['numeric_auxiliary_fraction'])) for i in [0,1]]
        working=[round(canonical[i]*a['working_space_multiplier'][i]) for i in [0,1]]
        docs=scale(nr['selected_source_documents'],a['compressed_bytes_per_selected_document'])
        online=[working[i]+docs[i] for i in [0,1]]
        backup=[round((canonical[i]+docs[i])*a['backup_copies']) for i in [0,1]]
        total=[online[i]+backup[i] for i in [0,1]]
        dense=nr['monthly_feature_rows']*a['feature_count']*a['feature_dtype_bytes']
        out.append({**s,'counts':nr,'layer_bytes':layer,'canonical_numeric_bytes':canonical,
            'working_numeric_bytes':working,'raw_document_bytes':docs,'online_total_bytes':online,
            'backup_bytes':backup,'total_including_backup_bytes':total,
            'dense_monthly_feature_matrix_bytes':dense,
            'dense_daily_features_bytes_if_materialized':s['securities']*s['average_feature_years']*a['trading_days_per_year']*a['feature_count']*a['feature_dtype_bytes']})
    return {'config':config,'results':out,'units':{'GB':10**9,'TB':10**12,'GiB':2**30},
            'warning':'Computed capacity scenarios, not actual globally acquired datasets and not measured wall time or peak RAM.'}

def main():
    p=argparse.ArgumentParser();p.add_argument('--config',type=Path);p.add_argument('--output',type=Path,default=Path('storage_estimates.json'));a=p.parse_args()
    c=json.loads(a.config.read_text()) if a.config else DEFAULT
    result=calculate(c);a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2))
    for r in result['results']:
        print(r['id'], 'numeric_GB', [round(x/1e9,2) for x in r['canonical_numeric_bytes']],
              'working_GB',[round(x/1e9,2) for x in r['working_numeric_bytes']],
              'docs_GB',[round(x/1e9,2) for x in r['raw_document_bytes']],
              'online_GB',[round(x/1e9,2) for x in r['online_total_bytes']],
              'with_backup_GB',[round(x/1e9,2) for x in r['total_including_backup_bytes']],
              'dense_features_GB',round(r['dense_monthly_feature_matrix_bytes']/1e9,3))

if __name__=='__main__':main()
