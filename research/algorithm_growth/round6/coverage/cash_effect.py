"""Compare historical coverage after dated nominal cash terms are supplied."""

RIGHTS = ('new_roster_unresolved_daily_right', 'possible_hold_unresolved_right',
          'possible_off_roster_unresolved_right')
LAYER = 'continuity_and_cash'


def compare(before, after, added_sources, expected_restorations):
    assert set(added_sources) <= after['source_sha256'].keys()
    assert {k: v for k, v in after['source_sha256'].items() if k not in added_sources} == before['source_sha256']
    cash_before, cash_after = before['cash_counts_full_release'], after['cash_counts_full_release']
    assert cash_after == {**cash_before, 'cash_terms_applied': cash_before['cash_terms_applied'] + expected_restorations}

    affected = []
    for old, new in zip(before['windows'], after['windows'], strict=True):
        assert (old['origin'], old['terminal']) == (new['origin'], new['terminal'])
        assert old['layers']['s04'] == new['layers']['s04']
        old_counts, new_counts = old['layers'][LAYER]['counts'], new['layers'][LAYER]['counts']
        assert all(new_counts[k] == value for k, value in old_counts.items() if k not in RIGHTS)
        diffs = {k: old_counts[k] - new_counts[k] for k in RIGHTS if old_counts[k] != new_counts[k]}
        if diffs:
            assert min(diffs.values()) > 0
            affected.append({'origin': old['origin'], 'remaining_rights_reduced': diffs})

    prior, current = (data['counts_by_layers'][LAYER] for data in (before, after))
    before_missing, after_missing = (data['unique_missing_keys'] for data in (prior, current))
    assert all(after_missing[k] == value for k, value in before_missing.items() if k not in RIGHTS)
    gates = ('entry_support_complete', 'optimistic_own_roster_support_complete',
             'conservative_inventory_support_complete')
    return {
        'scheduled_payments_restored': expected_restorations,
        'windows': len(after['windows']),
        'affected_origins': affected,
        'unique_unresolved_rights': {k: {'before': before_missing.get(k, 0), 'after': after_missing.get(k, 0)}
                                     for k in RIGHTS},
        'window_gates': {k: {'before': prior[k], 'after': current[k]} for k in gates},
    }
