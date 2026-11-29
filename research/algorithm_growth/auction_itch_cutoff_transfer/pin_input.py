#!/usr/bin/env python3
"""Freeze the downloader receipt before opening or parsing the archive."""
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
URL = 'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/01302020.NASDAQ_ITCH50.gz'


def main():
    if len(sys.argv) != 2:
        raise SystemExit('usage: python3 pin_input.py /path/to/download-receipt.json')
    receipt = json.loads(Path(sys.argv[1]).read_text())
    if (receipt.get('date'), receipt.get('url'), receipt.get('bytes'), receipt.get('etag'), receipt.get('range_responses')) != ('2020-01-30', URL, 5597158940, '"a80f0e8f5d7d51:0"', 84):
        raise ValueError('receipt metadata mismatch')
    if not re.fullmatch('[0-9a-f]{64}', receipt.get('sha256', '')):
        raise ValueError('invalid SHA-256')
    with (HERE/'input-receipt.json').open('x') as out:
        out.write(json.dumps(receipt, indent=2) + '\n')
    print('Pinned date, URL, size, ETag, range count and SHA-256: {}'.format(receipt['sha256']))


if __name__ == '__main__':
    main()
