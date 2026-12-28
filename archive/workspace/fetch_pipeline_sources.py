import concurrent.futures, hashlib, json, pathlib, urllib.request
from pypdf import PdfReader

root = pathlib.Path(__file__).resolve().parent / 'pipeline_sources'
root.mkdir(exist_ok=True)
sources = {
    'agent_laboratory': 'https://aclanthology.org/2025.findings-emnlp.320.pdf',
    'ai_scientist_v2': 'https://arxiv.org/pdf/2504.08066v1',
    'co_scientist': 'https://arxiv.org/pdf/2502.18864v2',
    'code_scientist': 'https://aclanthology.org/2025.findings-acl.692.pdf',
    'paperbench': 'https://raw.githubusercontent.com/mlresearch/v267/main/assets/starace25a/starace25a.pdf',
    'deepseek_prover': 'https://arxiv.org/pdf/2504.21801v2',
    'first_proof': 'https://arxiv.org/pdf/2602.05192v2',
}

def fetch(item):
    key, url = item
    pdf = root / (key + '.pdf')
    if not pdf.exists():
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 research reading'})
        with urllib.request.urlopen(req, timeout=60) as response:
            pdf.write_bytes(response.read())
    reader = PdfReader(pdf)
    pages = [p.extract_text() or '' for p in reader.pages]
    textpath = root / (key + '.txt')
    textpath.write_text('\n\n'.join(f'=== PDF PAGE {i+1} ===\n{x}' for i,x in enumerate(pages)), encoding='utf-8', errors='replace')
    return {'id':key,'url':url,'pdf':str(pdf),'text':str(textpath),'pages':len(pages),'sha256':hashlib.sha256(pdf.read_bytes()).hexdigest()}

results = []
with concurrent.futures.ThreadPoolExecutor(max_workers=7) as pool:
    for fut in concurrent.futures.as_completed([pool.submit(fetch, item) for item in sources.items()]):
        try:
            result = fut.result()
            results.append(result)
            print(result['id'], result['pages'], 'pages', flush=True)
        except Exception as error:
            print(type(error).__name__, str(error), flush=True)
(root / 'manifest.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
