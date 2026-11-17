"""Fetch the fixed early-price probe cohort, with no retry or alternate host."""

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / '.research_work/long_history/prices/yahoo_early'
OUT = ROOT / 'data/long_history/prices'
COHORT = {
    'technology': 'AAPL MSFT IBM INTC CSCO ORCL TXN HPQ',
    'energy': 'XOM CVX COP EOG SLB OXY HAL',
    'financials': 'JPM BAC WFC C GS USB FITB ZION',
    'health_care': 'JNJ PFE MRK ABT BMY UNH CVS CI',
    'consumer_staples': 'PG KO PEP CL WMT COST TGT KMB',
    'consumer_discretionary': 'MCD HD LOW F GM SBUX BBY',
    'communication_services': 'DIS CMCSA',
    'industrials': 'CAT DE HON LMT GD UNP NSC',
    'utilities': 'DUK SO ED AEP NEE D',
    'real_estate': 'BXP VNO O SPG PLD AMT WY AIV',
    'materials': 'DD DOW APD SHW FCX NEM IP',
}
PERIOD = ('1999-01-01', '2007-01-01')
HOST = 'https://query1.finance.yahoo.com'
STOP = {401, 403, 429}


def sha(data: bytes):
    return hashlib.sha256(data).hexdigest()


def epoch(date):
    return int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp())


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    journal = OUT / 'yahoo_early_requests.jsonl'
    prior = [json.loads(line) for line in journal.read_text().splitlines()] if journal.exists() else []
    done = {row['ticker'] for row in prior}
    stop = next((row['http_status'] for row in prior if row['http_status'] in STOP), None)
    for sector, names in COHORT.items():
        for symbol in names.split():
            if symbol in done:
                continue
            query = urlencode(dict(period1=epoch(PERIOD[0]), period2=epoch(PERIOD[1]),
                                   interval='1d', events='div,splits', includeAdjustedClose='true'))
            url = f'{HOST}/v8/finance/chart/{quote(symbol, safe="")}?{query}'
            row = {'ticker': symbol, 'sector': sector, 'url': url, 'http_status': None,
                   'checked_at_utc': datetime.now(timezone.utc).isoformat()}
            if stop:
                row.update(status='not_requested_host_stopped', host_stop_http_status=stop)
            else:
                try:
                    headers = {'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json'}
                    with urlopen(Request(url, headers=headers), timeout=18) as response:
                        body = response.read()
                        row['http_status'] = response.status
                        row['status'] = 'downloaded'
                except HTTPError as error:
                    body = error.read()
                    row.update(http_status=error.code, status='http_error')
                    if error.code in STOP:
                        stop = error.code
                except (OSError, URLError) as error:
                    body = b''
                    row.update(status='network_error', error=str(error))
                if body:
                    path = RAW / f'{symbol}.json'
                    path.write_bytes(body)
                    row.update(file=path.relative_to(ROOT).as_posix(), sha256=sha(body), bytes=len(body))
                time.sleep(0.45)
            with journal.open('a', encoding='utf-8') as log:
                log.write(json.dumps(row, ensure_ascii=True) + '\n')
    print(journal.relative_to(ROOT))


if __name__ == '__main__':
    main()
