"""Отдать вызывающему коду только разрешенные пары даты и выпуска."""

import pyarrow.compute as pc
import pyarrow.dataset as ds
import pyarrow.parquet as pq


def project(source, keys, column):
    expected = set(keys)
    if not expected:
        return {}
    if len(expected) != len(keys):
        raise ValueError("STOP repeated request")
    names = ["signal_date", "security_id", column]
    selector = pc.binary_join_element_wise(
        pc.strftime(ds.field("signal_date"), format="%Y-%m-%d"),
        ds.field("security_id"),
        "|",
    )
    allowed = sorted(day + "|" + sid for day, sid in expected)
    # Условие применяется при сканировании, в таблице результата нет остальных строк
    view = pq.read_table(source, columns=names, filters=selector.isin(allowed))
    if view.num_rows != len(expected):
        raise ValueError("STOP row count")
    result = {}
    for row in view.to_pylist():
        key = (row["signal_date"].date().isoformat(), row["security_id"])
        if key not in expected or key in result:
            raise ValueError("STOP unrequested or repeated label")
        result[key] = row[column]
    return result
