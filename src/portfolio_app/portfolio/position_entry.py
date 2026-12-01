"""Decimal inputs and linked cost calculations, independent of the UI."""
from decimal import Decimal, localcontext
import re

from portfolio_app.portfolio.holdings import DataError


def decimal_input(value: object, label: str, *, optional: bool = False, positive: bool = False) -> Decimal | None:
    text = str(value if value is not None else '').strip().replace(',', '.')
    if not text:
        if optional:
            return None
        if positive:
            raise DataError(f'{label}: enter a value greater than zero.')
        raise DataError(f'{label}: enter a value (zero is allowed).')
    if len(text) > 80 or not re.fullmatch(r'(?:\d+(?:\.\d*)?|\.\d+)', text):
        constraint = 'positive' if positive else 'nonnegative'
        raise DataError(f'{label}: use a {constraint} decimal without thousands separators.')
    number = Decimal(text)
    if positive and number == 0:
        raise DataError(f'{label}: enter a value greater than zero.')
    if number > Decimal('1e18'):
        raise DataError(f'{label}: number is too large.')
    return number


def compact_decimal(value: object) -> str:
    if value is None or str(value).lower() in {'', 'nan'}:
        return ''
    number = Decimal(str(value))
    if number.is_zero():
        return '0'
    if number.adjusted() < -78 or number.adjusted() >= 80:
        return str(number)
    text = format(number, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def linked_costs(quantity: Decimal | None, amount: Decimal | None, source: str) -> tuple[Decimal | None, Decimal | None]:
    """Return average and total, retaining the explicitly entered cost."""
    if amount is None:
        return None, None
    with localcontext() as context:
        context.prec = 50
        if source == 'average':
            return amount, None if quantity is None else amount * quantity
        if source != 'total':
            raise ValueError('Unknown cost source')
        if quantity is None:
            return None, amount
        if quantity == 0:
            if amount:
                raise DataError('Enter a quantity greater than zero for a positive total buy-in.')
            return Decimal(0), amount
        return amount / quantity, amount
