"""Restore the exact private release ZIP locally after its explicit download."""
from pathlib import Path,PurePosixPath
import hashlib,json,zipfile,argparse
ROOT=Path(__file__).resolve().parents[2]
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1048576),b''):h.update(b)
    return h.hexdigest()
def main():
    parser=argparse.ArgumentParser();parser.add_argument('archive',type=Path);args=parser.parse_args()
    reg=json.loads((ROOT/'research/data_release_v1/external_assets.json').read_text(encoding='utf8'))
    asset=next(a for a in reg['private_release_assets'] if a['name']==args.archive.name)
    assert args.archive.stat().st_size==asset['bytes'] and sha(args.archive)==asset['sha256'],'Archive integrity mismatch'
    expected={e['path']:e for e in reg['files']};restored=0;existing=0
    with zipfile.ZipFile(args.archive) as z:
        assert set(z.namelist())==set(expected),'Unexpected archive entries'
        for info in z.infolist():
            name=info.filename
            assert '\\' not in name and not PurePosixPath(name).is_absolute() and '..' not in PurePosixPath(name).parts
            dest=(ROOT/name).resolve();assert dest.is_relative_to(ROOT.resolve())
            entry=expected[name]
            if dest.exists():
                assert dest.is_file() and dest.stat().st_size==entry['bytes'] and sha(dest)==entry['sha256'],f'Existing file differs: {name}'
                existing+=1;continue
            payload=z.read(info)
            assert len(payload)==entry['bytes'] and hashlib.sha256(payload).hexdigest()==entry['sha256']
            dest.parent.mkdir(parents=True,exist_ok=True)
            with dest.open('xb') as f:f.write(payload)
            restored+=1
    print(json.dumps({'status':'PASS','restored':restored,'already_identical':existing}))
if __name__=='__main__':main()
