"""Измерение двух ошибок соединения на тех же искусственных сообщениях."""

from collections import Counter, defaultdict


PARTS = (("left", "Q", -1), ("right", "Q", 0), ("event", "E", 0))


def publication_cuts(rows, last):
    counts = defaultdict(Counter)
    for row in rows:
        day = counts[row["published"]]
        day["published"] += 1
        day["quotes" if row["kind"] == "Q" else "events"] += 1
        day["revisions"] += int(row["rev"] > 1)
    result = []
    total = Counter()
    for asof in range(last + 1):
        total.update(counts[asof])
        result.append(dict(asof=asof, published=total["published"], quotes=total["quotes"],
                           events=total["events"], revisions=total["revisions"]))
    return result


def _check_grid(references, versions):
    expected = {(key, end, asof) for key in versions.KEYS for end in range(1, versions.LAST + 1)
                for asof in range(end, min(end + 2, versions.LAST) + 1)}
    by_query = {}
    for row in references:
        query = row["key"], row["end"], row["asof"]
        if (not isinstance(query[0], str) or type(query[1]) is not int or type(query[2]) is not int
                or query not in expected or query in by_query):
            raise ValueError(f"STOP reference/{query}")
        if any(value is not None and (type(value) is not int or value < 1)
               for value in (row["left"], row["right"], row["event"])):
            raise ValueError(f"STOP reference/{query}/rev")
        by_query[query] = row
    if by_query.keys() != expected:
        raise ValueError("UNKNOWN reference/grid")
    return by_query


def _revision(record):
    return record["rev"] if record is not None else None


def _undated(book, kind, key, month):
    group = book.get((kind, key, month))
    return group[1][-1] if group is not None else None


def compare(book, reversed_book, references, versions):
    """Сверить троекратный выбор и измерить подстановку последней редакции."""
    by_query = _check_grid(references, versions)
    orders = sorted(by_query, key=lambda query: (query[2], query[1], query[0]))
    totals = defaultdict(Counter)
    triple_totals = defaultdict(Counter)
    first, first_by_group = None, {}
    prices = defaultdict(dict)
    for key, end, asof in orders:
        expected = tuple(by_query[key, end, asof][field] for field, _, _ in PARTS)
        actual = versions.pair(book, key, end, asof)
        backward = versions.pair(reversed_book, key, end, asof)
        if tuple(map(_revision, actual)) != expected or actual != backward:
            raise ValueError(f"STOP reference/{key}/{end}/{asof}/mismatch")
        prices[end, asof][key] = actual[:2]
        lag = asof - end
        changed = False
        for (field, kind, shift), correct in zip(PARTS, actual):
            count = totals[lag, field]
            count["checked"] += 1
            naive = _undated(book, kind, key, end + shift)
            if naive == correct:
                continue
            if naive is None or naive["published"] <= asof:
                raise ValueError(f"STOP undated/{key}/{end}/{asof}/{field}")
            changed = True
            count["different"] += 1
            reason = "PREMATURE_RECORD" if correct is None else "PREMATURE_REVISION"
            count[reason] += 1
            witness = dict(key=key, end=end, asof=asof, part=field, kind=kind, month=end + shift, reason=reason,
                           selected=correct, undated=naive)
            if first is None:
                first = witness
            first_by_group.setdefault((lag, field), witness)
        triple = triple_totals[lag]
        triple["checked"] += 1
        triple["different"] += int(changed)
    groups = []
    for (lag, field), count in totals.items():
        witness = first_by_group.get((lag, field))
        groups.append(dict(lag=lag, part=field, checked=count["checked"], different=count["different"],
                           premature_record=count["PREMATURE_RECORD"], premature_revision=count["PREMATURE_REVISION"],
                           first_asof=witness["asof"] if witness else None, first_end=witness["end"] if witness else None,
                           first_key=witness["key"] if witness else None))
    groups.sort(key=lambda row: (row["lag"], [field for field, _, _ in PARTS].index(row["part"])))
    triples = [dict(lag=lag, checked=triple_totals[lag]["checked"], different=triple_totals[lag]["different"])
               for lag in sorted(triple_totals)]
    return groups, triples, first, prices


