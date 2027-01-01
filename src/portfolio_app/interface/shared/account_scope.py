"""Keep account filters attached to the same owners across label changes."""
import pandas as pd

from portfolio_app.interface.shared.language import control_labels, tr
from portfolio_app.interface.shared.visible_choices import distinct_labels


FUTURE_OVERLAY = ('overlay', 'future')


def risk_accounts(valued, journal):
    """Use only journal links, active security books and projected journal rows."""
    if journal is None:
        return valued.account
    owners = {link.position_id: ('account', link.account_id) for link in journal.holding_links}
    for book in journal.securities:
        if (scope := book.account_scope) and book.active:
            owners[book.position_id] = scope
    if not owners and 'journal_managed' not in valued:
        return valued.account
    keys = [owners.get(position, label) for position, label in zip(valued.position_id, valued.account)]
    # Only the managed flag is reserved in CSVs. A custom column named
    # account_id by itself says nothing about the identity of the owner.
    # Projected cash backing a grouped investment also carries that flag.
    if 'journal_managed' in valued and 'account_id' in valued:
        accounts = {a.id for a in journal.accounts}
        for i in valued.journal_managed.eq(True).fillna(False).to_numpy().nonzero()[0]:
            identity = valued.account_id.iat[i]
            if identity in accounts:
                keys[i] = ('account', identity)
    return pd.Series(keys, index=valued.index, dtype=object)


def account_labels(pairs, *, overlay=False):
    """Make namesakes distinct before filtering and reserve literal control names."""
    names = {}
    for key, name in pairs:
        if not names.get(key):
            names[key] = name if key else ''
    ordered = sorted(names, key=lambda key: (names[key], repr(key)))
    implicit = {'': tr('Unassigned account')} if '' in names else {}
    if overlay:
        ordered.append(FUTURE_OVERLAY)
        implicit[FUTURE_OVERLAY] = tr('Futures position · no account assigned')
    users = distinct_labels({key: names[key] or tr('Unassigned account') for key in ordered if key not in implicit})
    labels = control_labels(implicit, users)
    return {key: labels[key] for key in ordered}
