"""Package verified CVM source ZIPs unchanged, with an audited manifest."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import zipfile

ROOT = Path(__file__).resolve().parent
TARGET = ROOT.parent / 'CVM_Brazil_Fundamentals_2010_2026.zip'


def fmt(n):
    return f'{n:,}'.replace(',', ' ')


def main():
    manifest = json.loads((ROOT / 'manifest.json').read_text())
    if manifest['status'] not in ['complete', 'partial']:
        raise RuntimeError('Audit is still in progress; packaging refused')
    records = [r for r in manifest['archives'] if r['status'] == 'verified']
    summary = manifest['summary']
    summary['csv_file_count'] = sum(1 for r in records for m in r['audit']['members'] if m['name'].lower().endswith('.csv'))
    summary['all_csv_rows'] = sum(m.get('rows', 0) for r in records for m in r['audit']['members'])
    summary['other_csv_rows'] = sum(m.get('rows', 0) for r in records for m in r['audit']['members'] if m.get('role') == 'other_csv')
    (ROOT / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    grouped = {}
    for kind in ['DFP', 'ITR']:
        rr = [r for r in records if r['kind'] == kind]
        cnpjs = set().union(*(set(r['audit']['metadata_cnpjs']) for r in rr))
        grouped[kind] = {
            'archives': len(rr), 'years': [r['year'] for r in rr],
            'bytes': sum(r['bytes'] for r in rr),
            'metadata_rows': sum(r['audit']['metadata_rows'] for r in rr),
            'financial_numeric_rows': sum(r['audit']['financial_numeric_rows'] for r in rr),
            'distinct_metadata_cnpjs': len(cnpjs),
            'uncompressed_member_bytes': sum(r['audit']['uncompressed_bytes'] for r in rr),
            'member_count': sum(r['audit']['member_count'] for r in rr),
            'csv_file_count': sum(1 for r in rr for m in r['audit']['members'] if m['name'].lower().endswith('.csv')),
            'all_csv_rows': sum(m.get('rows', 0) for r in rr for m in r['audit']['members']),
            'other_csv_rows': sum(m.get('rows', 0) for r in rr for m in r['audit']['members'] if m.get('role') == 'other_csv'),
        }
    readme = [
        'БРАЗИЛИЯ: ФАКТИЧЕСКИ СОБРАННЫЕ АРХИВЫ CVM DFP И ITR',
        'Дата получения: 13 ноября 2026 года (UTC).',
        '',
        '1. ЧТО НАХОДИТСЯ В ПАКЕТЕ',
        'Оригинальные годовые ZIP из официальных каталогов CVM: DFP 2010–2026 и ITR 2011–2026.',
        f"Успешно проверено {summary['verified_archives']} из {manifest['expected_archive_count']} запланированных архивов.",
        f"Неуспешных или непроверенных архивов: {summary['failed_or_unverified_archives']}.",
        f"Исходные ZIP: {fmt(summary['raw_zip_bytes'])} байт ({summary['raw_zip_bytes']/1e6:.2f} MB; десятичные единицы).",
        f"Внутри: {fmt(summary['member_count'])} файлов; {fmt(summary['uncompressed_member_bytes'])} байт после распаковки.",
        f"CSV-файлов: {fmt(summary['csv_file_count'])}; строк во всех CSV: {fmt(summary['all_csv_rows'])}.",
        f"Метаданные подач: {fmt(summary['metadata_rows'])} строк.",
        f"Числовые финансовые CSV: {fmt(summary['financial_numeric_rows'])} строк.",
        f"Уникальных CNPJ во всех метаданных: {fmt(summary['distinct_metadata_cnpjs_across_all_archives'])}.",
        f"Уникальных CNPJ во всех числовых финансовых CSV: {fmt(summary['distinct_financial_cnpjs_across_all_archives'])}.",
        '',
        'Это число строк исходных таблиц, а не число независимых наблюдений для ML.',
        'В таблицах одновременно встречаются отдельная и консолидированная отчётность,',
        'разные финансовые формы и сравнительные периоды. CNPJ не равен торгуемой акции.',
        'Полнота получения файлов не доказывает полноту каждого эмитента, периода или показателя.',
        '',
        '2. СОСТАВ ПО СЕМЕЙСТВАМ',
    ]
    for kind, g in grouped.items():
        readme.append(f"{kind}: {len(g['years'])} архивов, годы {min(g['years'])}–{max(g['years'])}; "
                      f"{fmt(g['bytes'])} байт ZIP; {fmt(g['metadata_rows'])} строк метаданных; "
                      f"{fmt(g['financial_numeric_rows'])} числовых строк; {fmt(g['distinct_metadata_cnpjs'])} CNPJ в метаданных.")
        readme.append(f"  {fmt(g['csv_file_count'])} CSV, {fmt(g['all_csv_rows'])} строк всех типов; "
                      f"{fmt(g['uncompressed_member_bytes'])} байт после распаковки.")
    readme += [
        '', '3. ПРОВЕРКА И ПРОИСХОЖДЕНИЕ',
        'Для каждого файла в manifest.json сохранены точный URL, даты, размер, SHA-256,',
        'HTTP-заголовки при новой загрузке и результаты проверки. DFP 2010 скопирован',
        'без изменения байтов из уже проверенного образца, полученного в тот же день.',
        'Каждый член каждого ZIP прочитан до конца; библиотека zipfile проверила CRC32.',
        'Каждый CSV разобран стандартным csv.DictReader: разделитель ;, кодировка ISO-8859-1.',
        'В манифесте указаны поля, число строк, уникальные CNPJ, даты, номера версий и',
        'сопоставление числовых версий с последними версиями в метаданных.',
        'Четыре параллельных публичных загрузки; автоматических повторов и обходов доступа нет.',
        'Исходные ZIP сохранены неизменными и помещены во внешний ZIP без повторной компрессии.',
        '', '4. ИСТОРИЧЕСКАЯ КОРРЕКТНОСТЬ: ЭТО НЕ ГОТОВАЯ PIT-БАЗА',
        'Дата отчётного периода DT_REFER не является датой доступности информации.',
        'Числовой CSV может содержать только последнюю исправленную редакцию. Старые подачи',
        'и их даты сохраняются в метаданных, но числовые значения ранних версий могут отсутствовать.',
        'Для исторического решения используйте DT_RECEB именно той версии, которой принадлежит факт.',
        'Для более ранних решений нужны прежние оригинальные документы либо честно отмеченный пропуск.',
        'Поздние сравнительные числа нельзя переносить назад к дате сравниваемого периода.',
        'Файл, скачанный без изменений в 2026 году, не является неизменённой редакцией 2010 года.',
        '',
        '2026 ГОД НЕПОЛНЫЙ. Обе серии за 2026 содержат только формы, доступные на момент снимка.',
        'Год ещё не завершён; поздние подачи и исправления не входят в текущую загрузку.',
        '', '5. КАК ИСПОЛЬЗОВАТЬ ДЛЯ ВКР',
        'Начните с метаданных вида dfp_cia_aberta_2010.csv внутри соответствующего ZIP.',
        'Связывайте факты с подачей по CNPJ_CIA, DT_REFER и VERSAO, а не только по названию компании.',
        'Сохраняйте CD_CVM, ID_DOC, DT_RECEB и LINK_DOC. Для финансовых форм важны',
        'GRUPO_DFP/GRUPO_ITR, MOEDA, ESCALA_MOEDA, ORDEM_EXERC, CD_CONTA и VL_CONTA.',
        'Консолидированную отчётность группы не смешивайте с индивидуальной юридического лица.',
        'Накопительный квартальный результат YTD не является отдельным кварталом.',
        'Нужны дополнительные исторические цены, листинги, классы акций и корпоративные события.',
        'Этот пакет не содержит готового торгового ledger, исторических весов индекса или мультипликаторов.',
        '', '6. ФАЙЛЫ',
        'raw/DFP/ и raw/ITR/ — оригинальные ZIP.',
        'manifest.json — подробный машиночитаемый аудит каждого архива и каждого CSV.',
        'preflight.json и *_directory.html — проверка доступных лет и ожидаемых размеров.',
        'LICENSES_AND_ATTRIBUTION.txt — поставщик, первичные URL, ODbL и условия атрибуции.',
        'collect_cvm_bulk.py — воспроизводимый загрузчик и аудит.',
        'package_cvm_bulk.py — упаковка исходных ZIP без повторной компрессии.',
        '', '7. КРАТКАЯ СВОДКА ПО ГОДАМ',
        'Семейство | год | байт ZIP | строк метаданных | CNPJ в метаданных | числовых строк | CNPJ в числовых CSV',
    ]
    for r in records:
        a = r['audit']
        readme.append(f"{r['kind']} | {r['year']} | {r['bytes']} | {a['metadata_rows']} | "
                      f"{a['metadata_unique_cnpj_count']} | {a['financial_numeric_rows']} | {a['financial_unique_cnpj_count']}")
    (ROOT / 'README_RU.txt').write_text('\n'.join(readme) + '\n', encoding='utf-8')
    (ROOT / 'bulk_summary.json').write_text(json.dumps({'summary': summary, 'by_kind': grouped}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    supporting = ['README_RU.txt', 'LICENSES_AND_ATTRIBUTION.txt', 'manifest.json', 'bulk_summary.json',
                  'preflight.json', 'DFP_directory.html', 'ITR_directory.html',
                  'collect_cvm_bulk.py', 'package_cvm_bulk.py']
    files = [ROOT / name for name in supporting] + [ROOT / r['relative_path'] for r in records]
    with zipfile.ZipFile(TARGET, 'w', compression=zipfile.ZIP_STORED, allowZip64=True) as out:
        for f in files:
            out.write(f, arcname='global_cvm_bulk/' + str(f.relative_to(ROOT)))
    expected_hashes = {'global_cvm_bulk/' + r['relative_path']: r['sha256'] for r in records}
    checks = []
    with zipfile.ZipFile(TARGET) as z:
        assert len(z.infolist()) == len(files)
        for name, expected in expected_hashes.items():
            info = z.getinfo(name)
            assert info.compress_type == zipfile.ZIP_STORED
            h = hashlib.sha256()
            with z.open(info) as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b''):
                    h.update(chunk)
            actual = h.hexdigest()
            if actual != expected:
                raise RuntimeError(f'Packaged original differs: {name}')
            checks.append({'path': name, 'sha256_match': True, 'compression': 'ZIP_STORED', 'bytes': info.file_size})
    h = hashlib.sha256()
    with TARGET.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    delivery = {'path': str(TARGET), 'bytes': TARGET.stat().st_size, 'sha256': h.hexdigest(),
                'created_at_utc': datetime.now(timezone.utc).isoformat(),
                'packaged_source_archives': len(checks), 'supporting_files': len(supporting),
                'raw_archives_identical_to_manifest': True,
                'raw_archives_recompressed': False, 'checks': checks}
    (ROOT / 'delivery_audit.json').write_text(json.dumps(delivery, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in delivery.items() if k != 'checks'}, ensure_ascii=False))
    print(json.dumps({'by_kind': grouped, 'summary': summary}, ensure_ascii=False))


if __name__ == '__main__':
    main()
