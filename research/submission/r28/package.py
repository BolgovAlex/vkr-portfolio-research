"""Собирает R28 поверх принятого архива R27 и проверяет новый комплект."""

from argparse import ArgumentParser
import importlib.util
from io import BytesIO
import json
from pathlib import Path
import posixpath
import re
from shutil import copyfile, copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r28_build'
OVERLAY = 'checks/post_r28'
SUPPORT = f'{BUILD}/market_marks_inputs.zip'
MANUSCRIPT = 'research/submission/M09_MANUSCRIPT.md'
BRIDGE = 'research/algorithm_growth/annual_market_marks/listing_bridge'
WITHIN_SIGN = 'research/algorithm_growth/annual_joint_caps/information_series/within_sign'
FORECAST_TAIL = 'research/s09_conditional_path_2020/forecast_tail_robustness'
MEDTRONIC = 'research/s04_calendar_addendum/medtronic_drip'
S02 = 'research/s02_extension_1990/near_threshold_reconciliation/threshold_sensitivity'


def helpers():
    sibling = 'r27_build' if HERE.parent.name == 'checks' else 'r27'
    spec = importlib.util.spec_from_file_location('vkr_r27_builder', HERE.parent / sibling / 'package.py')
    r27 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(r27)
    r26 = r27.previous()
    layers, archive = r26.previous_tools()
    return r26, archive, (OVERLAY, r27.OVERLAY, r26.OVERLAY, *layers)


def abstracts(markdown):
    russian, _, english = markdown.split('## Аннотация\n', 1)[1].partition('## Abstract\n')
    english = english.split('## 1 Введение\n', 1)[0]
    contents = {'formal/ABSTRACT_RU.txt': russian.strip(), 'formal/ABSTRACT_EN.txt': english.strip()}
    if any(not body or len(body) > 2000 for body in contents.values()):
        raise ValueError('Аннотации отсутствуют либо превышают 2000 знаков')
    return {name: (text + '\n').encode() for name, text in contents.items()}


