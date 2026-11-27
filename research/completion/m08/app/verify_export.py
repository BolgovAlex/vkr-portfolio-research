"""Проверка выгруженного ZIP относительно сохраненного JSON М08."""

import csv
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys
from zipfile import ZIP_STORED, ZipFile


def checksum(payload):
    return sha256(payload).hexdigest()


def verify(source, exported):
    original = source.read_bytes()
    record = json.loads(original)
    core = record['core']
    files = ('config.json', 'manifest.json', 'positions.csv', 'report.md')
    with ZipFile(exported) as zipped:
        assert tuple(zipped.namelist()) == files and zipped.testzip() is None
        assert all(info.date_time == (1980, 1, 1, 0, 0, 0) and info.compress_type == ZIP_STORED
                   for info in zipped.infolist())
        content = {name: zipped.read(name) for name in files}
    manifest = json.loads(content.pop('manifest.json'))
    assert manifest['record_id'] == record['record_id'] and manifest['run_id'] == core['run_id']
    assert manifest['record_schema_version'] == record['schema_version']
    assert manifest['record_sha256'] == record['record_sha256'] and manifest['source_json_sha256'] == checksum(original)
    assert manifest['adapter_sha256'] == core['adapter_sha256'] and manifest['source_receipts'] == core['source_receipts']
    assert manifest['source_interface_sha256'] == record['interface_sha256']
    assert manifest['zip_exporter_sha256'] == checksum(Path(__file__).with_name('export_run.py').read_bytes())
    assert manifest['files'] == {name: {'sha256': checksum(data), 'bytes': len(data)} for name, data in content.items()}
    config = json.loads(content['config.json'])
    fields = ('run_id', 'signal_date', 'execution_date', 'capital_usd', 'currency', 'universe', 'eligible_securities',
              'profile', 'coverage', 'fee_bps_per_side', 'limit_band', 'risk')
    fields += tuple(name for name in ('capital_input', 'selected_tickers') if name in core)
    assert config == {name: core[name] for name in fields}

    stored = list(csv.DictReader(StringIO(content['positions.csv'].decode('utf-8'))))
    by_key = {(row['method'], row['security_id']): row for row in stored}
    assert len(by_key) == len(stored)
    fields = ('raw_target_weight', 'submitted_target_weight', 'achieved_shares', 'achieved_weight')
    for method, book in core['books'].items():
        positions = {row['security_id']: row for row in book['positions']}
        orders = {row['security_id']: row for row in record['submitted_orders'][method]}
        for security_id in positions.keys() | orders.keys():
            position, order = positions.get(security_id, {}), orders.get(security_id, {})
            actual = by_key.pop((method, security_id))
            assert actual['ticker'] == (position or order)['ticker']
            assert actual['limit_price_usd'] == order.get('limit_price_usd', '')
            assert int(actual['submitted_shares']) == order.get('shares', 0)
            assert all(Decimal(actual[name]) == Decimal(str(position.get(name, 0))) for name in fields)
    assert not by_key
    report = content['report.md'].decode('utf-8')
    assert core['run_id'] in report and 'Марковиц' in report and 'Келли' in report
    assert str(core['risk']['horizon_sessions']) in report
    return {'record_id': record['record_id'], 'positions': len(stored), 'files': len(files),
            'source_json_sha256': checksum(original), 'zip_sha256': checksum(exported.read_bytes())}


if __name__ == '__main__':
    print(json.dumps(verify(Path(sys.argv[1]), Path(sys.argv[2])), ensure_ascii=False))
