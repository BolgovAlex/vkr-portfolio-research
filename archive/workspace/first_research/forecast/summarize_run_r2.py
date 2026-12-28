"""Read the saved r2 run only. No estimator fitting or model reselection."""
import hashlib
import json
from pathlib import Path
import pandas as pd

root = Path(__file__).resolve().parents[3]
folder = root/'research/first_research/runs/forecast_pilot_20261117_r2_01'
summary = json.loads((folder/'summary.json').read_text(encoding='utf8'))
manifest = json.loads((folder/'run_manifest.json').read_text(encoding='utf8'))
assert summary['fits'] == 35 and manifest['status'] == 'completed_forecast_research'
assert manifest['configuration_sha256'] == '3a749e5b648f86874f4e3556fddd1adc6115d5cfb420dffb6c86afc6f6c06d13'

rows = []
yearly = []
for track, metrics, name in [('market', summary['evaluation_metrics'], 'metrics_by_date.csv'),
                             ('fundamental_common_support', summary['fundamental_track']['metrics'], 'fundamental_metrics_by_date.csv')]:
    for model, values in metrics.items():
        rows.append({'track': track, 'model': model, **values})
    daily = pd.read_csv(folder/name, parse_dates=['signal_date'])
    daily['year'] = daily['signal_date'].dt.year
    for (year, model), group in daily.groupby(['year', 'model']):
        yearly.append({'track': track, 'year': year, 'model': model, 'dates': len(group),
                       'scored_rows': int(group['n'].sum()), 'MSE': group['MSE'].mean(), 'MAE': group['MAE'].mean(),
                       'OOS_R2': 1-group['MSE'].sum()/group['benchmark_MSE'].sum(),
                       'mean_rank_IC': group['rank_IC'].mean()})
pd.DataFrame(rows).to_csv(folder/'result_tables.csv', index=False)
pd.DataFrame(yearly).to_csv(folder/'yearly_metrics.csv', index=False)
fund_daily = pd.read_csv(folder/'fundamental_metrics_by_date.csv')
delta = fund_daily.pivot(index='signal_date', columns='model', values='MSE')
delta = delta[['fixed_market', 'fixed_fundamental']]
delta['fundamental_minus_market_MSE'] = delta['fixed_fundamental']-delta['fixed_market']
delta.to_csv(folder/'fundamental_daily_MSE_delta.csv')
market_daily = pd.read_csv(folder/'metrics_by_date.csv')
market_counts = market_daily[market_daily['model']=='historical']['n']
f = summary['fundamental_track']['metrics']
relative_gain = 100*(f['fixed_market']['MSE']-f['fixed_fundamental']['MSE'])/f['fixed_market']['MSE']
wins = int((delta['fundamental_minus_market_MSE'] < 0).sum())
errors = pd.read_csv(folder/'error_correlations.csv', index_col=0)

def table(metrics, order):
    result = ['| Модель | OOS R2 к историческому контролю | MSE | MAE | Средний Rank IC |',
              '|---|---:|---:|---:|---:|']
    for key, label in order:
        m = metrics[key]
        ic = 'не определен' if m['mean_rank_IC'] is None else f"{m['mean_rank_IC']:.5f}"
        result.append(f"| {label} | {100*m['OOS_R2']:.4f}% | {m['MSE']:.8f} | {m['MAE']:.6f} | {ic} |")
    return '\n'.join(result)

