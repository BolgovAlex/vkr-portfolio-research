"""Синтетический эксперимент разбора SEC-заголовка без доступа к источникам

Функция намеренно принимает только узкий формат и отклоняет неоднозначный
ввод - требуются совпадающие имена и даты в оболочке и внутреннем заголовке,
непосредственный COMPANY DATA внутри FILER и закрытые документы
Число документов и их SEQUENCE сверяются с заголовком и формой
Формальные закрывающие маркеры не доказывают полноту или происхождение байтов
Прием SEC возвращается как 14 цифр из заголовка, не как публикация
Реальные документы этой версией не обрабатывались
"""

import argparse
import re
from datetime import date, datetime


def _one_field(header, label, value_pattern):
    # Считаем и неканонические варианты метки, чтобы дубль нельзя было скрыть
    # пробелом, регистром или отступом
    words = rb"[ \t]+".join(label.split())
    pattern = rb"(?mi)^[ \t]*" + words + rb"[ \t]*:[^\r\n]*\r?$"
    matches = list(re.finditer(pattern, header))
    if len(matches) != 1:
        raise ValueError("метка отсутствует или неоднозначна")
    canonical = rb"(?-i:" + words + rb")[ \t]*:[ \t]*(" + value_pattern + rb")[ \t]*\r?"
    match = re.fullmatch(canonical, matches[0].group())
    if not match:
        raise ValueError("некорректное поле верхнего уровня")
    return match.group(1).decode("ascii")


def _indent(line):
    prefix = line[:len(line) - len(line.lstrip(b" \t"))]
    return len(prefix.expandtabs(8))


def _filer_cik(header):
    lines = header.splitlines()
    filer_like = [i for i, line in enumerate(lines)
                  if re.match(rb"^[ \t]*FILER[ \t]*:", line, re.I)]
    if len(filer_like) != 1 or not re.fullmatch(rb"FILER:[ \t]*", lines[filer_like[0]]):
        raise ValueError("FILER отсутствует или неоднозначен")

    filer = []
    for line in lines[filer_like[0] + 1:]:
        if line and not line.startswith((b" ", b"\t")):
            break
        filer.append(line)

    company_like = [i for i, line in enumerate(filer)
                    if re.match(rb"^[ \t]*COMPANY[ \t]+DATA[ \t]*:", line, re.I)]
    if len(company_like) != 1:
        raise ValueError("COMPANY DATA отсутствует или неоднозначен")
    start = company_like[0]
    if not re.fullmatch(rb"[ \t]+COMPANY[ \t]+DATA[ \t]*:[ \t]*", filer[start]):
        raise ValueError("COMPANY DATA не является вложенным разделом FILER")
    company_indent = _indent(filer[start])
    if company_indent != min(_indent(line) for line in filer if line.strip()):
        raise ValueError("COMPANY DATA не является непосредственным разделом FILER")
    company = []
    for line in filer[start + 1:]:
        if line.strip() and _indent(line) <= company_indent:
            break
        company.append(line)

    key_pattern = rb"^[ \t]*CENTRAL[ \t]+INDEX[ \t]+KEY[ \t]*:"
    all_keys = [line for line in filer if re.match(key_pattern, line, re.I)]
    keys = [line for line in company if re.match(key_pattern, line, re.I)]
    if len(all_keys) != 1 or len(keys) != 1:
        raise ValueError("CIK отсутствует, повторен или находится вне COMPANY DATA")
    key = re.fullmatch(rb"[ \t]+CENTRAL[ \t]+INDEX[ \t]+KEY[ \t]*:[ \t]*([0-9]{1,10})[ \t]*", keys[0])
    if not key or _indent(keys[0]) <= company_indent:
        raise ValueError("некорректный CIK")
    key_indent = _indent(keys[0])
    if key_indent != min(_indent(line) for line in company if line.strip()):
        raise ValueError("CIK не является непосредственным свойством COMPANY DATA")
    for line in company:
        if not line.strip():
            continue
        # Вложенный раздел, перенос строки или отступ другого уровня скрывают
        # контекст CIK. Такие варианты консервативно не разбираются
        if not re.fullmatch(rb"[ \t]+[A-Z][A-Z0-9 -]*[ \t]*:[ \t]*[^ \t\r\n][^\r\n]*", line):
            raise ValueError("неоднозначное свойство COMPANY DATA")
        if _indent(line) != key_indent:
            raise ValueError("неоднозначный уровень свойств COMPANY DATA")
    return str(int(key.group(1)))


