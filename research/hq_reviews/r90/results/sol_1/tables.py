"""Контрактные таблицы, ранги пар и исключение одной бумаги"""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction

from attribution import BP, PAIRS, Comparison, Linear, Study, delete_issue, mean, sign
from inputs import ISSUES, KEY, MODELS, YEARS


DISPLAY = 1_000_000_000
COHORTS = (*YEARS, "ALL")
FORM_FIELDS = ("status", "reason", "lower", "lower_status", "upper", "upper_status", "unresolved")


def exact(value: Fraction | int | None) -> str:
    return "" if value is None else str(value)


def decimal(value: Fraction | int | None) -> str:
    if value is None:
        return ""
    ticks = round(Fraction(value) * DISPLAY)
    whole, rest = divmod(abs(ticks), DISPLAY)
    return f"{'-' if ticks < 0 else ''}{whole}.{rest:09d}"


def bp(value: Fraction | None) -> str:
    return decimal(BP * value if value is not None else None)


def form_fields(prefix: str) -> tuple[str, ...]:
    return tuple(f"{prefix}_{name}" for name in FORM_FIELDS)


def form_values(result: Linear):
    return ("OK" if result.value is not None else "UNKNOWN", result.reason,
            exact(result.low), "FINITE" if result.low is not None else "NEGATIVE_INFINITY" if result.domain else "UNKNOWN",
            exact(result.high), "FINITE" if result.high is not None else "POSITIVE_INFINITY" if result.domain else "UNKNOWN",
            "|".join(result.unresolved))


@dataclass(frozen=True)
class OrderCounts:
    pairs: int
    known: int
    strict: int
    correct: int
    wrong: int
    share_ties: int
    return_ties: int
    both_ties: int

    @property
    def share(self) -> Fraction | None:
        return Fraction(self.correct, self.strict) if self.strict else None

    @property
    def majority_sign(self) -> int | None:
        return sign(Fraction(self.correct - self.wrong)) if self.strict else None


def order_counts(comparison: Comparison) -> OrderCounts:
    counts = Counter(term.order_label for term in comparison.terms)
    total = len(comparison.terms)
    correct, wrong = counts["CORRECT"], counts["WRONG"]
    both = counts["BOTH_TIE"]
    return OrderCounts(total, total - counts["UNKNOWN"], correct + wrong, correct, wrong,
                       counts["SHARE_TIE"] + both, counts["RETURN_TIE"] + both, both)


def agreement_status(counts: OrderCounts, selection: Linear) -> str:
    order, observed = counts.majority_sign, selection.certain_sign
    if order is None or observed is None:
        return "UNKNOWN"
    if order > 0 and observed < 0:
        return "MAJORITY_RIGHT_NEGATIVE"
    if order < 0 and observed > 0:
        return "MAJORITY_WRONG_POSITIVE"
    if order == 0 or observed == 0:
        return "TIE"
    return "ALIGNED"


def weights(studies: list[Study]):
    for study in studies:
        for i, book in enumerate(study.books):
            for j, position in enumerate(study.period.positions):
                q = position.quantities[i]
                value = book.weights[j]
                u = book.normalized[j] if book.normalized is not None else None
                notional = value * book.account.nav_start if value is not None else None
                yield (*study.period.key, book.account.model, position.ordinal, position.security_id, q,
                       exact(position.entry_cents), exact(book.account.nav_start), exact(notional), exact(value),
                       decimal(value), exact(u), decimal(u), position.status, int(position.replaced),
                       "OK" if value is not None else "UNKNOWN", "" if value is not None else "ENTRY_PRICE_UNKNOWN")


def concentration(studies: list[Study]):
    for study in studies:
        for book in study.books:
            status = ("OK" if book.concentration is not None else "NO_STOCKS" if book.stock_share == 0 else "UNKNOWN")
            yield (*study.period.key, book.account.model, len(book.support), exact(book.stock_share), exact(book.concentration),
                   exact(book.effective), decimal(book.stock_share), decimal(book.concentration), decimal(book.effective),
                   status)


def composition(studies: list[Study]):
    for study in studies:
        for row in study.comparisons:
            a, b = row.first.support, row.second.support
            yield (*study.period.key, row.pair, len(a), len(b), len(a & b), len(a | b), int(a == b),
                   exact(row.support_jaccard), exact(row.allocation_tv), exact(row.share_gap),
                   decimal(row.support_jaccard), decimal(row.allocation_tv), decimal(row.share_gap),
                   "OK" if row.allocation_tv is not None else "UNKNOWN")


def orders(studies: list[Study]):
    for study in studies:
        for comp in study.comparisons:
            c, s = order_counts(comp), comp.selection
            yield (*study.period.key, comp.pair, c.pairs, c.known, c.strict, c.correct, exact(s.value), c.wrong,
                   c.share_ties, c.return_ties, c.both_ties, exact(c.share), decimal(c.share),
                   c.majority_sign, s.certain_sign, agreement_status(c, s), bp(s.value), *form_values(s),
                   exact(comp.exposure.value), *form_values(comp.exposure),
                   exact(comp.projection.value), *form_values(comp.projection),
                   exact(comp.share_gap), exact(comp.archive_gap), exact(comp.fee_gap), exact(comp.residual))