def ticker_joins(prices):
    """Измерить потерю связи и ложные пары при равенстве обозначений."""
    summaries = defaultdict(Counter)
    witnesses = {}
    for (end, asof), pairs in prices.items():
        counts = summaries[asof - end]
        left_names, right_names = defaultdict(list), defaultdict(list)
        counts["windows"] += 1
        for key, (left, right) in pairs.items():
            if left is not None and left["ticker"] is not None:
                left_names[left["ticker"]].append(left)
            if right is not None and right["ticker"] is not None:
                right_names[right["ticker"]].append(right)
            if left is None or right is None:
                continue
            counts["stable_pairs"] += 1
            if left["ticker"] is None or right["ticker"] is None:
                counts["lost_missing_ticker"] += 1
            elif left["ticker"] != right["ticker"]:
                counts["lost_rename"] += 1
                witnesses.setdefault("rename", dict(end=end, asof=asof, left=left, right=right))
        for name, left_group in left_names.items():
            for left in left_group:
                for right in right_names.get(name, ()):
                    if left["key"] == right["key"]:
                        counts["correct_ticker_pairs"] += 1
                    else:
                        counts["false_ticker_pairs"] += 1
                        witnesses.setdefault("false", dict(end=end, asof=asof, left=left, right=right))
    fields = ("windows", "stable_pairs", "lost_rename", "lost_missing_ticker", "correct_ticker_pairs", "false_ticker_pairs")
    result = []
    for lag, count in sorted(summaries.items()):
        if count["stable_pairs"] != count["correct_ticker_pairs"] + count["lost_rename"] + count["lost_missing_ticker"]:
            raise ValueError(f"STOP ticker/{lag}/identity")
        result.append(dict(lag=lag, **{field: count[field] for field in fields}))
    return result, witnesses


def ticker_collisions(book, versions):
    """Риск потери строки при хранении одной котировки на обозначение."""
    signals = 0
    groups = 0
    lost = 0
    first = None
    for step in range(versions.LAST + 1):
        by_ticker = defaultdict(list)
        for key in versions.KEYS:
            quote = versions.pick(book, "Q", key, step, step)
            if quote is not None and quote["ticker"] is not None:
                by_ticker[quote["ticker"]].append(quote)
        collisions = [rows for rows in by_ticker.values() if len(rows) > 1]
        if collisions:
            signals += 1
            groups += len(collisions)
            lost += sum(len(rows) - 1 for rows in collisions)
            if first is None:
                first = dict(asof=step, quotes=collisions[0])
    return dict(signals=signals, groups=groups, lost_quotes=lost, first=first)


def ticker_history(book, versions):
    """Ошибки при склейке всех наблюдений по одному обозначению к концу ленты."""
    by_name, by_key = defaultdict(list), defaultdict(list)
    for kind, key, month in book:
        if kind != "Q":
            continue
        row = versions.pick(book, "Q", key, month, versions.LAST)
        if row is not None and row["ticker"] is not None:
            by_name[row["ticker"]].append(row)
            by_key[key].append(row)
    reuse = []
    reused_names = 0
    for name, named in sorted(by_name.items()):
        keys = sorted({row["key"] for row in named})
        if len(keys) < 2:
            continue
        reused_names += 1
        ordered = sorted(named, key=lambda row: (row["month"], row["key"]))
        for left, right in zip(ordered, ordered[1:]):
            if left["key"] != right["key"]:
                reuse.append(dict(ticker=name, left_key=left["key"], right_key=right["key"], left_month=left["month"],
                                  right_month=right["month"], gap=right["month"] - left["month"],
                                  left_publication=left["published"], right_publication=right["published"]))
    renames = []
    for key, quotes in sorted(by_key.items()):
        ordered = sorted(quotes, key=lambda row: row["month"])
        original = ordered[0]["ticker"]
        filtered = [row for row in ordered if row["ticker"] != original]
        if filtered:
            first = filtered[0]
            renames.append(dict(key=key, original_ticker=original, new_ticker=first["ticker"],
                                first_changed_month=first["month"], first_changed_published=first["published"],
                                all_quotes=len(quotes), expected_original_only=len(quotes) - len(filtered),
                                lost_if_original_only=len(filtered)))
    return dict(observed_keys=len(by_key), observed_tickers=len(by_name), reused_tickers=reused_names,
                false_continuations=reuse, original_ticker_filter=renames)
