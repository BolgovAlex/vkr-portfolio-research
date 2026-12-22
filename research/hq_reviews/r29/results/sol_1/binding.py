"""Принять одну опись учета в режиме REPLAY или OWN"""

import csv
from dataclasses import replace
import json

from .sources import BOOK, Refusal, Sources, digest, require, verify


def bind_decision(root, decision, inventory, inventory_sha256, *, mode):
    """Вернуть PinnedPacket R27 с проверенными файлами и матрицами"""
    key = ()
    try:
        key = tuple(decision.state.get(field) for field in BOOK)
        require(mode in ("REPLAY", "OWN"), key, "укажи режим REPLAY или OWN")
        verify(inventory, inventory_sha256, key, "опись учета")
        sources = Sources(root)
        prior, inherited = sources.prior()
        require(key[0] in prior.MODELS, key, "неизвестная книга")
        if mode == "REPLAY":
            require(key[1] in prior.SHORT, key, "для сигнала нет архивной описи", "UNKNOWN")
            return prior.bind_decision(sources.root, decision, inventory, inventory_sha256)

        declaration = json.loads(inventory)
        require(type(declaration) is dict and set(declaration) == {"model", "signal", "complete", "hashes"},
                key, "неверная схема описи учета")
        require(tuple(declaration[field] for field in BOOK) == key,
                key, "опись другой книги или даты")
        require(declaration["complete"] is True, key, "полнота описи не подтверждена", "UNKNOWN")
        source_hashes = declaration["hashes"]
        require(type(source_hashes) is dict, key, "хеши файлов не подтверждены", "UNKNOWN")
        require(source_hashes.keys() == {"state.csv", "holdings.csv", "marks.csv", "forecast.json"},
                key, "неполный или лишний набор файлов описи")

        intake, catalog = inherited.catalog()
        require(inventory == intake.encode(declaration), key, "опись учета вне канонического формата")
        require(key[1] in catalog.calendar, key, "дата вне подготовленных окон")
        forecast = catalog.forecast(*key)
        lock = json.loads(forecast.lock)
        forecast_hash = digest(forecast.files["forecast.json"])
        schedule = [row for row in sources.slots() if tuple(row[field] for field in BOOK) == key]
        require(len(schedule) == 2 and {row["path"] for row in schedule} == {"nominal", "zero"}
                and all((row["forecast_sha256"], row["execution"]) == (forecast_hash, lock["execution"])
                        for row in schedule), key, "прогноз не совпадает с закрепленным расписанием")
        require(source_hashes["forecast.json"] == forecast_hash, key, "опись другого прогноза")

        module = inherited.module(prior.DECISION)
        expected = module.prepare(
            decision.state, decision.holdings, inventory_complete=True,
            inventory_as_of_utc=key[1]+"T23:00:00+00:00", **prior.window_inputs(catalog, key[1]),
        )
        require(decision.state.keys() == expected.state.keys(), key, "неполные или лишние поля счета")
        prior.compare(decision.holdings, expected.holdings, prior.POSITION_KEY, ordered=True, missing="UNKNOWN")
        prior.compare(decision.marks, expected.marks, prior.MARK_KEY, ordered=True, missing="UNKNOWN")
        files = {**forecast.files, **prior.serialize(intake, decision)}
        require(source_hashes == {name: digest(raw) for name, raw in files.items()},
                key, "файлы отличаются от описи учета")
        lock["hashes"] = source_hashes
        bound = replace(forecast, files=files, lock=intake.encode(lock))
        return inherited.adapter().PinnedPacket(bound, inventory, inventory_sha256)
    except Refusal:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, csv.Error, StopIteration) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        raise Refusal(status, getattr(error, "key", key), getattr(error, "strerror", str(error))) from None
