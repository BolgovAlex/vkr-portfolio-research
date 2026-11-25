"""Отображение входов и расчетов модельной цели."""

from decimal import Decimal, ROUND_CEILING
from html import escape


def h(value):
    return escape(str(value), quote=True)


def fmt(value, digits=0):
    return format(Decimal(str(value)), f',.{digits}f').translate(str.maketrans({',': '\u202f', '.': ','}))


def money(value, digits=0):
    return '$' + fmt(value, digits)


def pct(value, digits=2):
    return fmt(Decimal(str(value)) * 100, digits) + '%'


def result_screen(result):
    cash = Decimal(result['cash_contribution_only_usd'])
    goal = Decimal(result['real_goal_usd'])
    funding = cash / goal
    chance = result['optimal_goal_chance_by_information']['first_session']
    delays = result['state']['execution_delays_allowed']
    benchmark = result['pilot_reliability_reference']
    cash_monthly = Decimal(result['cash_exposure_zero_required_monthly_usd'])
    grid_payment = (cash_monthly / 10).to_integral_value(rounding=ROUND_CEILING) * 10
    progress = min(Decimal(100), funding * 100)
    scenarios = [
        ('Оптимум при исполнении всех изменений', result['chance_optimal_if_no_delays']),
        ('План без отказов при стресс-проверке', result['chance_nominal_plan_under_first_session_stress']),
    ]
    scenarios.extend((f'Фиксированный нотионал {money(amount)}', value)
                     for amount, value in result['fixed_real_notional_chance_under_first_session_stress'].items()
                     if Decimal(amount) > 0)
    body = ''.join(f'<tr><th scope="row">{label}</th><td>{pct(value)}</td></tr>' for label, value in scenarios)
    needed = result['growth_needed_above_contributions_usd']
    status = f'Нужен дополнительный рост {money(needed)}' if needed else 'Старт и взносы покрывают цель'
    return f'''
    <section class="results" aria-labelledby="results-title">
      <header class="result-head"><div><h2 id="results-title">Результат расчета</h2>
        <p>{result['months']} мес. · цель {money(goal)} · взнос {money(result['real_deposit_monthly_usd'])} в месяц</p>
      </div></header>
      <div class="cards">
        <article class="panel result-card" aria-labelledby="chance-title">
          <h3 id="chance-title">Модельная вероятность цели</h3>
          <strong class="value" data-testid="chance">{pct(chance)}</strong>
          <p>Оптимальная стратегия при бюджете до {delays} пропусков исполнения</p>
          <div class="detail">Модельный ориентир {pct(benchmark, 0)}</div>
        </article>
        <article class="panel result-card cash" aria-labelledby="cash-title">
          <h3 id="cash-title">Денежный контроль</h3>
          <strong class="value" data-testid="cash">{money(cash)}</strong>
          <p>Старт и взносы покрывают {pct(funding, 1)} цели</p>
          <progress value="{progress:.1f}" max="100" aria-label="Доля цели, покрытая стартом и взносами"></progress>
          <div class="detail" data-testid="gap">{status}</div>
        </article>
      </div>
      <div class="lower">
        <section class="panel contribution" aria-labelledby="funding-title">
          <h3 id="funding-title">Взнос для денежного счета</h3>
          <p class="value">{money(grid_payment)} <span>в месяц</span></p>
          <p>Минимум на денежной сетке $10 при нулевой реальной доходности</p>
        </section>
        <section class="panel pathways" aria-labelledby="mode-title">
          <h3 id="mode-title">Контрольные сценарии</h3>
          <table><thead><tr><th scope="col">Сценарий</th><th scope="col">Модельный шанс</th></tr></thead>
          <tbody>{body}</tbody></table>
        </section>
      </div>
      <details class="panel methods">
        <summary>Границы модели и версия расчета</summary>
        <p>Доходности и переходы заданы синтетическим законом. При стресс-проверке пропуск исполнения может
          зависеть от направления первой сессии месяца и оставшегося бюджета пропусков</p>
        <p>Счет в реальных долларах. Комиссия {h(result['state']['fees_bps'])} б.п. за сторону.
          Нулевая реальная доходность денег. Историческую вероятность достижения цели этот расчет не оценивает</p>
        <dl><dt>SHA-256 протокола</dt><dd>{h(result['protocol_sha256'])}</dd></dl>
      </details>
    </section>
    '''


def amount(name, label, value, minimum):
    return f'''<label for="{name}">{label}
      <input id="{name}" name="{name}" type="number" min="{minimum}" step="10" required value="{h(value)}">
    </label>'''


def screen(values, result, error):
    feedback = f'<div role="alert" class="alert">{h(error)}</div>' if error else ''
    return f'''<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>М08 · Финансовая цель</title>
  <link rel="stylesheet" href="/style.css">
  <script src="/app.js" defer></script>
</head>
<body>
  <header class="masthead"><div class="masthead-inner">
    <a class="brand" href="/">ВКР / М08</a><a class="nav" href="/">Новый расчет</a>
  </div></header>
  <main>
    <header class="heading"><h1>Финансовая цель</h1><p>От 36 до 60 месяцев · суммы в реальных долларах</p></header>
    <section class="panel controls" aria-labelledby="controls-title">
      <h2 id="controls-title">Параметры накопления</h2>
      <form id="goal-form" method="post" action="/calculate">
        <div class="fields">
          <label for="months">Срок, мес.
            <input id="months" name="months" type="number" min="36" max="60" step="1" required value="{h(values['months'])}">
          </label>
          {amount('initial', 'Стартовый капитал', values['initial'], 10)}
          {amount('deposit', 'Взнос за месяц', values['deposit'], 0)}
          {amount('goal', 'Цель', values['goal'], 10)}
          <button type="submit">Рассчитать</button>
        </div>
        <p id="progress" class="form-note" role="status">Шаг денежной сетки $10</p>
      </form>
    </section>
    {feedback}
    {result_screen(result) if result else ''}
  </main>
</body>
</html>'''