def _envelope(raw, accession, filed_date, form):
    # Консервативная формальная проверка SGML, не проверка содержимого. Любой
    # повтор, вложенность или неканонический маркер ведет к отказу
    tags = list(re.finditer(rb"<\s*/?\s*(?:SEC-DOCUMENT|SEC-HEADER|DOCUMENT)\b[^>]*>", raw, re.I))
    if len(tags) < 6 or [tag.group() for tag in tags[:3]] != [b"<SEC-DOCUMENT>", b"<SEC-HEADER>", b"</SEC-HEADER>"]:
        raise ValueError("нет канонического начала оболочки")
    if tags[-1].group() != b"</SEC-DOCUMENT>" or not re.fullmatch(rb"[ \t\r\n]*", raw[tags[-1].end():]):
        raise ValueError("SEC-DOCUMENT не закрыт или имеет продолжение")
    start, end = tags[1:3]
    accession_bytes = accession.encode("ascii")
    date_bytes = filed_date.replace("-", "").encode("ascii")
    expected_prefix = (rb"[ \t\r\n]*<SEC-DOCUMENT>" + re.escape(accession_bytes)
                       + rb"\.txt : " + date_bytes + rb"\r?\n")
    if not re.fullmatch(expected_prefix, raw[:start.start()]):
        raise ValueError("внешние accession или дата SEC-DOCUMENT не совпадают")
    header = raw[start.end():end.start()]
    expected_header_line = re.escape(accession_bytes) + rb"\.hdr\.sgml : " + date_bytes + rb"\r?\n"
    if not re.match(expected_header_line, header):
        raise ValueError("внешние accession или дата SEC-HEADER не совпадают")

    pos = 3
    previous_end = end.end()
    types = []
    sequences = []
    while pos < len(tags) - 1:
        if pos + 1 >= len(tags) - 1 or tags[pos].group() != b"<DOCUMENT>" or tags[pos + 1].group() != b"</DOCUMENT>":
            raise ValueError("DOCUMENT отсутствует, вложен или не закрыт")
        doc_start, doc_end = tags[pos:pos + 2]
        if not re.fullmatch(rb"[ \t\r\n]*", raw[previous_end:doc_start.start()]):
            raise ValueError("текст вне DOCUMENT")
        body = raw[doc_start.end():doc_end.start()]
        text_tags = list(re.finditer(rb"<\s*/?\s*TEXT\b[^>]*>", body, re.I))
        if len(text_tags) != 2 or [tag.group() for tag in text_tags] != [b"<TEXT>", b"</TEXT>"]:
            raise ValueError("неполный или неоднозначный TEXT")
        text_open, text_close = text_tags
        if not body[text_open.end():text_close.start()].strip() or body[text_close.end():].strip():
            raise ValueError("пустой TEXT или текст после его закрытия")
        # До TEXT допускается лишь ограниченная грамматика служебных строк
        # Это исключает ложный TYPE внутри комментария или другого элемента
        before_text = [line.strip() for line in body[:text_open.start()].splitlines() if line.strip()]
        if not before_text:
            raise ValueError("тип DOCUMENT отсутствует")
        doc_type = re.fullmatch(rb"<TYPE>([A-Z0-9][A-Z0-9./-]{0,79})", before_text[0])
        if not doc_type:
            raise ValueError("тип DOCUMENT некорректен")
        header_names = []
        sequence = None
        for line in before_text[1:]:
            part = re.fullmatch(rb"<(SEQUENCE|FILENAME|DESCRIPTION|FEATURES)>([ -~]*)", line)
            if not part or b"<" in part.group(2) or b">" in part.group(2):
                raise ValueError("некорректная служебная строка DOCUMENT")
            if part.group(1) == b"SEQUENCE":
                if not re.fullmatch(rb"[1-9][0-9]{0,8}", part.group(2)):
                    raise ValueError("некорректный SEQUENCE")
                sequence = int(part.group(2))
            header_names.append(part.group(1))
        if len(set(header_names)) != len(header_names):
            raise ValueError("повтор служебной строки DOCUMENT")
        if sequence is None or sequence in sequences:
            raise ValueError("SEQUENCE отсутствует или повторен")
        sequences.append(sequence)
        types.append(doc_type.group(1))
        previous_end = doc_end.end()
        pos += 2
    if not types or types[0] != form.encode("ascii") or sequences[0] != 1:
        raise ValueError("первый DOCUMENT не соответствует форме и SEQUENCE 1")
    if any(doc_type.startswith((b"10-K", b"10-Q")) for doc_type in types[1:]):
        raise ValueError("повторный или неоднозначный основной DOCUMENT")
    if not re.fullmatch(rb"[ \t\r\n]*", raw[previous_end:tags[-1].start()]):
        raise ValueError("текст между последним DOCUMENT и SEC-DOCUMENT")
    return header, len(types)


