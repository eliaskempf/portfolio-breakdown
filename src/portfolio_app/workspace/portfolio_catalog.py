"""Plan catalog edits using stable identities, never user-supplied folder names."""
from dataclasses import replace
from uuid import uuid4

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.workspace_selection import Portfolio, Selection, name_key


def available_name(entries, name, *, exclude=None):
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80 or not name.strip().isprintable():
        raise DataError('Enter a portfolio name of 1 to 80 characters.')
    reserved = {'Demo portfolio', 'Beispielportfolio', 'New portfolio…', 'Neues Portfolio…',
                'Manage portfolios…', 'Portfolios verwalten…'}
    for item in entries:
        if item.key != exclude:
            reserved.update([item.name] if item.name else ['My portfolio', 'Mein Portfolio'])
    if name_key(name) in {name_key(value) for value in reserved}:
        raise DataError('Choose a different portfolio name.')
    return name.strip()


def check_location(entries, directory):
    if any(directory.is_relative_to(p.directory) or p.directory.is_relative_to(directory) for p in entries):
        raise DataError('Choose a folder outside all existing portfolios.')


def plan(launch, current, action, *, key=None, name=None, restored=None):
    entries = list(current.entries)
    active = current.active
    item = next((p for p in entries if p.key == key), None)
    if action not in {'create', 'restore'} and not item:
        raise DataError('Portfolio unavailable. Reopen the selector.')
    if action in {'create', 'duplicate', 'restore'}:
        identity = uuid4().hex
        if restored is not None:
            from portfolio_app.localization import load_presentation
            prefix = 'Wiederhergestellt' if load_presentation().language == 'de' else 'Restored'
            used = {name_key(p.name) for p in entries}
            index = 1
            while name_key(f'{prefix} {index}') in used:
                index += 1
            name = f'{prefix} {index}'
        directory = restored or launch.parent / ('portfolio-' + identity)
        check_location(entries, directory)
        active = Portfolio(identity, directory, available_name(entries, name))
        entries.append(active)
    elif action == 'switch' and not item.archived:
        active = item
    elif action == 'rename':
        renamed = replace(item, name=available_name(entries, name, exclude=key))
        entries[entries.index(item)] = renamed
    elif action == 'unarchive' and item.archived:
        restored_item = replace(item, archived=False)
        entries[entries.index(item)] = restored_item
        active = active or restored_item
    elif action in {'delete', 'forget'} or (action == 'archive' and not item.archived):
        if action in {'delete', 'forget'}:
            if name != item.name:
                raise DataError('Confirm the selected portfolio before deleting it.')
            entries.remove(item)
        else:
            entries[entries.index(item)] = replace(item, archived=True)
        if active == item:
            active = next((p for p in entries if not p.archived), None)
    else:
        raise DataError('Portfolio unavailable. Reopen the selector.')
    return Selection(active.directory if active else launch, current.generation + 1, tuple(entries)), item
