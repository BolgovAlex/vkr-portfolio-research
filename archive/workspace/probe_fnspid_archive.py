"""Inspect public ZIP directory and selected CSV members using HTTP ranges."""
import io, json, pathlib, urllib.request, zipfile, hashlib, csv

ROOT = pathlib.Path(__file__).resolve().parent / 'community_data_audit'
meta = json.loads((ROOT / 'fnspid_api.json').read_text())
tree = json.loads((ROOT / 'fnspid_tree.json').read_text())
URL = f"https://huggingface.co/datasets/Zihan1004/FNSPID/resolve/{meta['sha']}/Stock_price/full_history.zip"
SIZE = tree[0]['size']

class RangeFile(io.RawIOBase):
    def __init__(self):
        self.pos = 0
        self.transferred = 0
        self.calls = 0
    def seekable(self): return True
    def readable(self): return True
    def tell(self): return self.pos
    def seek(self, offset, whence=0):
        self.pos = offset if whence == 0 else self.pos + offset if whence == 1 else SIZE + offset
        return self.pos
    def read(self, n=-1):
        if n < 0: n = SIZE - self.pos
        n = min(n, SIZE - self.pos)
        if n <= 0: return b''
        if n > 5_000_000: raise ValueError('Probe must not download a large archive member')
        req = urllib.request.Request(URL, headers={'Range': f'bytes={self.pos}-{self.pos+n-1}', 'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=30) as r:
            if r.status != 206: raise ValueError(f'Range not honored: {r.status}')
            if not r.headers.get('Content-Range', '').startswith(f'bytes {self.pos}-'):
                raise ValueError('Unexpected content range')
            b = r.read(n + 1)
        if len(b) != n: raise ValueError(f'Expected {n}, got {len(b)}')
        self.pos += n
        self.transferred += n
        self.calls += 1
        return b

out = {'repository': 'Zihan1004/FNSPID', 'revision': meta['sha'], 'url': URL, 'archive_bytes': SIZE,
       'source_archive_sha256': tree[0]['lfs']['oid'], 'checks': []}
f = RangeFile()
try:
    with zipfile.ZipFile(f) as z:
        names = z.namelist()
        (ROOT / 'fnspid_archive_members.json').write_text(json.dumps(names, indent=2), encoding='utf8')
        out['archive_members'] = len(names)
        out['csv_members'] = sum(n.lower().endswith('.csv') for n in names)
        for ticker in ['AAPL', 'MSFT', 'JPM', 'TWTR', 'ATVI', 'WBA', 'LEH', 'ENRN']:
            matches = [n for n in names if pathlib.PurePosixPath(n).name.upper() == ticker + '.CSV']
            entry = {'ticker': ticker, 'members': matches}
            if matches:
                raw = z.read(matches[0])
                filename = f'fnspid_{ticker}.csv'
                (ROOT / filename).write_bytes(raw)
                rows = list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
                dates = [r.get('Date', r.get('date', '')) for r in rows]
                entry.update({'file': filename, 'rows': len(rows), 'columns': list(rows[0]) if rows else [],
                              'first_date': min(dates), 'last_date': max(dates), 'sha256': hashlib.sha256(raw).hexdigest()})
            out['checks'].append(entry)
            print(json.dumps(entry), flush=True)
except Exception as e:
    out['error'] = str(e)
    print(json.dumps({'error': str(e)}), flush=True)
out['bytes_transferred'] = f.transferred
out['range_requests'] = f.calls
(ROOT / 'fnspid_archive_check.json').write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf8')
print(json.dumps({k:v for k,v in out.items() if k != 'checks'}), flush=True)
