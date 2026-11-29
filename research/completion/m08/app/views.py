"""Разметка страницы расчета, архива и портфельного сравнения."""

from datetime import date
from decimal import Decimal
from html import escape
import json
from pathlib import Path
from string import Template


TEMPLATE = Template(Path(__file__).with_name('template.html').read_text())
PROFILES = {'moderate': ('Умеренный', 95, 25), 'conservative': ('Строгий', 99, 10)}
METHODS = {'markowitz': 'Марковиц', 'kelly': 'Келли'}
STATUS = {
    'conditional_fixed_target_passed': ('Условная проверка пройдена', 'positive'),
    'cash_only': ('Счет в деньгах', 'neutral'),
    'no_position_executed': ('Заявки без исполнения', 'neutral'),
    'no_supported_order_batch_reduce_only': ('Допустимый пакет не найден', 'attention'),
    'independent_check_failed_reduce_only': ('Пакет отклонен', 'attention'),
    'achieved_fixed_target_risk_failed': ('Лимит после исполнения превышен', 'attention'),
}
REASONS = {
    'source_halt_at_close': 'Остановка торгов на закрытии',
    'no_independent_positive_volume_on_session': 'Нет подтвержденного объема сессии',
    'unknown_price_or_event': 'Неизвестна цена или событие',
    'outside_presubmitted_limit': 'Цена вне лимита заявки',
    'insufficient_settled_cash': 'Недостаточно расчетных денег',
}


def h(value):
    return escape(str(value), quote=True)


def num(value, digits=2):
    value = Decimal(str(value))
    if not value:
        value = abs(value)
    return format(value, f',.{digits}f').translate(str.maketrans({',': '\u202f', '.': ',', '-': '−'}))


def money(value):
    return '$' + num(value)


def percent(value):
    return num(Decimal(str(value)) * 100) + '%'


def day(value):
    return date.fromisoformat(value).strftime('%d.%m.%Y')


def values_from(record):
    core = record['core']
    limit = Decimal(core['risk']['annual_loss_limit_pct'])
    capital = core.get('capital_input', {'amount': core['capital_usd'], 'currency': 'USD'})
    return {'date': core['signal_date'], 'capital': capital['amount'], 'currency': capital['currency'],
            'tickers': ', '.join(core.get('selected_tickers', ())), 'profile': core['profile'],
            'max_loss': '' if limit == PROFILES[core['profile']][2] else str(limit),
            'horizon': str(core['risk']['horizon_sessions'])}


def refusal(report):
    status = report['status']
    if status == 'loss_limit_outside_profile':
        return f"Для этого профиля допустим предел от 0% до {num(report['max_loss_pct'], 0)}%"
    if status == 'unsupported_horizon':
        allowed = ', '.join(str(item) for item in report['supported_horizon_sessions'])
        return f'Этот горизонт недоступен. Поддерживаемые горизонты в торговых сессиях - {allowed}'
    if status == 'incompatible_horizon_protocol':
        return 'Параметры выпуска не поддерживают выбранный горизонт'
    if status == 'unsupported_currency':
        return 'Выберите USD или EUR'
    if status == 'missing_exchange_rate':
        return f"Нет справочного курса ЕЦБ за {day(report['signal_date'])}"
    if status == 'unavailable_universe':
        symbols = ', '.join(report['unavailable_tickers'])
        return (f'В выпуске на эту дату нет однозначно допущенных бумаг для тикеров {symbols}' if symbols
                else 'Укажите не менее двух разных тикеров из выпуска на эту дату')
    if status == 'signal_outside_supported_release':
        return f"Нет данных для сигнала {day(report['signal_date'])}. Укажите дату из выпуска"
    if status == 'missing_signal_history':
        expected = report.get('expected_signal_history_sessions')
        available = report.get('available_signal_history_sessions')
        required = f' Требуется {expected} сессии' if expected is not None else ''
        observed = f', доступно {available}' if available is not None else ''
        return f"Нет полной истории для сигнала {day(report['signal_date'])}.{required}{observed}"
    if status in ('missing_input_artifacts', 'missing_input_file'):
        source = report.get('missing_input_artifact', report.get('file', ''))
        return f'Для расчета отсутствует входной файл {source}'
    if status == 'missing_execution_session':
        return f"В выпуске нет сессии исполнения {day(report['execution_date'])}"
    if status == 'execution_incomplete':
        issues = []
        for name, book in report.get('books', {}).items():
            stop = book.get('stop')
            if stop:
                issues.append(f"{METHODS[name]} · {stop['day']} · {stop['key']} · {REASONS.get(stop['reason'], stop['reason'])}")
        return 'Исполнение осталось незавершенным' + (f". {' / '.join(issues)}" if issues else '')
    return 'Для заданных параметров нет законченного расчета'


