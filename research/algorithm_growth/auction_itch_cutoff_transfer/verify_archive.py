#!/usr/bin/env python3
"""Independently check archive bytes, frozen identity and gzip CRC/EOF."""
import json
from pathlib import Path
import subprocess
import sys

from run import EXPECTED, HERE, URL, sha_path


def main():
    if len(sys.argv) != 2:
        raise SystemExit('usage: python3 verify_archive.py /path/to/sample.gz')
    source = Path(sys.argv[1])
    receipt = json.loads((HERE/'input-receipt.json').read_text())
    if (receipt.get('date'), receipt.get('url'), receipt.get('bytes'), receipt.get('etag'), receipt.get('range_responses')) != ('2020-01-30', URL, 5597158940, '"a80f0e8f5d7d51:0"', 84):
        raise ValueError('input receipt metadata mismatch')
    size = source.stat().st_size
    digest = sha_path(source)
    if size != receipt['bytes'] or digest != receipt['sha256']:
        raise ValueError('archive bytes or SHA-256 mismatch')
    subprocess.run(['gzip', '-t', str(source)], check=True)
    print(json.dumps({'source_date': receipt['date'], 'source_url': URL, 'archive_bytes': size,
                      'etag': receipt['etag'], 'archive_sha256': digest, 'gzip_test_exit_code': 0,
                      'gzip_crc_and_eof_ok': True,
                      'sha_provenance': 'receipt SHA from completed download; publisher checksum unavailable'}, indent=2))


if __name__ == '__main__':
    main()
