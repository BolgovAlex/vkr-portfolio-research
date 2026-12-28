"""Review canonical Markdown navigation; historical scientific files stay unchanged."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import re

ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent


def main():
    checks=[]
    def check(name,value,detail=None):checks.append({'check':name,'passed':bool(value),'detail':detail})
    def read(name):return (ROOT/name).read_text(encoding='utf8')
    roadmap=read('ROADMAP.md');readme=read('README.md')
    headings=re.findall(r'^## (S\d{2})\.',roadmap,flags=re.M)
    check('one complete S01-S12 stage namespace',headings==[f'S{i:02d}' for i in range(1,13)],headings)
    for i in range(1,13):check(f'anchorS{i:02d}',f'<a id="s{i:02d}"></a>' in roadmap)
    start='<!-- roadmap-summary:start -->';end='<!-- roadmap-summary:end -->'
    table=lambda s:s.split(start,1)[1].split(end,1)[0]
    check('README synchronized summary',table(roadmap)==table(readme))
    check('no HTML deliverable links in README',not re.search(r'\]\([^)]*\.html(?:#[^)]*)?\)',readme))
    inventory=json.loads((OUT/'inventory.json').read_text(encoding='utf8'))
    original={x['path']:x for x in inventory['active_files']}
    for old in ['archive/history/roadmap_iterations.json','research/contracts/research_program.json']:
        d=json.loads(read(old))
        check('redirect '+old,d.get('status')=='superseded_by_canonical_markdown' and d.get('canonical_roadmap')=='../ROADMAP.md')
        archived=ROOT/'research'/d['archived_version']
        actual=hashlib.sha256(archived.read_bytes()).hexdigest()
        check('unchanged archival copy '+old,actual==original[old]['sha256_at_inventory'])
    for name in ['AGENTS.md','SETUP.md','archive/history/current_research_plan.md','research/contracts/protocol_draft.json']:
        check('canonical reference '+name,'ROADMAP.md' in read(name))
    index=read('research/iterations/README.md')
    check('iteration index points to canonical route','ROADMAP.md' in index)
    check('iteration index has no active I1/I2 table rows',not re.search(r'^\| I[12]:',index,flags=re.M))
    # Semantic requirements were checked against actual section text, not implied
    # solely by a count of files or by source-plan status labels.
    mandatory={
        'equities scale':'сотни отдельных акций' in roadmap,
        'free data and no WIND dependency':'Бесплатные данные' in roadmap and 'без зависимости от WIND' in roadmap,
        'ML and ensembles':'OOF' in roadmap and 'стекинг' in roadmap,
        'joint portfolio Kelly':'Kelly оптимизирует логарифм капитала всего портфеля' in roadmap,
        'Markowitz':'Марковиц' in roadmap,
        'costs rebalancing and risk restoration':'Порог полезности не отменяет' in roadmap and 'дрейф весов' in roadmap,
        'joint scenarios':'совместные сценарии' in roadmap.lower(),
        'annual adaptive VaR':'годовом эпизоде' in roadmap and 'VaR' in roadmap and 'исходные C' in roadmap,
        'fixed C T and distinct loss':'C минус NAV в T' in roadmap and 'просадка' in roadmap,
        'no silent failed-path deletion':'не исключаются из выборки молча' in roadmap,
        'chronological targets':'label_end < fit_at' in roadmap and 'label_available_at < fit_at' in roadmap,
        'final freeze and no reselection':'Повторно не выбирать победителя' in roadmap,
        'local application and whole positions':'Локальное приложение' in roadmap and 'целые позиции' in roadmap,
        'reproducibility and defense':'материалы защиты' in roadmap.lower() and 'сохраненных данных и кода' in roadmap,
    }
    for label,value in mandatory.items():check('requirement '+label,value)
    links=[]
    for name in ['ROADMAP.md','README.md']:
        p=ROOT/name
        for raw in re.findall(r'\]\(([^)]+)\)',read(name)):
            if '://' in raw:continue
            path,_,fragment=raw.partition('#');target=(p.parent/path).resolve() if path else p
            links.append({'from':name,'link':raw,'exists':target.exists()})
            check('local link '+name+' '+raw,target.exists())
    result={'created_at':datetime.now(timezone.utc).isoformat(),'status':'passed' if all(x['passed'] for x in checks) else 'requires_updates',
            'checks':checks,'failed':[x for x in checks if not x['passed']],
            'manual_requirement_review':'S01-S12 compared with I1-I9/R1-R7 and Hub W/G/R requirements; mapping_proposal.md preserves crosswalk. No source requirement marked complete by renumbering.',
            'advisory':'Keep exact Proposal/practice requirements and dates explicit under S12/S01 when verified. Current model/event statuses must be refreshed from final receipts before publication.',
            'sha256':{name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in ['ROADMAP.md','README.md']}}
    (OUT/'canonical_roadmap_review.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps({'status':result['status'],'checks':len(checks),'failed':result['failed']},ensure_ascii=False))
    return bool(result['failed'])


if __name__=='__main__':raise SystemExit(main())