def form(values, available_dates, horizons, notice):
    dates = ''.join(f'<option value="{entry}">{day(entry)}</option>' for entry in available_dates)
    availability = ', '.join(day(entry) for entry in available_dates) or 'список дат недоступен'
    options = ''.join(f'<option value="{sessions}"{" selected" if str(sessions) == values["horizon"] else ""}>'
                      f'{sessions} сессий</option>' for sessions in horizons)
    alert = f'<div class="alert" role="alert">{h(notice)}</div>' if notice else ''
    profiles = ''.join(f'<option value="{key}"{" selected" if key == values["profile"] else ""}>'
                       f'{label} · {alpha}% / {limit}%</option>' for key, (label, alpha, limit) in PROFILES.items())
    currencies = ''.join(f'<option value="{key}"{" selected" if key == values.get("currency") else ""}>{key}</option>'
                         for key in ('USD', 'EUR'))
    return f'''
    <section class="panel controls" aria-labelledby="inputs-title">
      <h2 id="inputs-title">Параметры расчета</h2>
      <form id="calculate" action="/calculate" method="post">
        <div class="fields">
          <label for="date">Дата сигнала
            <input type="date" name="date" id="date" list="signal-dates" aria-describedby="dates-note"
                   required value="{h(values['date'])}">
            <datalist id="signal-dates">{dates}</datalist>
          </label>
          <label for="capital">Стартовый капитал
            <input type="number" name="capital" id="capital" required min="0.01" step="0.01" value="{h(values['capital'])}">
          </label>
          <label for="currency">Валюта капитала<select name="currency" id="currency">{currencies}</select></label>
          <label for="tickers">Тикеры
            <input type="text" name="tickers" id="tickers" placeholder="Все допущенные акции" value="{h(values.get('tickers', ''))}">
          </label>
          <label for="profile">Профиль риска<select name="profile" id="profile" required>{profiles}</select></label>
          <label for="horizon">Горизонт VaR<select name="horizon" id="horizon" required>{options}</select></label>
          <label for="max-loss">Годовой предел потери, %
            <input type="number" name="max_loss" id="max-loss" step="any" placeholder="По профилю" value="{h(values['max_loss'])}">
          </label>
        </div>
        <p class="form-note" id="dates-note">Даты выпуска - {availability}. Для своего списка введите минимум два тикера выпуска через запятую</p>
        <div class="calculation-actions">
          <button class="button primary" type="submit">Рассчитать</button>
          <button class="button" id="cancel-calculation" type="button" hidden>Отменить расчет</button>
          <p class="form-note" id="form-status" role="status">Общие акции США · 3 б.п. на сторону</p>
        </div>
        <div id="calculation-alert">{alert}</div>
      </form>
    </section>
    '''


def criteria(book, risk):
    rejected = book['failed_independent_candidate_states']
    all_fills = rejected.get('all_fills')
    chunks = []
    if all_fills:
        if 'missing_held_history' in all_fills:
            missing = ', '.join(map(h, all_fills['missing_held_history']))
            chunks.append(f'<p>У отклоненного пакета нет истории для {missing}</p>')
        else:
            es = percent(all_fills['expected_shortfall'])
            upper = percent(all_fills['var_upper_95'])
            limit = num(risk['annual_loss_limit_pct'])
            chunks.append(f'<p>Отклоненный пакет при полном исполнении · ES {es} · верхняя граница VaR {upper} '
                          f'· годовой предел {limit}%</p>')
    if book['execution_refusals']:
        refused = ' · '.join(f'{h(REASONS.get(key, key))} {int(count)}' for key, count in book['execution_refusals'].items())
        chunks.append(f'<p>{refused}</p>')
    return ''.join(chunks)


def card(name, book, risk):
    status, style = STATUS.get(book['status'], ('Нет завершенной оценки', 'attention'))
    mark = book['last_valuation']
    conditional = book['conditional_fixed_target_risk'] or {}
    var = percent(conditional['var']) if 'var' in conditional else '-'
    upper = percent(conditional['var_upper_95']) if 'var_upper_95' in conditional else '-'
    marked_weight = Decimal(mark['marked_positions_usd']) / Decimal(mark['nav_usd'])
    meter = format(marked_weight * 100, '.6f')
    return f'''
    <article class="panel strategy {name}" aria-label="{METHODS[name]}">
      <div class="card-header">
        <h3>{METHODS[name]}</h3><span class="status {style}">{status}</span>
      </div>
      <dl class="metrics">
        <div><dt>NAV после исполнения</dt><dd>{money(mark['nav_usd'])}</dd></div>
        <div><dt>Расчетные деньги</dt><dd>{money(mark['settled_cash_usd'])}</dd></div>
        <div><dt>Комиссия</dt><dd>{money(book['fees_usd'])}</dd></div>
        <div><dt>Исполнено заявок</dt><dd>{book['fill_count']} из {book['order_count']}</dd></div>
      </dl>
      <div class="allocation">
        <div><span>Доля акций после исполнения</span><strong>{percent(marked_weight)}</strong></div>
        <div class="track" aria-hidden="true"><span style="--share:{meter}%"></span></div>
      </div>
      <dl class="risk-inline">
        <div><dt>Условный VaR · {risk['horizon_sessions']} сессий</dt><dd>{var}</dd></div>
        <div><dt>Односторонняя верхняя граница 95%</dt><dd>{upper}</dd></div>
      </dl>
      <div class="criteria">{criteria(book, risk)}</div>
    </article>
    '''