text = f'''# Первый прогнозный пилот: фактический результат r2

Статус: выполнено одно заранее разрешенное исследование; 35 из 35 обучений завершились. Повторного подбора после просмотра позднего пилота нет. Расчет моделей и метрик занял {summary['elapsed_seconds']:.2f} секунды; загрузка и подготовка данных в это время не входят. Проверка другим исполнителем ожидается.

Вопрос: дают ли простые обучаемые модели и их равное среднее улучшение месячного прогноза относительно исторического среднего по бумаге? Отдельная проверка: помогают ли четыре доступных к сигналу годовых финансовых поля фиксированному Ridge на одинаковом покрытии?

На полном рыночном покрытии улучшения к историческому контролю не получено. Равное среднее не улучшило выбранный Ridge. На общем фундаментальном покрытии фиксированный Ridge с финансовыми полями уменьшил MSE лишь на {relative_gain:.4f}% относительно того же Ridge без них; MAE и средний Rank IC стали немного хуже. Это маленькое описательное различие, не доказательство устойчивого преимущества или научной новизны.

## Что было зафиксировано до обучения

Протокол r2 принят до запуска, коммит c30322d33ed6749aa69eb1c998b8c399d9229aaa. Конфиг SHA256: 3a749e5b648f86874f4e3556fddd1adc6115d5cfb420dffb6c86afc6f6c06d13. Код SHA256: 48204aa127445284f5d55b2d1c31de83e1627c18f5613042568790e025d0acc9. До первого обучения r1 заменен на r2 из-за слишком старой отчетности. Заранее введена граница возраста 550 дней; модельные исходы до этого решения не исследовались. Старые документы сохранены.

Разбиение по времени: подбор по январю 2014 - ноябрю 2016, поздний исследовательский пилот по январю 2017 - ноябрю 2021, 59 месяцев. Параметры выбраны только по раннему отрезку: Ridge alpha=10000, бустинг с 7 листьями. Обучение ежегодное, на расширяющемся прошлом с завершенными и доступными метками; все бумаги даты остаются вместе. Данные 2022-2025 не читались. Seed=20261117; 15 обучений на подбор, 10 на позднюю рыночную проверку, 10 на фундаментальную пару.

## Рыночный трек

В исходном допущенном массиве 497 бумаг. На 59 оценочных датах после требования достаточной прошлой истории осталось от {int(market_counts.min())} до {int(market_counts.max())} известных меток на дату, всего 27 799 строк «бумага - месяц». Еще 22 выпущенных прогноза не имеют следующей известной метки в сохраненном снимке; они сохранены и не исключались из выдачи по знанию будущего. Ошибки оцениваются на одном общем для моделей наборе известных меток. MSE и MAE усредняются с одинаковым весом каждой даты; доходности измеряются долями единицы.

{table(summary['evaluation_metrics'], [('historical','Историческое среднее'),('zero','Нулевой прогноз'),('ridge','Выбранный Ridge'),('hgb','Выбранный бустинг'),('equal_mean','Равное среднее Ridge и бустинга')])}

Корреляция ошибок Ridge и бустинга, объединенных по всем оценочным строкам: {errors.loc['pred_ridge','pred_hgb']:.5f}. Это диагностическая характеристика этой выборки; она не заменяет проверку устойчивости по времени и не служит доказательством эффективности ансамбля.

## Фундаментальная абляция

Парные модели - фиксированный Ridge alpha=100 с одинаковым обучением, датами и строками. Это отдельный эксперимент на общем покрытии, поэтому его абсолютные ошибки нельзя сравнивать с ошибками полного рыночного трека как доказательство пользы финансовых признаков. Добавлены equity/assets, annual net_income/assets_end, annual CFO/assets_end и возраст отчетности. Это прокси с активами на конец периода, а не ROA по средним активам. Для обоих вариантов одни и те же 16 713 строк за 59 месяцев, от 217 до 340 бумаг на дату. Поля только из согласованных годовых контекстов, подача строго раньше сигнала, возраст от конца периода до сигнала не более 550 дней.

{table(f, [('historical','Историческое среднее на общем покрытии'),('zero','Нулевой прогноз на общем покрытии'),('fixed_market','Ridge100: только рыночные поля'),('fixed_fundamental','Ridge100: рыночные и финансовые поля')])}

Разница OOS R2 между парой: {100*(f['fixed_fundamental']['OOS_R2']-f['fixed_market']['OOS_R2']):.4f} процентного пункта. Уменьшение MSE наблюдается в {wins} из 59 месяцев. Число месяцев и годовые таблицы являются дополнительным описанием сохраненных результатов; после них модели не менялись. Формальная проверка статистической значимости в этот пилот не была заранее включена и здесь не заявляется.

## Что означает результат и что еще открыто

- Простые модели не выиграли на полном покрытии по зарегистрированной основной ошибке. Это допустимый отрицательный исследовательский результат, а не основание подбирать вариант по уже просмотренному позднему пилоту.
- Четыре финансовых признака не дали убедительной прибавки в этой ограниченной паре. Это не проверка всех фундаментальных показателей, горизонтов или моделей.
- Совокупность составлена ретроспективно по участникам индекса на конец 2021 года, а не по историческому составу на каждую дату. Она не устраняет смещение выживших или доступности данных.
- Историческая идентичность research_symbol и привязка тикер-CIK не доказаны. Жестко исключены CTRA и FB; мягкие флаги ABC/ANTM/BF.B/BRK.B сохранены. Прямое использование для финальных инвестиционных выводов требует дополнительной приемки данных.
- Прогнозируется аналитическая доходность adjusted close. Это не исполнимая цена и не портфельный результат. Комиссии, исполнение, денежные корпоративные события, Kelly, ребалансировка и годовой VaR здесь не проверялись.
- Времена доступности цен и date-only доступность SEC являются раскрытыми исследовательскими конвенциями, а не восстановлением всех первых версий данных и точных моментов публикации.
- Пилот 2017-2021 уже просмотрен. Он не становится защищенным финальным тестом. Новые вопросы, признаки и ансамбли требуют отдельного протокола с бюджетом и раскрытием повторного использования исследовательских данных.
- Приемка G1/G2, выбор финального метода ВКР, научная новизна и подтверждение научного руководителя остаются открыты.

Сохранены frozen_config.json, input_hashes.json, environment.json, 35 попыток в attempts.jsonl, подготовленная панель, ранние и поздние прогнозы, фундаментальные парные прогнозы, метрики по датам и годам, корреляции ошибок и summary.json. Фундаментальные входные хеши, обе проверки до/после чтения и полный допуск находятся в summary.json -> fundamental_track. Таблицы этой сводки воспроизводятся программой summarize_run_r2.py из сохраненных результатов без повторного обучения.
'''
(folder/'result_summary.md').write_text(text, encoding='utf8')

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
receipt = {'run_id': folder.name, 'summary_type': 'descriptive_saved_result_only', 'new_model_fits': 0,
           'code_used_for_summary_sha256': sha(Path(__file__)), 'independent_review': 'pending',
           'run_manifest_sha256': sha(folder/'run_manifest.json'),
           'output_hashes': {p.name:sha(p) for p in folder.iterdir() if p.is_file() and p.name!='result_review_receipt.json'}}
(folder/'result_review_receipt.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
print(json.dumps({'result_summary': str(folder/'result_summary.md'), 'relative_fundamental_MSE_gain_pct':relative_gain,
                  'fundamental_MSE_improved_dates':wins, 'market_scored_assets_range':[int(market_counts.min()),int(market_counts.max())],
                  'new_model_fits':0}))
