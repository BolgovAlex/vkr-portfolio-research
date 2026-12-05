"""Independent direct full-response hash from the official origin for two captured CTA files."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
from urllib.request import Request, urlopen

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--raw", required=True, type=Path)
p.add_argument("--receipt", required=True, type=Path)
args = p.parse_args()


def check(day):
    name = f"CTA.Summary.EODSUM.202612{day}.csv"
    url = f"https://ftp.nyse.com/cts_summary_files/{name}"
    local = gzip.decompress((args.raw / (name + ".gz")).read_bytes())
    meta = json.loads((args.raw / (name + ".json")).read_text())
    request = Request(url, headers={"Accept-Encoding": "identity", "User-Agent": "CTA-research-reproducibility/1.0"})
    with urlopen(request, timeout=40) as response:
        assert response.status == 200 and response.geturl() == url and response.headers.get("Content-Range") is None
        h = hashlib.sha256()
        count = 0
        while data := response.read(1024 * 1024):
            assert local[count:count + len(data)] == data
            count += len(data)
            h.update(data)
        assert count == len(local) == int(response.headers["Content-Length"])
        assert (response.headers["ETag"], response.headers["Last-Modified"]) == (meta["etag"], meta["last_modified"])
        assert h.hexdigest() == meta["body_sha256"]
        return {"url":url, "retrieved_utc":datetime.now(timezone.utc).isoformat(), "http_status":response.status,
                "bytes_compared":count, "sha256":h.hexdigest(), "etag":response.headers["ETag"],
                "last_modified":response.headers["Last-Modified"]}


with ThreadPoolExecutor(max_workers=2) as pool:
    records = list(pool.map(check, ("03", "04")))
args.receipt.write_text(json.dumps(records, indent=2, sort_keys=True) + "\n")