def table(core, orders):
    positions = {method: {row['security_id']: row for row in book['positions']} for method, book in core['books'].items()}
    planned = {method: {row['security_id']: row for row in rows} for method, rows in orders.items()}
    tickers = {key: h(row['ticker']) for groups in (positions, planned) for rows in groups.values() for key, row in rows.items()}
    ids = sorted(tickers, key=lambda key: (tickers[key], key))
    rows = []
    for key in ids:
        cells = []
        for method in METHODS:
            position = positions[method].get(key, {})
            order = planned[method].get(key)
            target = percent(position.get('raw_target_weight', 0))
            cells.extend((target, str(order['shares']) if order else '0', str(position.get('achieved_shares', 0))))
        rows.append(f'<tr><th scope="row" title="{h(key)}">{tickers[key]}</th>' +
                    ''.join(f'<td>{h(cell)}</td>' for cell in cells) + '</tr>')
    return f'''
    <section class="panel holdings" aria-labelledby="holdings-title">
      <h2 id="holdings-title">Цели, заявки и достигнутые позиции</h2>
      <div class="table-scroll" tabindex="0" role="region" aria-label="Парная таблица позиций">
        <table>
          <thead>
            <tr><th rowspan="2" scope="col">Актив</th><th scope="colgroup" colspan="3">Марковиц</th><th scope="colgroup" colspan="3">Келли</th></tr>
            <tr><th scope="col">Вес цели</th><th scope="col">В заявке, шт.</th><th scope="col">Достигнуто, шт.</th>
                <th scope="col">Вес цели</th><th scope="col">В заявке, шт.</th><th scope="col">Достигнуто, шт.</th></tr>
          </thead>
          <tbody>{''.join(rows) or '<tr><td colspan="7">Оба счета остались без акций</td></tr>'}</tbody>
        </table>
      </div>
    </section>
    '''


def holding_history(core):
    reference_path = Path(__file__).with_name('holding_control') / 'result.json'
    if core['signal_date'] != '2019-12-31' or core['risk']['horizon_sessions'] != 252 or not reference_path.is_file():
        return ''
    reference = json.loads(reference_path.read_text())
    signature = reference['signature']
    common_fields = ('signal_date', 'execution_date', 'capital_usd', 'profile', 'universe', 'fee_bps_per_side')
    if any(core[key] != signature[key] for key in common_fields):
        return ''
    rows = []
    for method, label in METHODS.items():
        book = core['books'][method]
        mark = book['last_valuation']
        positions = {row['security_id']: row['achieved_shares'] for row in book['positions']
                     if row['achieved_shares']}
        if signature['books'][method] != {'positions': positions, 'cash_usd': mark['settled_cash_usd'],
                                          'nav_usd': mark['nav_usd']}:
            return ''
        conditional = book['conditional_fixed_target_risk'] or {}
        if 'var' not in conditional or any(Decimal(mark[key]) for key in
                                          ('unsettled_sales_usd', 'dividend_receivables_usd')):
            return ''
        observed = reference['books'][method]
        rows.append(f"<tr><th scope='row'>{label}</th>"
                    f"<td>{num(observed['historical_growth_pct'])}%</td>"
                    f"<td>{percent(conditional['var'])}</td>"
                    f"<td>{money(observed['terminal_nav_usd'])}</td></tr>")
    confidence = num(Decimal(str(core['risk']['var_confidence'])) * 100, 0) + '%'
    return f'''
    <section class="panel holdings holding-history" aria-labelledby="holding-history-title">
      <h2 id="holding-history-title">Удержание позиций на исторических ценах</h2>
      <p>{day(core['execution_date'])} → {day(reference['last_session'])} · 252 сессии после исполнения · USD</p>
      <div class="table-scroll" tabindex="0" role="region" aria-label="Исторический результат и сценарный риск">
        <table>
          <thead><tr><th scope="col">Метод</th><th scope="col">Изменение NAV</th>
            <th scope="col">Сценарный VaR {confidence}</th><th scope="col">Итоговый NAV</th></tr></thead>
          <tbody>{''.join(rows)}</tbody>
        </table>
      </div>
      <p class="context-note">После условной покупки позиции удерживаются без ребалансировки.
        Историческое изменение NAV учитывает сплит и дивиденды, которые поступают в денежный остаток.
        В сценариях полная доходность приближена скорректированными ценами. Отрицательный VaR означает рост
        в модельном квантиле. Для обеих величин база - NAV после исполнения</p>
    </section>
    '''


