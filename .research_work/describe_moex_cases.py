from pathlib import Path
import csv,json
W=Path(__file__).resolve().parent;RAW=W/'stock_data_audit';OUT=W.parent/'data'/'moex_event_cases';OUT.mkdir(parents=True,exist_ok=True)
all_rows=[]
for t in ['YUKO','URKA','TNBP','RNHS']:
 rows=list(csv.DictReader((RAW/f'moex_{t}_all_boards.csv').open(encoding='utf-8',newline='')))
 for r in rows:
  d,b=r['TRADEDATE'],r['BOARDID']
  preferred=None
  if t=='YUKO':preferred='EQBR' if d<'2005-01-01' else 'EQNE'
  elif t=='URKA':preferred='EQNE' if d<'2010-09-09' else ('EQNL' if d<'2011-06-08' else ('EQBR' if d<'2013-09-02' else 'TQBR'))
  elif t=='TNBP':preferred='EQNE' if d<'2013-09-02' else 'TQNE'
  elif t=='RNHS':preferred='TQNE' if d<'2014-06-09' else 'TQBR'
  if b!=preferred:continue
  close=float(r['CLOSE']) if r['CLOSE'] else None;vol=float(r['VOLUME']) if r['VOLUME'] else 0
  all_rows.append({'series_id':'TNBP_RNHS' if t in ['TNBP','RNHS'] else t,'ticker':t,'date':d,'board':b,'close':close,'volume':vol,'has_observed_trade_price':bool(close and vol>0)})
all_rows.sort(key=lambda r:(r['series_id'],r['date']))
assert len({(r['series_id'],r['date']) for r in all_rows})==len(all_rows)
with (OUT/'daily_main_board_observations.csv').open('w',encoding='utf-8',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(all_rows[0]));w.writeheader();w.writerows(all_rows)
summary=[]
for series in ['YUKO','URKA','TNBP_RNHS']:
 rows=[r for r in all_rows if r['series_id']==series];traded=[r for r in rows if r['has_observed_trade_price']]
 summary.append({'series':series,'archive_start':rows[0]['date'],'archive_end':rows[-1]['date'],'rows':len(rows),'observed_trade_price_rows':len(traded),'first_observed_trade_date':traded[0]['date'],'last_observed_trade_date':traded[-1]['date'],'empty_after_last_trade_rows':sum(r['date']>traded[-1]['date'] for r in rows),'note':'close and volume >0 only proves an observed daily print, not the ability to execute any desired size at that price'})
out={'status':'observed event cases, not total-return series or completed event-aware backtest','summary':summary,'board_rule':'Explicit fixed chronological board rules; raw all-board histories retained for audit. No forward filling or assumed terminal cash flow.','ticker_mapping':{'old':'TNBP','new':'RNHS','effective_date':'2013-10-28','isin':'RU000A0HGPM9','registration':'1-01-55034-E','source':'https://www.moex.com/n4132?nt=104'},'rnhs_cash_event':{'ordinary_share_buyout_rub':67,'completion_date_reported':'2014-05-16','source':'https://www.rosneft.ru/Investors/shareholdersinfo/information_acquisition_rnh/','status':'issuer facts captured; account-specific receipt date and full dividend history not reconstructed; do not silently apply payout on last trade date'},'urka_events':{'suspension_effective':'2019-09-20','official_delisting':'2022-12-14','source':'https://www.moex.com/ru/issuehistory.aspx?code=URKA'},'yuko_terminal_payoff':'not reconstructed; do not assume last quote remains realizable or automatically set zero on last archive row'}
(OUT/'case_notes.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(summary,ensure_ascii=False,indent=2))
