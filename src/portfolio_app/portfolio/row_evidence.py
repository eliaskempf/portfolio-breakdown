"""Immutable per-position evidence shared by pandas copies without leaking it to metadata."""
from types import MappingProxyType


class RowEvidence(str):
    """An in-memory handle. JSON/Arrow exports see only the generic marker string."""
    _marker = 'row evidence'

    def __new__(cls, rows):
        obj = super().__new__(cls, cls._marker)
        object.__setattr__(obj, '_rows', MappingProxyType(dict(rows)))
        return obj

    def __setattr__(self, key, value):
        raise AttributeError('Row evidence is immutable')

    def get(self, position_id):
        return self._rows.get(position_id)

    def without(self, positions):
        return type(self)((key, source) for key, source in self._rows.items() if key not in positions)

    def updated(self, replacements):
        """An adopted position must lose all evidence of the row it replaced."""
        return type(self)(self._rows | replacements)

    def __eq__(self, other):
        return self is other or type(other) is type(self) and self._rows == other._rows

    def __ne__(self, other):
        return not self == other

    def __deepcopy__(self, memo):
        return self

    def __reduce__(self):
        return type(self), (dict(self._rows),)
