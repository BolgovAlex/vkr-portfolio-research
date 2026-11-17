"""Package only new cached source responses; never modifies the source snapshots."""
from pathlib import Path
from datetime import datetime,timezone
import zipfile,hashlib,json
ROOT=Path(__file__).resolve().parents[2]
DEST=ROOT/'data/external_archives/data_release_v1_raw_20261117.zip'
REG=ROOT/'research/data_release_v1/external_assets.json'

def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda:f.read(1048576),b''):h.update(chunk)
    return h.hexdigest()

def main():
    if DEST.exists():raise FileExistsError('Do not overwrite a published/raw bundle; make a new version')
    roots=[ROOT/'data/release_v1/prices/raw',ROOT/'data/release_v1/dividends/raw',ROOT/'data/release_v1/fundamentals/raw_sec']
    files=sorted(p for folder in roots for p in folder.rglob('*') if p.is_file())
    assert files
    entries=[{'path':p.relative_to(ROOT).as_posix(),'sha256':sha(p),'bytes':p.stat().st_size} for p in files]
    DEST.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(DEST,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in files:z.write(p,p.relative_to(ROOT).as_posix())
    with zipfile.ZipFile(DEST) as z:
        assert z.testzip() is None and set(z.namelist())=={e['path'] for e in entries}
        for e in entries:assert hashlib.sha256(z.read(e['path'])).hexdigest()==e['sha256']
    release='https://github.com/BolgovAlex/vkr-portfolio-research/releases'
    result={'created_at':datetime.now(timezone.utc).isoformat(),'release_url':release+'/tag/data-release-v1-2026-11-17',
      'private_release_assets':[{'name':DEST.name,'local_path':DEST.relative_to(ROOT).as_posix(),'bytes':DEST.stat().st_size,'sha256':sha(DEST),'download_url':release+'/download/data-release-v1-2026-11-17/'+DEST.name,'status':'created_pending_upload','file_count':len(entries)}],
      'files':entries,'prior_required_raw_sources':'research/first_research/input_sources.json: sec_raw_20261117.zip and raw_yahoo_2007_2021_snapshot_20261117.zip for a full raw audit; FNSPID/OpenAP full archives are not needed to use the committed release_v1 derived tables.',
      'usage':'All source responses retained as retrospective snapshots, not asserted historically first-available. Private repository only; no public redistribution approval inferred.'}
    REG.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps({'asset':DEST.name,'bytes':DEST.stat().st_size,'sha256':result['private_release_assets'][0]['sha256'],'files':len(entries)}))

if __name__=='__main__':main()