def bridge_support(market_archive, protocol, helper):
    data = BytesIO()
    with ZipFile(market_archive) as source, ZipFile(data, 'w') as destination:
        for key, name in sorted(protocol['archive_members'].items()):
            member = source.read(name)
            if helper.sha256(member) != protocol['input_sha256'][key]:
                raise ValueError(f'Исходный слой котировок отличается: {name}')
            entry = ZipInfo(name, date_time=(2026, 12, 2, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            destination.writestr(entry, member, compress_type=ZIP_DEFLATED, compresslevel=9)
    return data.getvalue()


def rebase_links(text, source, destination, manifest, known, layers, repository, helper, archive_links):
    def replace(match):
        relative, separator, fragment = match.group(1).partition('#')
        if source == MANUSCRIPT and relative in archive_links:
            if relative not in known:
                raise ValueError(f'В архиве отсутствует ссылка рукописи: {relative}')
            path = posixpath.relpath(relative, posixpath.dirname(destination) or '.')
            return f']({path}{separator}{fragment})'
        return helper.rebased(match.group(0), source, destination, manifest, known, layers, repository)

    return helper.LINK.sub(replace, text)


def build(base, repository, pdf, market_archive, output, manifest):
    if output.exists():
        raise ValueError(f'Выходной архив уже существует: {output}')
    helper, archive, layers = helpers()
    payload = archive.read_base(base, manifest['base_archive'])
    known = payload.keys() | {f'{OVERLAY}/{name}' for name in manifest['sources']}
    targets = json.loads((HERE / 'link_targets.json').read_bytes())
    archive_links = set(targets['archive']) | targets['repository'].keys()
    for name, digest in manifest['sources'].items():
        if not helper.safe_relative(name):
            raise ValueError(f'Некорректный исходный путь: {name}')
        data = helper.checked_file(repository / name, digest)
        destination = f'{OVERLAY}/{name}'
        front = helper.FRONT.get(name)
        if name.endswith('.md'):
            payload[f'{BUILD}/original/{name}'] = data
            for path in filter(None, (destination, front)):
                text = rebase_links(data.decode(), name, path, manifest, known, layers, archive.REPOSITORY,
                                    helper, archive_links)
                payload[path] = text.encode()
        else:
            payload[destination] = data
            if front:
                payload[front] = data
    payload.update(abstracts(payload[f'{BUILD}/original/{MANUSCRIPT}'].decode()))
    protocol = json.loads(payload[f'{OVERLAY}/{BRIDGE}/protocol.json'])
    payload[SUPPORT] = bridge_support(market_archive, protocol, helper)
    payload['VKR.pdf'] = helper.checked_file(pdf, manifest['pdf']['sha256'])
    for name in ('manifest.json', 'package.py', 'link_targets.json'):
        payload[f'{BUILD}/{name}'] = (HERE / name).read_bytes()
    guide = (HERE / 'README.md').read_text()
    for name in ('STAGE_UPDATE.md', 'formal/README.md'):
        guide = guide.replace(f'](../{name})', f'](../../{name})')
    payload[f'{BUILD}/README.md'] = guide.encode()
    for name, target in (('README.md', f'{BUILD}/README.md'),
                         ('STAGE_UPDATE.md', f'{OVERLAY}/research/submission/STAGE_UPDATE.md')):
        payload[name] = f'# Редакция R28\n\n[Изменения и проверка]({target})\n\n'.encode() + payload[name]
    archive.write_archive(output, payload)
    print(json.dumps({'files': len(payload), 'sha256': helper.sha256(output.read_bytes())}))


def verify(root, manifest):
    from pypdf import PdfReader

    helper, _, _ = helpers()
    rows = (root / 'SHA256SUMS').read_text().splitlines()
    sums = dict(line.split('  ', 1)[::-1] for line in rows)
    if len(rows) != len(sums):
        raise ValueError('Повторяющийся путь в SHA256SUMS')
    for name, digest in sums.items():
        if not helper.safe_relative(name):
            raise ValueError(f'Путь вне архива: {name}')
        helper.checked_file(root / name, digest)
    for name, digest in manifest['sources'].items():
        position = f'{BUILD}/original/{name}' if name.endswith('.md') else f'{OVERLAY}/{name}'
        if sums[position] != digest:
            raise ValueError(f'Изменился исходник: {name}')
    for name, digest in manifest['preserved_members'].items():
        if sums[name] != digest:
            raise ValueError(f'Изменился принятый файл R27: {name}')
    for name, content in abstracts((root / BUILD / 'original' / MANUSCRIPT).read_text()).items():
        if (root / name).read_bytes() != content:
            raise ValueError(f'Аннотация отличается от рукописи: {name}')
    if sums['defense/VKR_DEFENSE.pptx'] != manifest['sources']['research/submission/defense/VKR_DEFENSE.pptx']:
        raise ValueError('Слайды защиты отличаются от принятого исходника')
    if sums['VKR.pdf'] != manifest['pdf']['sha256']:
        raise ValueError('Итоговый PDF отличается')
    pages = PdfReader(root / 'VKR.pdf').pages
    words = ' '.join(' '.join(page.extract_text().split()) for page in pages)
    if len(pages) != manifest['pdf']['pages'] or not all(mark in words for mark in manifest['pdf']['markers']):
        raise ValueError('Пропало численное свидетельство или обязательный раздел PDF')
    links = {ref.get_object().get('/A', {}).get('/URI') for page in pages for ref in page.get('/Annots', [])}
    if not set(manifest['pdf']['required_links']) <= links:
        raise ValueError('В PDF отсутствуют ссылки на новые расчеты')
    project_links = {link for link in links if link and
                     link.startswith('https://github.com/BolgovAlex/vkr-portfolio-research/')}
    if project_links != set(manifest['pdf']['repository_links']):
        raise ValueError('Ссылки на проект отличаются от проверенного списка')
    targets = json.loads((HERE / 'link_targets.json').read_bytes())
    if not all(name in words and name in sums for name in targets['archive']):
        raise ValueError('Архивная ссылка в PDF не читается или ведет к отсутствующему файлу')
    if re.search(r'%D[01]%[0-9A-F]{2}', words, re.IGNORECASE):
        raise ValueError('В PDF напечатан кодированный якорь вместо имени архивного файла')
    for name in ('M09_MANUSCRIPT.md', 'defense/DEFENSE_QA.md', f'{BUILD}/README.md'):
        for match in helper.LINK.finditer((root / name).read_text()):
            link = match.group(1).partition('#')[0]
            if link and not link.startswith('mailto:') and '://' not in link:
                local = (root / Path(name).parent / unquote(link)).resolve()
                if not local.is_relative_to(root) or not local.is_file():
                    raise ValueError(f'Ссылка не разрешается: {name}, {link}')
    print(json.dumps({'files_verified': len(sums), 'pdf_pages': len(pages)}))


def verify_research(root):
    with TemporaryDirectory(prefix='vkr-r28-research-') as folder:
        replay = Path(folder)
        copytree(root / OVERLAY / 'research', replay / 'research')
        copytree(root / 'checks/annual_joint_caps', replay / 'research/algorithm_growth/annual_joint_caps',
                 dirs_exist_ok=True)
        scenario = 'research/s09_conditional_path_2020'
        copytree(root / 'checks/post_r26' / scenario / 'annual_forecast_pair',
                 replay / scenario / 'annual_forecast_pair', dirs_exist_ok=True)
        copytree(root / 'checks/post_r27' / scenario / 'hp_carry_sensitivity',
                 replay / scenario / 'hp_carry_sensitivity', dirs_exist_ok=True)
        external = {
            'checks/settlement_replay': ['research/s04_next/daily_calendar.csv'],
            'checks/post_r23': ['research/s04_next/trade_dates.csv'],
            'checks/post_r25': ['research/algorithm_growth/annual_market_marks/cta_result.json'],
            'checks/post_r27': [f'research/algorithm_growth/annual_market_marks/{name}' for name in
                                ('nasdaq_result.json', 'dec01_prices.csv', 'dash_alternate/bars.csv')],
        }
        for layer, paths in external.items():
            for name in paths:
                target = replay / name
                target.parent.mkdir(parents=True, exist_ok=True)
                copyfile(root / layer / name, target)
        subprocess.run([sys.executable, '-B', 'run.py', '--check'], cwd=replay / WITHIN_SIGN, check=True)
        for path in (WITHIN_SIGN, FORECAST_TAIL):
            output = subprocess.check_output([sys.executable, '-B', f'{path}/verify_independent.py', '.'], cwd=replay)
            if output != (replay / path / 'independent_result.txt').read_bytes():
                raise ValueError(f'Независимый расчет отличается: {path}')
        for path in (FORECAST_TAIL, MEDTRONIC, S02):
            subprocess.run([sys.executable, '-B', f'{path}/audit.py', '--check'], cwd=replay, check=True)
        subprocess.run([sys.executable, '-B', f'{BRIDGE}/audit.py', '--source-archive', str(root / SUPPORT),
                        '--check'], cwd=replay, check=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    assemble = commands.add_parser('build')
    for name in ('base-zip', 'repo-root', 'pdf', 'market-archive', 'output'):
        assemble.add_argument(f'--{name}', type=Path, required=True)
    check = commands.add_parser('verify')
    check.add_argument('--root', type=Path, default=HERE.parents[1])
    check.add_argument('--research', action='store_true')
    args = parser.parse_args()
    manifest = json.loads((HERE / 'manifest.json').read_bytes())
    if args.command == 'build':
        build(args.base_zip, args.repo_root.resolve(), args.pdf, args.market_archive, args.output, manifest)
    else:
        verify(args.root.resolve(), manifest)
        if args.research:
            verify_research(args.root.resolve())