def result(record, saved):
    core = record['core']
    risk = core['risk']
    run_id = core['run_id']
    key = record['record_id']
    action = (f'<a class="button" href="/export/{key}" download>Скачать JSON</a>'
              f'<a class="button" href="/export/{key}.zip" download>Скачать ZIP</a>') if saved else (
        f'<form action="/save" method="post"><input type="hidden" name="run_id" value="{key}">'
        '<button class="button" type="submit">Сохранить расчет</button></form>')
    state = 'Сохранен' if saved else 'Еще не сохранен'
    cards = ''.join(card(name, core['books'][name], risk) for name in METHODS)
    fx = core.get('capital_input')
    conversion = (f"<p class=\"context-note\">{num(fx['amount'])} EUR → {money(core['capital_usd'])} по курсу ЕЦБ "
                  f"{num(fx['usd_per_eur'], 4)} USD за EUR на {day(fx['rate_date'])}. "
                  "Деньги, издержки и риск рассчитаны в USD</p>" if fx else '')
    history = ''
    if risk['horizon_sessions'] != risk.get('gate_horizon_sessions', 252):
        history = (f" Модель переиспользует блоки по {risk['block_sessions']} сессии из {risk['historical_sessions']} "
                   'наблюдаемых сессий. Отрицательный VaR означает рост в модельном квантиле. '
                   'Это оценка в заданной модели. '
                   'Статусы и предел профиля относятся к годовой проверке заявок и позиций')
    return f'''
    <section aria-labelledby="results-title" class="results">
      <div class="result-header">
        <div><h2 id="results-title">Результат сравнения</h2>
          <p>{day(core['signal_date'])} → {day(core['execution_date'])} · {core['eligible_securities']} выпусков</p></div>
        <div class="actions">{action}</div>
      </div>
      {conversion}
      <div class="scope">VaR {num(Decimal(str(risk['var_confidence'])) * 100, 0)}% на {risk['horizon_sessions']}
        модельных сессиях · предел {num(risk['annual_loss_limit_pct'])}% на {risk.get('gate_horizon_sessions', 252)}
        сессиях · условное исполнение S04</div>
      <div class="strategies">{cards}</div>
      <p class="context-note">Риск рассчитан для достигнутых фиксированных позиций от NAV после исполнения.
        Годовой VaR адаптивной стратегии для этого счета не рассчитан.{history}</p>
      {holding_history(core)}
      {table(core, record['submitted_orders'])}
      <details class="panel provenance"><summary>Версия расчета и контрольные суммы</summary>
        <dl><div><dt>Идентификатор ядра</dt><dd>{run_id}</dd></div>
          <div><dt>Хранение</dt><dd>{state} · формат {record['schema_version']}</dd></div>
          <div><dt>SHA-256 данных расчета</dt><dd>{record['record_sha256']}</dd></div>
          <div><dt>SHA-256 расчетного адаптера</dt><dd>{core['adapter_sha256']}</dd></div></dl>
      </details>
    </section>
    '''


def workspace(values, available_dates, horizons, record, saved, notice):
    return TEMPLATE.substitute(calculation_current='aria-current="page"', archive_current='', content=f'''
      <header class="heading"><h1>Сравнение портфелей</h1>
        <p>Келли и Марковиц на общих исторических данных</p></header>
      {form(values, available_dates, horizons, notice)}
      {result(record, saved) if record else ''}
    ''')


def archive(runs):
    rows = []
    for run in runs:
        href = f'/result/{run["record_id"]}'
        if 'signal_date' in run:
            profile = PROFILES[run['profile']][0]
            fx = run.get('capital_input')
            capital = f"{num(fx['amount'])} EUR" if fx else money(run['capital_usd'])
            details = (f'{day(run["signal_date"])} · {capital} · {profile}'
                       f' · {run["risk"]["horizon_sessions"]} сессий')
        else:
            details = 'Проверка версии или контрольной суммы не прошла'
        rows.append(f'<li><div><strong>{details}</strong><span>{run["run_id"]}</span></div>'
                    f'<a class="button" href="{href}">Открыть расчет</a></li>')
    listing = f'<ul class="run-list">{"".join(rows)}</ul>' if rows else '<p>Сохраненных расчетов пока нет</p>'
    return TEMPLATE.substitute(calculation_current='', archive_current='aria-current="page"', content=f'''
      <header class="heading"><h1>Сохраненные расчеты</h1></header>
      <section class="panel archive" aria-label="Сохраненные расчеты">{listing}</section>
    ''')