def term_rows(studies: list[Study]):
    for study in studies:
        positions = study.period.positions
        for comp in study.comparisons:
            by_gap = sorted((i for i, term in enumerate(comp.terms) if term.gap_d is not None),
                            key=lambda i: -abs(comp.terms[i].gap_d or 0))
            by_value = sorted((i for i, term in enumerate(comp.terms) if term.contribution is not None),
                              key=lambda i: -abs(comp.terms[i].contribution or 0))
            gap_rank = {idx: rank for rank, idx in enumerate(by_gap, 1)}
            term_rank = {idx: rank for rank, idx in enumerate(by_value, 1)}
            for k, term in enumerate(comp.terms):
                a, b = positions[term.first], positions[term.second]
                yield (*study.period.key, comp.pair, a.ordinal, b.ordinal, a.security_id, b.security_id,
                       exact(comp.difference[term.first]), exact(comp.difference[term.second]), exact(term.gap_d),
                       exact(a.outcome), exact(b.outcome), exact(term.gap_r), term.order_label, a.status, b.status,
                       exact(term.contribution), bp(term.contribution), gap_rank.get(k), term_rank.get(k),
                       "OK" if term.contribution is not None else "UNKNOWN")


def coefficient_rows(studies: list[Study]):
    for study in studies:
        for comp in study.comparisons:
            for i, position in enumerate(study.period.positions):
                c, r = comp.coefficients[i], position.outcome
                contribution = Fraction(0) if c == 0 or r == 0 else c * r if c is not None and r is not None else None
                yield (*study.period.key, comp.pair, position.ordinal, position.security_id,
                       exact(comp.difference[i]), exact(c), exact(r), position.status, position.first_problem,
                       exact(contribution), bp(contribution), "OK" if contribution is not None else "UNKNOWN")


@dataclass(frozen=True)
class Deletion:
    study: Study
    comparison: Comparison
    issue: int
    result: Linear
    sign_change: str


def deletions(studies: list[Study]) -> list[Deletion]:
    rows = []
    for study in studies:
        for comp in study.comparisons:
            old = comp.selection.value
            for i in range(len(study.period.positions)):
                new = delete_issue(comp, study.period.positions, i)
                after = new.value
                if old is None or after is None:
                    changed = "UNKNOWN"
                elif old * after < 0:
                    changed = "REVERSED"
                elif sign(old) == sign(after):
                    changed = "SAME"
                else:
                    changed = "ZERO_CHANGE"
                rows.append(Deletion(study, comp, i, new, changed))
    return rows


def deletion_rows(rows: list[Deletion]):
    for deletion in rows:
        position = deletion.study.period.positions[deletion.issue]
        before, after = deletion.comparison.selection, deletion.result
        yield (*deletion.study.period.key, deletion.comparison.pair, position.ordinal, position.security_id, ISSUES,
               exact(before.value), exact(after.value), bp(before.value), bp(after.value), deletion.sign_change,
               *form_values(after))


