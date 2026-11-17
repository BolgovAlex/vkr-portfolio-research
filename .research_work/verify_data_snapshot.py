"""Offline integrity and schema check; no fitting or strategy evaluation."""
from pathlib import Path
import json, hashlib, csv, zipfile, io, math

root=Path(__file__).resolve().parent/'data_audit'
records=[]
for name in ['access_manifest.json','extended_access_manifest.json']:
 records.extend(json.loads((root/name).read_text(encoding='utf-8')))
checked=[]
for rec in records:
 if rec['status']!='downloaded':continue
 raw=(root/rec['raw_file']).read_bytes()
 assert hashlib.sha256(raw).hexdigest()==rec['sha256'], rec['id']+' hash changed'
 if rec['id'].startswith('yahoo_'):
  rows=list(csv.DictReader((root/rec['parsed_file']).open(encoding='utf-8',newline='')))
  z=json.loads(raw)['chart']['result'][0]
  assert len(rows)==len(z['timestamp'])==4780,rec['id']
  assert len({r['date'] for r in rows})==len(rows),rec['id']
  for i,row in enumerate(rows):
   for field in ['open','high','low','close','volume']:
    assert float(row[field])==z['indicators']['quote'][0][field][i],(rec['id'],i,field)
   assert float(row['adjclose'])==z['indicators']['adjclose'][0]['adjclose'][i]
 elif rec['id'].startswith('french_'):
  archive=zipfile.ZipFile(io.BytesIO(raw))
  source=list(csv.reader(io.StringIO(archive.read(archive.namelist()[0]).decode('utf-8-sig'))))
  ndigits=8 if 'daily' in rec['id'] else 6
  first=next(i for i,r in enumerate(source) if r and r[0].strip().isdigit() and len(r[0].strip())==ndigits)
  expected=[]
  for row in source[first:]:
   if not row or not row[0].strip().isdigit() or len(row[0].strip())!=ndigits:break
   expected.append([v.strip() for v in row])
  actual=list(csv.reader((root/(rec['id']+'_first_block.csv')).open(encoding='utf-8',newline='')))[1:]
  assert actual==expected,rec['id']+' extraction differs from original ZIP'
  assert len(actual)==(26338 if ndigits==8 else 1203),rec['id']
 checked.append(rec['id'])
quality=json.loads((root/'quality_audit.json').read_text(encoding='utf-8'))
assert len(quality['etfs'])==12 and quality['common_dates']==4780
assert quality['total_etf_rows']==57360
assert all(not any(r['quality_checks'].values()) for r in quality['etfs'])
result={'status':'passed','verified_original_files':len(checked),'etfs':12,'etf_rows':57360,'french_extractions_verified_against_zip':4,'scope':'integrity, exact extraction, basic schema; not independent market-price validation or strategy testing'}
(root/'offline_verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=False))
