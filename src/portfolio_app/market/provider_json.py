"""Decode provider JSON before validating the identity and units of observations."""

import json


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('Duplicate provider response field.')
    return fields


def _invalid_constant(_):
    raise ValueError('Invalid JSON number.')


def decode_json(payload: bytes | str, *, parse_float=float):
    """Reject ambiguous objects at every depth, including escaped duplicate keys."""
    try:
        return json.loads(payload, object_pairs_hook=_unique_fields,
                          parse_constant=_invalid_constant, parse_float=parse_float)
    except (json.JSONDecodeError, UnicodeError, ArithmeticError, RecursionError):
        raise ValueError('Unreadable provider JSON.') from None