def aggregate(studies: list[Study], removed: list[Deletion]) -> tuple[list[dict], list[dict]]:
    account_rows, pair_rows = [], []
    for year in COHORTS:
        group = [study for study in studies if year == "ALL" or year == study.period.key[0]]
        dropped = [row for row in removed if year == "ALL" or year == row.study.period.key[0]]
        common = [study for study in group if all(comp.selection.value is not None for comp in study.comparisons)]
        common_books = [study for study in group if all(book.concentration is not None for book in study.books)]
        for i, model in enumerate(MODELS):
            books = [study.books[i] for study in group]
            rates = [book.stock_share for book in books if book.stock_share is not None]
            hhi = [book.concentration for book in books if book.concentration is not None]
            eff = [book.effective for book in books if book.effective is not None]
            account_rows.append(dict(year=year, model=model, periods=len(group), known_concentration=len(hhi),
                                     unknown_concentration=len(group) - len(hhi), common_concentration=len(common_books),
                                     known_stock_share=len(rates), unknown_stock_share=len(group) - len(rates),
                                     mean_stock_share=decimal(mean(rates)), mean_hhi=decimal(mean(hhi)),
                                     mean_effective=decimal(mean(eff)),
                                     mean_positions=decimal(mean([Fraction(len(book.support)) for book in books]))))
        for i, pair in enumerate(PAIRS):
            comparisons = [study.comparisons[i] for study in group]
            counted = [order_counts(row) for row in comparisons]
            selection = [row.selection.value for row in comparisons if row.selection.value is not None]
            common_s = [value for row in common if (value := row.comparisons[i].selection.value) is not None]
            distances = [row.allocation_tv for row in comparisons if row.allocation_tv is not None]
            overlaps = [row.support_jaccard for row in comparisons if row.support_jaccard is not None]
            correctness = [row.share for row in counted if row.share is not None]
            mismatches = Counter(agreement_status(c, row.selection) for c, row in zip(counted, comparisons, strict=True))
            deletions_pair = [row for row in dropped if row.comparison.pair == pair]
            reversals = [row for row in deletions_pair if row.sign_change == "REVERSED"]
            pair_rows.append(dict(year=year, pair=pair, periods=len(group), known_selection=len(selection),
                                  unknown_selection=len(group) - len(selection), common_selection=len(common),
                                  known_projection=sum(row.projection.value is not None for row in comparisons),
                                  unknown_sign_proved=sum(row.selection.value is None and row.selection.certain_sign is not None
                                                         for row in comparisons),
                                  known_strict_order=len(correctness), unknown_strict_order=len(group) - len(correctness),
                                  known_pairs=sum(row.known for row in counted), strict_pairs=sum(row.strict for row in counted),
                                  correct_pairs=sum(row.correct for row in counted), wrong_pairs=sum(row.wrong for row in counted),
                                  share_ties=sum(row.share_ties for row in counted), return_ties=sum(row.return_ties for row in counted),
                                  both_ties=sum(row.both_ties for row in counted),
                                  mean_correct_strict=decimal(mean(correctness)), known_composition=len(distances),
                                  unknown_composition=len(group) - len(distances),
                                  same_support=sum(row.first.support == row.second.support for row in comparisons),
                                  mean_jaccard=decimal(mean(overlaps)), mean_allocation_tv=decimal(mean(distances)),
                                  mean_selection_known_bp=bp(mean(selection)), mean_selection_common_bp=bp(mean(common_s)),
                                  majority_right_negative=mismatches["MAJORITY_RIGHT_NEGATIVE"],
                                  majority_wrong_positive=mismatches["MAJORITY_WRONG_POSITIVE"],
                                  deletion_known=sum(row.sign_change != "UNKNOWN" for row in deletions_pair),
                                  deletion_reversals=len(reversals),
                                  deletion_reversal_periods=len({row.study.period.key for row in reversals})))
    return account_rows, pair_rows


def all_tables(studies: list[Study], removed: list[Deletion], account_agg: list[dict], pair_agg: list[dict]):
    return (
        ("order", (*KEY, "pair", "pairs", "known_pairs", "strict_pairs", "correct_pairs", "selection_pairs",
                   "wrong_pairs", "share_ties", "return_ties", "both_ties", "strict_agreement_exact", "strict_agreement",
                   "majority_sign", "selection_sign", "order_and_selection", "selection_bp", *form_fields("selection"),
                   "exposure_exact", *form_fields("exposure"), "projection_gap_exact", *form_fields("projection"),
                   "stock_share_gap_exact", "archive_gap_exact", "exit_fee_gap_exact", "residual_exact"), orders(studies)),
        ("weights", (*KEY, "model", "ordinal", "security_id", "quantity", "entry_cents", "nav_start_usd",
                     "stock_usd_exact", "weight_exact", "weight", "normalized_weight_exact", "normalized_weight",
                     "outcome_status", "replaced", "weight_status", "reason"), weights(studies)),
        ("concentration", (*KEY, "model", "positions", "stock_share_exact", "hhi_exact", "effective_exact", "stock_share",
                           "hhi", "effective", "status"), concentration(studies)),
        ("composition", (*KEY, "pair", "first_positions", "second_positions", "intersection", "union", "same_support",
                         "jaccard_exact", "normalized_tv_exact", "stock_share_gap_exact", "jaccard", "normalized_tv",
                         "stock_share_gap", "status"), composition(studies)),
        ("pair_terms", (*KEY, "pair", "i", "j", "security_i", "security_j", "d_i_exact", "d_j_exact", "gap_d_exact",
                        "outcome_i_exact", "outcome_j_exact", "gap_r_exact", "direction", "outcome_status_i",
                        "outcome_status_j", "contribution_exact", "contribution_bp", "absolute_share_gap_rank",
                        "absolute_contribution_rank", "contribution_status"), term_rows(studies)),
        ("coefficients", (*KEY, "pair", "ordinal", "security_id", "d_exact", "grouped_coefficient_exact", "outcome_exact",
                          "outcome_status", "first_problem", "term_exact", "term_bp", "term_status"), coefficient_rows(studies)),
        ("delete_issue", (*KEY, "pair", "ordinal", "security_id", "fixed_divisor", "initial_selection_exact",
                          "selected_without_exact", "initial_selection_bp", "selected_without_bp", "sign_change",
                          *form_fields("selected_without")), deletion_rows(removed)),
        ("account_summary", tuple(account_agg[0]), (tuple(row.values()) for row in account_agg)),
        ("pair_summary", tuple(pair_agg[0]), (tuple(row.values()) for row in pair_agg)),
    )
