"""Inspect the two included open datasets using only Python standard library.
No network calls. This is a sample profiler, not a complete ingestion pipeline.
"""
import csv, io, json, zipfile
from collections import defaultdict
from pathlib import Path

BASE=Path(__file__).resolve().parent

def cvm_rows(z,name):
    return list(csv.DictReader(io.TextIOWrapper(z.open(name),encoding='latin-1',newline=''),delimiter=';'))

def main():
    with zipfile.ZipFile(BASE/'third_party/cvm_dfp_2010.zip') as z:
        meta=cvm_rows(z,'dfp_cia_aberta_2010.csv')
        bpa=cvm_rows(z,'dfp_cia_aberta_BPA_con_2010.csv')
        versions=defaultdict(set); numeric=defaultdict(set)
        for r in meta:versions[(r['CNPJ_CIA'],r['DT_REFER'])].add(int(r['VERSAO']))
        for r in bpa:numeric[(r['CNPJ_CIA'],r['DT_REFER'])].add(int(r['VERSAO']))
        cvm={'metadata_rows':len(meta),'metadata_unique_CNPJ':len({r['CNPJ_CIA'] for r in meta}),
             'metadata_pairs_multiple_versions':sum(len(v)>1 for v in versions.values()),
             'BPA_con_rows':len(bpa),'BPA_con_unique_CNPJ':len({r['CNPJ_CIA'] for r in bpa}),
             'BPA_con_pairs':len(numeric),'BPA_con_pairs_single_numeric_version':sum(len(v)==1 for v in numeric.values()),
             'BPA_con_pairs_matching_latest_metadata':sum(v=={max(versions[k])} for k,v in numeric.items() if k in versions),
             'warning':'Results apply to this 2010 consolidated BPA file. A final corrected value is not available before its receipt/publication date.'}
    twse=json.loads((BASE/'third_party/twse_eps_current.json').read_text(encoding='utf-8'))
    taiwan={'rows':len(twse),'fields':list(twse[0]) if twse else[],
            'reporting_year_ROC':sorted({r.get('年度') for r in twse}),
            'quarters':sorted({r.get('季別') for r in twse}),
            'generated_dates':sorted({r.get('出表日期') for r in twse}),
            'warning':'This is a current snapshot. It does not contain a complete historical panel or verified availability timestamps for every company.'}
    print(json.dumps({'CVM_DFP_2010':cvm,'TWSE_EPS_snapshot':taiwan},ensure_ascii=False,indent=2))
if __name__=='__main__':main()
