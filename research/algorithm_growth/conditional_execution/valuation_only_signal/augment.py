"""Расширение контекста сигнала для оценки удерживаемой NVDA."""

from hashlib import sha256

import numpy as np

from tools import s06_paths, s06_scenarios
from tools.s09.wide_2020_first_trade import ledger_hash


SECURITY_ID = "CUSIP.67066G104"


def _float64_digest(array):
    digest = sha256()
    for offset in range(0, len(array), 16):
        digest.update(np.ascontiguousarray(array[offset:offset + 16], dtype="<f8"))
    return digest.hexdigest()


def _receipt(original, retained, added):
    before = _float64_digest(original)
    after = _float64_digest(retained)
    if original.shape != retained.shape or original.dtype != retained.dtype or before != after:
        raise ValueError("Исходная часть контекста изменилась")
    return {
        "original_sha256": before,
        "retained_sha256": after,
        "added_sha256": _float64_digest(added),
    }


def augment(context, adjusted_closes, config, rule, selection_seed):
    """Вернуть расширенный контекст и квитанцию его побайтной сверки.

    adjusted_closes уже переведены на сценарный масштаб SPY и выровнены
    по датам исходной истории. Вызов не оценивает заявки.
    """
    names, history, law, covariance, targets, design, digest = context
    closes = np.asarray(adjusted_closes, dtype=np.float64)
    count = len(names)
    size = rule["historical_sessions"]
    block, days = config["block_sessions"], config["sessions_per_year"]
    if SECURITY_ID in names or count == 0:
        raise ValueError("Контекст должен содержать исходный набор без NVDA")
    if block != rule["horizon_sessions"] or days % block:
        raise ValueError("Размер блоков истории и горизонта не согласован")
    if (
        closes.shape != (size,)
        or not np.isfinite(closes).all()
        or not (closes > 0).all()
        or history.shape != (size, count)
        or law.shape != (size - block, count)
        or covariance.shape != (count, count)
        or design.shape != (config["selection_paths"], days, count)
        or any(weights.shape != (count,) for weights in targets.values())
    ):
        raise ValueError("История, блоки, пути или целевые веса не выровнены")

    uniform = np.full(len(law), 1 / len(law))
    old_raw_blocks = history[block:] / history[:-block] - 1
    frozen_common_mean = float((uniform @ old_raw_blocks).mean())
    new_raw_blocks = closes[block:] / closes[:-block] - 1
    shrinkage = rule["common_mean_shrinkage"]
    target_mean = (1 - shrinkage) * (uniform @ new_raw_blocks) + shrinkage * frozen_common_mean
    new_law = s06_scenarios.recenter_returns(
        new_raw_blocks[:, None], uniform, np.array([target_mean])
    )

    new_path, starts = s06_paths.path_factors(
        closes[:, None], new_law, block, days // block, config["selection_paths"], selection_seed
    )
    extended_digest = ledger_hash(starts.tolist())
    if digest != extended_digest:
        raise ValueError("Старты блоков расширенного дизайна не совпали с исходными")
    new_path -= 1

    centered_new = new_law[:, 0] - new_law[:, 0].mean()
    centered_old = law - law.mean(axis=0)
    scale = (days / block) / len(law)
    cross_covariance = (centered_old.T @ centered_new) * scale
    variance = (centered_new @ centered_new) * scale
    extended_covariance = np.empty((count + 1, count + 1), dtype=covariance.dtype)
    extended_covariance[:-1, :-1] = covariance
    extended_covariance[:-1, -1] = cross_covariance
    extended_covariance[-1, :-1] = cross_covariance
    extended_covariance[-1, -1] = variance

    extended_names = (*names, SECURITY_ID)
    extended_history = np.column_stack((history, closes))
    extended_law = np.column_stack((law, new_law))
    extended_targets = {
        method: np.concatenate((weights, np.zeros(1, dtype=weights.dtype)))
        for method, weights in targets.items()
    }
    extended_design = np.concatenate((design, new_path), axis=-1)
    receipt = {
        "security_id": SECURITY_ID,
        "original_count": count,
        "block_count": len(law),
        "frozen_common_mean": frozen_common_mean,
        "new_target_mean": float(target_mean),
        "new_covariance_variance": float(variance),
        "original_selection_starts_sha256": digest,
        "extended_selection_starts_sha256": extended_digest,
        "hash_format": "SHA-256 of C-order little-endian float64",
        "parts": {
            "history": _receipt(history, extended_history[:, :-1], extended_history[:, -1]),
            "law": _receipt(law, extended_law[:, :-1], extended_law[:, -1]),
            "covariance": _receipt(covariance, extended_covariance[:-1, :-1], extended_covariance[-1]),
            "design": _receipt(design, extended_design[..., :-1], extended_design[..., -1]),
            "targets": {
                method: _receipt(weights, extended_targets[method][:-1], extended_targets[method][-1:])
                for method, weights in targets.items()
            },
        },
    }
    return (
        extended_names, extended_history, extended_law, extended_covariance,
        extended_targets, extended_design, extended_digest,
    ), receipt
