"""Выгрузка сохраненного расчета М08 в воспроизводимый ZIP."""

import csv
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from views import METHODS, PROFILES, STATUS, day, money, num, percent


FIELDS = (
    'method', 'security_id', 'ticker', 'raw_target_weight', 'submitted_target_weight', 'submitted_shares',
    'limit_price_usd', 'achieved_shares', 'achieved_weight',
)
CONFIG = (
    'run_id', 'signal_date', 'execution_date', 'capital_usd', 'currency', 'universe', 'eligible_securities',
    'profile', 'coverage', 'fee_bps_per_side', 'limit_band', 'risk',
)


def json_bytes(content):
    return (json.dumps(content, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n').encode('utf-8')


def positions_csv(record):
    stream = StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator='\n')
    writer.writeheader()
    for method, book in record['core']['books'].items():
        positions = {row['security_id']: row for row in book['positions']}
        orders = {row['security_id']: row for row in record['submitted_orders'][method]}
        for key in sorted(positions.keys() | orders.keys()):
            position, order = positions.get(key, {}), orders.get(key, {})
            writer.writerow({
                'method': method, 'security_id': key, 'ticker': (position or order)['ticker'],
                'raw_target_weight': position.get('raw_target_weight', 0),
                'submitted_target_weight': position.get('submitted_target_weight', 0),
                'submitted_shares': order.get('shares', 0), 'limit_price_usd': order.get('limit_price_usd', ''),
                'achieved_shares': position.get('achieved_shares', 0),
                'achieved_weight': position.get('achieved_weight', 0),
            })
    return stream.getvalue().encode('utf-8')


def markdown(core):
    risk = core['risk']
    profile, _, _ = PROFILES[core['profile']]
    rows = []
    for method, book in core['books'].items():
        mark = book['last_valuation']
        conditional = book['conditional_fixed_target_risk'] or {}
        label = STATUS.get(book['status'], ('Нет завершенной оценки', ''))[0]
        var = percent(conditional['var']) if 'var' in conditional else '-'
        upper = percent(conditional['var_upper_95']) if 'var_upper_95' in conditional else '-'
        rows.append(f"| {METHODS[method]} | {money(mark['nav_usd'])} | {money(mark['settled_cash_usd'])} | "
                    f"{money(book['fees_usd'])} | {book['fill_count']} из {book['order_count']} | {var} | {upper} | {label} |")
    table = '\n'.join(rows)
    confidence = num(risk['var_confidence'] * 100, 0)
    horizon = risk['horizon_sessions']
    gate_horizon = risk.get('gate_horizon_sessions', 252)
    scope = f"{profile} профиль · VaR {confidence}% · предел {num(risk['annual_loss_limit_pct'])}% · {horizon} модельных сессий"
    if horizon != gate_horizon:
        scope = (f"{profile} профиль · VaR {confidence}% на {horizon} модельных сессиях · "
                 f"предел {num(risk['annual_loss_limit_pct'])}% и статусы относятся к {gate_horizon} сессиям\n\n"
                 f"Модель переиспользует блоки по {risk['block_sessions']} сессии из {risk['historical_sessions']} "
                 'наблюдаемых сессий. Отрицательный VaR означает рост в модельном квантиле')
    fx = core.get('capital_input')
    conversion = (f"\nСтартовый капитал {num(fx['amount'])} EUR пересчитан по справочному курсу ЕЦБ "
                  f"{num(fx['usd_per_eur'], 4)} USD за EUR на {day(fx['rate_date'])}. "
                  "Деньги, издержки и риск рассчитаны в USD\n" if fx else '')
    tickers = core.get('selected_tickers')
    selection = f"\nВыбранные тикеры {', '.join(tickers)}\n" if tickers else ''
    return f'''# М08. Сравнение портфелей

Расчет {core['run_id']} · {day(core['signal_date'])} → {day(core['execution_date'])} · {money(core['capital_usd'])} USD
{conversion}{selection}
{scope}

| Стратегия | NAV | Расчетные деньги | Комиссия | Исполнения | Условный VaR | Верхняя граница 95% | Статус |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
{table}

Исторический сигнал по общему составу S02/S04. Исполнение на закрытии условное, комиссия {core['fee_bps_per_side']} б.п. за сторону. VaR оценивает риск достигнутых фиксированных позиций от NAV после исполнения. Годовой VaR адаптивной политики остается открытым

В positions.csv веса заданы долями единицы. Пустая лимитная цена означает отсутствие заявки, а ноль в количестве отражает отсутствие акции или заявки на этой строке. Контрольные суммы и версии находятся в manifest.json
'''.encode('utf-8')


def archive(record, source_bytes):
    core = record['core']
    config = {key: core[key] for key in CONFIG}
    config.update({key: core[key] for key in ('capital_input', 'selected_tickers') if key in core})
    parts = {'positions.csv': positions_csv(record), 'config.json': json_bytes(config), 'report.md': markdown(core)}
    manifest = {
        'export_version': 1, 'record_schema_version': record['schema_version'],
        'record_id': record['record_id'], 'run_id': core['run_id'],
        'record_sha256': record['record_sha256'], 'source_json_sha256': sha256(source_bytes).hexdigest(),
        'adapter_sha256': core['adapter_sha256'], 'source_receipts': core['source_receipts'],
        'source_interface_sha256': record['interface_sha256'],
        'zip_exporter_sha256': sha256(Path(__file__).read_bytes()).hexdigest(),
        'files': {name: {'sha256': sha256(content).hexdigest(), 'bytes': len(content)} for name, content in parts.items()},
    }
    parts['manifest.json'] = json_bytes(manifest)
    stream = BytesIO()
    with ZipFile(stream, 'w', compression=ZIP_STORED) as zipped:
        for name, content in sorted(parts.items()):
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o600 << 16
            zipped.writestr(info, content)
    return stream.getvalue()
