from pathlib import Path
import concurrent.futures, json, hashlib, urllib.request
from pypdf import PdfReader
from docx import Document

ROOT = Path(__file__).resolve().parent
sources = {
 'peterson': 'https://arxiv.org/pdf/1710.00431v2',
 'risk_kelly': 'https://web.stanford.edu/~boyd/papers/pdf/kelly.pdf',
 'robust_kelly': 'https://web.stanford.edu/~boyd/papers/pdf/robust_kelly.pdf',
 'gkx': 'https://www.nber.org/system/files/working_papers/w25398/w25398.pdf',
 'liao': 'https://arxiv.org/pdf/2503.00549v1',
 'wasserstein': 'https://arxiv.org/pdf/2302.13979v1',
 'conformal': 'https://arxiv.org/pdf/2608.01494v3',
 'boyd_trading': 'https://web.stanford.edu/~boyd/papers/pdf/cvx_portfolio.pdf',
 'bailey': 'https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf',
 'honey': 'https://www.econ.uzh.ch/dam/jcr%3Affffffff-961c-1dd9-ffff-ffffb4762fbf/honey.pdf',
 'gkx_final':'https://dachxiu.chicagobooth.edu/download/ML.pdf',
 'cvar':'https://sites.math.washington.edu/~rtr/papers/rtr179-CVaR1.pdf',
}
def fetch(item):
 name,url=item
 target=ROOT/'sources'/f'{name}.pdf'
 target.parent.mkdir(exist_ok=True)
 try:
  if not target.exists():
   with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=35) as r:data=r.read()
   if not data.startswith(b'%PDF'): raise ValueError('Not PDF')
   target.write_bytes(data)
  pdf=PdfReader(target)
  chunks=[f'\n===== PAGE {i+1} =====\n'+page.extract_text() for i,page in enumerate(pdf.pages)]
  (target.with_suffix('.txt')).write_text(''.join(chunks),encoding='utf-8')
  return {'id':name,'url':url,'pages':len(pdf.pages),'sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'status':'downloaded'}
 except Exception as e:return {'id':name,'url':url,'status':'error','message':str(e)}
with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
 results=list(pool.map(fetch,sources.items()))
(ROOT/'source_manifest.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
for result in results:print(json.dumps(result,ensure_ascii=False))
project=Path(r'C:\Users\bolgo\.codex\.chatgpt-projects\g-p-6ad36b85dec8819197441b153b6c2589')
for name,path in [('plan',project/'VKR_Research_Plan_v1.docx'),('hub',project/'output_vkr_review_20261112'/'VKR_Project_Hub_v3.docx')]:
 doc=Document(path)
 lines=[p.text for p in doc.paragraphs if p.text.strip()]
 for t in doc.tables:
  lines.extend(' | '.join(c.text for c in row.cells) for row in t.rows)
 (ROOT/f'{name}_verified.txt').write_text('\n'.join(lines),encoding='utf-8')
 print(name, 'paragraphs',len(doc.paragraphs),'tables',len(doc.tables))
