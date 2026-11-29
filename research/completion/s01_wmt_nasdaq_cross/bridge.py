import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEC_SOURCE = {
    'accession': '0002000324-25-004145',
    'accepted_at_utc': '2025-10-30T20:06:39Z',
    'available_in_s02_at_utc': '2025-10-31T04:00:00Z',
    'url': 'https://www.sec.gov/Archives/edgar/data/778206/000200032425004145/primary_doc.xml',
    'sha256': '2153549f5780e45c4950a26e99a27bc47f6da8ac36dff20be3088a4c464712aa',
}


def main():
    result = json.loads((HERE/'result.json').read_text())
    mappings = [
        {'signal_ticker': 'BRK-B', 'security_id': 'CUSIP.084670702', 'sec_ticker': 'BRK/B', 'itch_ticker': 'BRK.B'},
        {'signal_ticker': 'BF-B', 'security_id': 'CUSIP.115637209', 'sec_ticker': 'BF/B', 'itch_ticker': 'BF.B'},
    ]
    for mapping in mappings:
        rows = [x for x in result['issues'] if x['ticker'] == mapping['signal_ticker']]
        assert len(rows) == 1 and rows[0]['security_id'] == mapping['security_id'] and rows[0]['directory_status'] == 'missing_R'
        witnesses = result['symbol_witnesses'][mapping['itch_ticker']]
        assert len(witnesses) == 1 and witnesses[0]['category'] == 'N' and witnesses[0]['authenticity'] == 'P'
        mapping['directory'] = witnesses[0]
    direct = result['counts']['directory_status']['unique_R']
    assert direct == 440 and result['counts']['issues'] == 442
    assert len({m['directory']['locate'] for m in mappings}) == len(mappings)
    direct_locs = {x['directory']['locate'] for x in result['issues'] if x['directory_status'] == 'unique_R'}
    assert all(m['directory']['locate'] not in direct_locs for m in mappings)
    bridge = {'date': '2025-12-09', 'direct_R': direct, 'with_confirmed_bridge_R': direct + len(mappings), 'denominator': result['counts']['issues'], 'convention_source': 'https://nasdaqtrader.com/Trader.aspx?id=CQSSymbolConvention', 'sec_source': SEC_SOURCE, 'mappings': mappings, 'scope': 'R only; no adjustment to direct coverage, Q, execution, or S01'}
    (HERE/'bridge.json').write_text(json.dumps(bridge, indent=2, ensure_ascii=False)+'\n')
    print(json.dumps(bridge, indent=2, ensure_ascii=False))


if __name__ == '__main__': main()