def metadata(raw, cik, accession, form, filed_date):
    """Вернуть строку времени приема либо пустую строку, при ошибке - ValueError"""
    if not isinstance(raw, bytes):
        raise ValueError("вход должен быть bytes")
    if not isinstance(cik, str) or not re.fullmatch(r"[0-9]{1,10}", cik) or int(cik) == 0:
        raise ValueError("некорректный ожидаемый CIK")
    if not isinstance(filed_date, str) or not re.fullmatch(r"20(?:19|20|21)-[0-9]{2}-[0-9]{2}", filed_date):
        raise ValueError("дата вне периода")
    try:
        expected_date = date.fromisoformat(filed_date)
    except ValueError as exc:
        raise ValueError("несуществующая календарная дата") from exc
    if not isinstance(accession, str) or not re.fullmatch(r"[0-9]{10}-(?:19|20|21)-[0-9]{6}", accession):
        raise ValueError("accession вне периода или неверного формата")
    if accession[11:13] != filed_date[2:4] or not isinstance(form, str) or form not in {"10-K", "10-Q"}:
        raise ValueError("год accession или тип формы не совпадает")

    header, document_count = _envelope(raw, accession, filed_date, form)
    if len(header) > 1024 * 1024:
        raise ValueError("слишком большой заголовок")
    try:
        header.decode("ascii", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError("неоднозначные байты заголовка") from exc
    if any((byte < 32 and byte not in (9, 10, 13)) or byte == 127 for byte in header):
        raise ValueError("управляющие байты заголовка")

    acceptance_tags = list(re.finditer(rb"<\s*ACCEPTANCE-DATETIME\s*>", header, re.I))
    occurrences = list(re.finditer(rb"ACCEPTANCE-DATETIME", header, re.I))
    if len(acceptance_tags) > 1 or len(occurrences) != len(acceptance_tags):
        raise ValueError("время приема неоднозначно")
    without_acceptance = header
    accepted_at = ""
    if acceptance_tags:
        tag = acceptance_tags[0]
        if tag.group() != b"<ACCEPTANCE-DATETIME>":
            raise ValueError("неканонический маркер времени приема")
        line = re.search(rb"(?m)^<ACCEPTANCE-DATETIME>([0-9]{14})[ \t]*\r?$", header)
        if not line or line.start() != tag.start():
            raise ValueError("некорректное время приема")
        accepted_at = line.group(1).decode("ascii")
        try:
            accepted = datetime.strptime(accepted_at, "%Y%m%d%H%M%S")
        except ValueError as exc:
            raise ValueError("несуществующее время приема") from exc
        # Консервативное ограничение, не утверждение о правилах даты SEC
        if accepted.date() != expected_date:
            raise ValueError("дата приема отличается от даты подачи")
        without_acceptance = header[:tag.start()] + header[tag.end():]
    if b"<" in without_acceptance or b">" in without_acceptance:
        raise ValueError("разметка внутри заголовка не поддерживается")

    got_accession = _one_field(header, b"ACCESSION NUMBER", rb"[0-9]{10}-[0-9]{2}-[0-9]{6}")
    got_form = _one_field(header, b"CONFORMED SUBMISSION TYPE", rb"10-[KQ]")
    got_date = _one_field(header, b"FILED AS OF DATE", rb"[0-9]{8}")
    declared_count = _one_field(header, b"PUBLIC DOCUMENT COUNT", rb"[1-9][0-9]{0,8}")
    got_cik = _filer_cik(header)
    if (got_accession != accession or got_form != form
            or got_date != expected_date.strftime("%Y%m%d") or got_cik != str(int(cik))
            or int(declared_count) != document_count):
        raise ValueError("метаданные не совпадают")
    return accepted_at


def synthetic_test():
    raw = (
        b"<SEC-DOCUMENT>0000732712-21-000054.txt : 20211026\n"
        b"<SEC-HEADER>0000732712-21-000054.hdr.sgml : 20211026\n"
        b"<ACCEPTANCE-DATETIME>20211026163000\n"
        b"ACCESSION NUMBER: 0000732712-21-000054\n"
        b"CONFORMED SUBMISSION TYPE: 10-Q\n"
        b"FILED AS OF DATE: 20211026\n"
        b"PUBLIC DOCUMENT COUNT: 1\n"
        b"FILER:\n\tCOMPANY DATA:\n"
        b"\t\tCOMPANY CONFORMED NAME: SAMPLE COMPANY\n"
        b"\t\tCENTRAL INDEX KEY: 0000732712\n"
        b"\tFILING VALUES:\n\t\tFORM TYPE: 10-Q\n"
        b"REPORTING-OWNER:\n\tCOMPANY DATA:\n\t\tCENTRAL INDEX KEY: 0000000123\n"
        b"</SEC-HEADER>\n<DOCUMENT>\n<TYPE>10-Q\n<SEQUENCE>1\n<TEXT>\nsynthetic\n</TEXT>\n</DOCUMENT>\n</SEC-DOCUMENT>\n"
    )
    kwargs = dict(cik="732712", accession="0000732712-21-000054", form="10-Q", filed_date="2021-10-26")
    assert metadata(raw, **kwargs) == "20211026163000"
    no_acceptance = raw.replace(b"<ACCEPTANCE-DATETIME>20211026163000\n", b"")
    assert metadata(no_acceptance, **kwargs) == ""
    second_doc = raw.replace(b"PUBLIC DOCUMENT COUNT: 1\n", b"PUBLIC DOCUMENT COUNT: 2\n", 1).replace(b"</SEC-DOCUMENT>", b"<DOCUMENT>\n<TYPE>EX-99\n<SEQUENCE>2\n<TEXT>\nsynthetic exhibit\n</TEXT>\n</DOCUMENT>\n</SEC-DOCUMENT>")
    assert metadata(second_doc, **kwargs) == "20211026163000"
    without_name = raw.replace(b"\t\tCOMPANY CONFORMED NAME: SAMPLE COMPANY\n", b"")
    assert metadata(without_name, **kwargs) == "20211026163000"

    mutations = {
        "header_in_document": b"<DOCUMENT>\n" + raw,
        "header_in_comment": b"<!--\n" + raw + b"-->\n",
        "extra_header_in_document": raw + b"<!--<SEC-HEADER>x</SEC-HEADER>-->",
        "lowercase_second_header": raw + b"<sec-header>x</sec-header>",
        "gap_before_document": raw.replace(b"</SEC-HEADER>\n<DOCUMENT>", b"</SEC-HEADER>\n<!-- x -->\n<DOCUMENT>"),
        "html_comment_in_header": raw.replace(b"FILER:\n", b"<!-- x -->\nFILER:\n", 1),
        "duplicate_filer": raw.replace(b"FILER:\n", b"FILER:\n\tCOMPANY DATA:\n\t\tCENTRAL INDEX KEY: 0000000001\nFILER:\n", 1),
        "nested_filer": raw.replace(b"\tFILING VALUES:", b"\tFILER:\n\tFILING VALUES:", 1),
        "duplicate_same_accession": raw.replace(b"ACCESSION NUMBER: 0000732712-21-000054\n", b"ACCESSION NUMBER: 0000732712-21-000054\nACCESSION NUMBER: 0000732712-21-000054\n"),
        "duplicate_bad_accession": raw.replace(b"ACCESSION NUMBER: 0000732712-21-000054\n", b"ACCESSION NUMBER: invalid\nACCESSION NUMBER: 0000732712-21-000054\n"),
        "lowercase_duplicate_accession": raw.replace(b"ACCESSION NUMBER: 0000732712-21-000054\n", b"accession number: 0000732712-21-000054\nACCESSION NUMBER: 0000732712-21-000054\n"),
        "duplicate_form": raw.replace(b"CONFORMED SUBMISSION TYPE: 10-Q\n", b"CONFORMED SUBMISSION TYPE: 10-Q\nCONFORMED SUBMISSION TYPE: 10-Q\n"),
        "duplicate_date": raw.replace(b"FILED AS OF DATE: 20211026\n", b"FILED AS OF DATE: 20211026\nFILED AS OF DATE: 20211026\n"),
        "count_two_actual_one": raw.replace(b"PUBLIC DOCUMENT COUNT: 1", b"PUBLIC DOCUMENT COUNT: 2", 1),
        "count_one_actual_two": second_doc.replace(b"PUBLIC DOCUMENT COUNT: 2", b"PUBLIC DOCUMENT COUNT: 1", 1),
        "missing_count": raw.replace(b"PUBLIC DOCUMENT COUNT: 1\n", b"", 1),
        "duplicate_count_same": raw.replace(b"PUBLIC DOCUMENT COUNT: 1\n", b"PUBLIC DOCUMENT COUNT: 1\nPUBLIC DOCUMENT COUNT: 1\n", 1),
        "duplicate_count_conflict": raw.replace(b"PUBLIC DOCUMENT COUNT: 1\n", b"PUBLIC DOCUMENT COUNT: 1\nPUBLIC DOCUMENT COUNT: 2\n", 1),
        "zero_count": raw.replace(b"PUBLIC DOCUMENT COUNT: 1", b"PUBLIC DOCUMENT COUNT: 0", 1),
        "noncanonical_count": raw.replace(b"PUBLIC DOCUMENT COUNT: 1", b"PUBLIC DOCUMENT COUNT: 01", 1),
        "corrupt_byte": raw.replace(b"ACCESSION", b"ACCES\xffSION", 1),
        "control_byte": raw.replace(b"ACCESSION", b"ACCES\x00SION", 1),
        "wrong_cik_with_reporter_target": raw.replace(b"CENTRAL INDEX KEY: 0000732712", b"CENTRAL INDEX KEY: 0000000001", 1).replace(b"CENTRAL INDEX KEY: 0000000123", b"CENTRAL INDEX KEY: 0000732712", 1),
        "cik_only_in_reporter": raw.replace(b"\t\tCENTRAL INDEX KEY: 0000732712\n", b"", 1).replace(b"CENTRAL INDEX KEY: 0000000123", b"CENTRAL INDEX KEY: 0000732712", 1),
        "duplicate_same_cik": raw.replace(b"CENTRAL INDEX KEY: 0000732712\n", b"CENTRAL INDEX KEY: 0000732712\n\t\tCENTRAL INDEX KEY: 0000732712\n", 1),
        "cik_in_filing_values": raw.replace(b"\t\tCENTRAL INDEX KEY: 0000732712\n", b"", 1).replace(b"\t\tFORM TYPE: 10-Q", b"\t\tCENTRAL INDEX KEY: 0000732712\n\t\tFORM TYPE: 10-Q", 1),
        "cik_in_nested_reporter": raw.replace(b"\t\tCENTRAL INDEX KEY: 0000732712\n", b"\t\tREPORTING-OWNER:\n\t\t\tCENTRAL INDEX KEY: 0000732712\n", 1),
        "company_data_in_nested_reporter": raw.replace(b"FILER:\n\tCOMPANY DATA:\n\t\tCOMPANY CONFORMED NAME: SAMPLE COMPANY\n\t\tCENTRAL INDEX KEY: 0000732712\n", b"FILER:\n\tREPORTING-OWNER:\n\t\tCOMPANY DATA:\n\t\t\tCOMPANY CONFORMED NAME: SAMPLE COMPANY\n\t\t\tCENTRAL INDEX KEY: 0000732712\n", 1),
        "reviewer_nested_reporter": without_name.replace(b"\tCOMPANY DATA:\n\t\tCENTRAL", b"\tREPORTING-OWNER:\n\t\tCOMPANY DATA:\n\t\t\tCENTRAL", 1),
        "cik_one_level_deeper": raw.replace(b"\t\tCENTRAL INDEX KEY: 0000732712\n", b"\t\t\tCENTRAL INDEX KEY: 0000732712\n", 1),
        "bad_document_date": raw.replace(b".txt : 20211026", b".txt : 20211027", 1),
        "bad_header_date": raw.replace(b".hdr.sgml : 20211026", b".hdr.sgml : 20211027", 1),
        "both_outer_dates_after_window": raw.replace(b": 20211026\n", b": 20221026\n", 2),
        "bad_document_accession": raw.replace(b"<SEC-DOCUMENT>0000732712-21-000054", b"<SEC-DOCUMENT>0000732712-21-000055", 1),
        "bad_header_accession": raw.replace(b"<SEC-HEADER>0000732712-21-000054", b"<SEC-HEADER>0000732712-21-000055", 1),
        "truncated_at_document_open": raw.split(b"<DOCUMENT>", 1)[0] + b"<DOCUMENT>",
        "reviewer_truncated_body_without_acceptance": no_acceptance.split(b"synthetic", 1)[0] + b"synthetic",
        "missing_document_close": raw.replace(b"</DOCUMENT>", b"", 1),
        "missing_sec_document_close": raw.replace(b"</SEC-DOCUMENT>", b"", 1),
        "nested_document": raw.replace(b"<TEXT>\nsynthetic", b"<DOCUMENT><TEXT>\nsynthetic", 1),
        "text_outside_document": raw.replace(b"</SEC-DOCUMENT>", b"outside\n</SEC-DOCUMENT>", 1),
        "text_after_sec_document": raw + b"outside",
        "empty_text": raw.replace(b"<TEXT>\nsynthetic\n</TEXT>", b"<TEXT>\n</TEXT>", 1),
        "missing_text_close": raw.replace(b"</TEXT>", b"", 1),
        "duplicate_type": raw.replace(b"<TYPE>10-Q\n", b"<TYPE>10-Q\n<TYPE>10-Q\n", 1),
        "type_in_comment": raw.replace(b"<TYPE>10-Q\n", b"<!--\n<TYPE>10-Q\n-->\n", 1),
        "type_differs_from_form": raw.replace(b"<TYPE>10-Q\n", b"<TYPE>10-K\n", 1),
        "missing_sequence": raw.replace(b"<SEQUENCE>1\n", b"", 1),
        "duplicate_sequence_field": raw.replace(b"<SEQUENCE>1\n", b"<SEQUENCE>1\n<SEQUENCE>1\n", 1),
        "conflicting_sequence_field": raw.replace(b"<SEQUENCE>1\n", b"<SEQUENCE>1\n<SEQUENCE>2\n", 1),
        "main_sequence_not_one": raw.replace(b"<SEQUENCE>1\n", b"<SEQUENCE>2\n", 1),
        "zero_sequence": raw.replace(b"<SEQUENCE>1\n", b"<SEQUENCE>0\n", 1),
        "repeated_sequence": second_doc.replace(b"<SEQUENCE>2\n", b"<SEQUENCE>1\n", 1),
        "repeated_sequence_leading_zero": second_doc.replace(b"<SEQUENCE>2\n", b"<SEQUENCE>01\n", 1),
        "duplicate_primary_different_sequence": second_doc.replace(b"<TYPE>EX-99\n", b"<TYPE>10-Q\n", 1),
        "amended_primary_different_sequence": second_doc.replace(b"<TYPE>EX-99\n", b"<TYPE>10-Q/A\n", 1),
        "other_primary_form": second_doc.replace(b"<TYPE>EX-99\n", b"<TYPE>10-K\n", 1),
        "lowercase_primary_alias": second_doc.replace(b"<TYPE>EX-99\n", b"<TYPE>10-q\n", 1),
        "wrong_acceptance_year": raw.replace(b"20211026163000", b"20181026163000"),
        "wrong_acceptance_date": raw.replace(b"20211026163000", b"20211025163000"),
        "invalid_acceptance_date": raw.replace(b"20211026163000", b"20210230163000"),
        "duplicate_acceptance_same": raw.replace(b"<ACCEPTANCE-DATETIME>20211026163000\n", b"<ACCEPTANCE-DATETIME>20211026163000\n<ACCEPTANCE-DATETIME>20211026163000\n"),
        "duplicate_acceptance_conflict": raw.replace(b"<ACCEPTANCE-DATETIME>20211026163000\n", b"<ACCEPTANCE-DATETIME>20211026163000\n<ACCEPTANCE-DATETIME>20211026163001\n"),
        "invalid_acceptance_text": raw.replace(b"20211026163000", b"not-a-timestamp"),
    }
    for name, value in mutations.items():
        if value == raw:
            raise AssertionError("подмена не была применена: " + name)
        try:
            metadata(value, **kwargs)
        except ValueError:
            continue
        raise AssertionError("ошибочно принят случай: " + name)

    substitutions = [
        {"cik": "1"},
        {"cik": "0"},
        {"accession": "0000732712-22-000054"},
        {"accession": "0000732712-20-000054"},
        {"accession": "0000732712-21-000055"},
        {"form": "10-K"},
        {"filed_date": "2021-02-31"},
        {"filed_date": "2022-10-26"},
    ]
    for changes in substitutions:
        try:
            metadata(raw, **dict(kwargs, **changes))
        except ValueError:
            continue
        raise AssertionError("ошибочно принята подмена аргумента: " + repr(changes))
    print("PASS: 4 допустимых и {} отклоненных синтетических случаев".format(len(mutations) + len(substitutions)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selftest", action="store_true")
    if not parser.parse_args().selftest:
        parser.error("укажите --selftest")
    synthetic_test()


if __name__ == "__main__":
    main()
