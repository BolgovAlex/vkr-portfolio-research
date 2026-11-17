"""Readable tables from one completed fixed run; no fits or method selection."""
from pathlib import Path
import json,hashlib
import pandas as pd

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/model_families_20261117'
RUN=ROOT/'runs/model_families_20261117/run02'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
    d=json.loads((RUN/'summary.json').read_text(encoding='utf8'));assert d['status']=='completed' and d['fits']==40
    table=[]
    for track,key in [('raw','raw_metrics'),('residual','residual_metrics')]:
        for model,values in d[key].items():table.append({'track':track,'model':model,**values})
    pd.DataFrame(table).to_csv(OUT/'scores.csv',index=False)
    contrasts=[]
    for track,key in [('raw','raw_contrasts'),('residual','residual_contrasts')]:
        for item in d[key]:contrasts.append({'track':track,**item})
    pd.DataFrame(contrasts).to_csv(OUT/'contrasts.csv',index=False)
    attempts=[json.loads(s) for s in (RUN/'attempts.jsonl').read_text(encoding='utf8').splitlines() if s.strip()]
    warnings=[]
    for attempt in attempts:
        if attempt['warnings']:warnings.append({'attempt_id':attempt['attempt_id'],'n_iter':attempt.get('n_iter'),'warnings':attempt['warnings']})
    (OUT/'convergence.json').write_text(json.dumps({'fit_attempts':len(attempts),'warnings':warnings,'parameters_changed_after_warning':False},ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    lines=['## Фактический результат',
        '',f"Выполнено40обучений. Время вычислений после подготовки: {d['elapsed_seconds']:.2f}с. Сохранены два разных целевых трека; их MSE нельзя сравнивать между собой как один рейтинг.",
        '', '| Трек | Метод | MSE | R² к своему историческому контролю | R² к нулю | MAE, п.п. | Средний Rank IC |',
        '| --- | --- | ---: | ---: | ---: | ---: | ---: |']
    for row in table:
        fmt=lambda x:'не определен' if x is None else f'{x:.5f}'
        z=row.get('OOS_R2_vs_zero')
        lines.append(f"| {row['track']} | {row['model']} | {row['MSE']:.9f} | {100*row['OOS_R2']:.4f}% | {'не рассчитывался' if z is None else f'{100*z:.4f}%'} | {100*row['MAE']:.5f} | {fmt(row['mean_rank_IC'])} |")
    lines+=['','| Трек | Метод против своего исторического контроля | Снижение MSE | Блочный интервал95% | Месяцев лучше |',
            '| --- | --- | ---: | ---: | ---: |']
    for row in contrasts:
        lo,hi=row['CI95'];lines.append(f"| {row['track']} | {row['model']} | {100*row['relative_MSE_reduction']:.4f}% | [{100*lo:.4f}%; {100*hi:.4f}%] | {row['months_improved']} из59 |")
    lines+=['',f"Записей обучения с предупреждениями: {len(warnings)} из40. Они сохранены в [convergence.json](convergence.json); число итераций и конфигурации после результатов не менялись.",
        '', 'Первый запуск завершился после одного Ridge-fit из-за ошибки записи n_iter_=None. До вычисления прогнозов и метрик. Исправлена только телеметрия; первый запуск сохранен. Исправленный запуск выполнил все40обучений. Итого41попытка fit, из них одна не дала оценочного результата. [Свидетельство ошибки](instrumentation_failure.json).',
        '', 'Результат относится к фиксированным конфигурациям, повторно используемому разработочному периоду и аналитическим доходностям. Не установлены доходность портфеля, риск, переносимость или превосходство целого семейства алгоритмов.',
        '', '[Прогнозы и сводка запуска](../../../runs/model_families_20261117/run02/summary.json), [таблицы](scores.csv), [контрасты](contrasts.csv), [метрики по годам](../../../runs/model_families_20261117/run02/metrics_by_year.csv).']
    p=OUT/'README.md';text=p.read_text(encoding='utf8')
    text=text.replace('Статус: протокол и код подготовлены до обучения; запуск ожидает фиксации точного хеша. Настройки не выбираются по результатам этого эксперимента.',
                      'Статус: исправленный запуск run02 завершен,40обучений. Настройки заранее зафиксированы; первый технически неудачный запуск сохранен.')
    if '## Фактический результат' in text:text=text.split('## Фактический результат')[0]
    p.write_text(text.rstrip()+'\n\n'+'\n'.join(lines)+'\n',encoding='utf8')
    print(json.dumps({'status':'formatted_saved_results','fits':0,'warnings':len(warnings)}))
if __name__=='__main__':main()
