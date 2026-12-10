"""Read-only monetary display with an explicit currency and regional format."""
import math


def currency_symbol(currency):
    return {'EUR': '€', 'USD': '$', 'GBP': '£'}.get(currency, currency + ' ')


def format_money(value, currency, *, signed=False, missing='—'):
    from portfolio_app.interface.shared.language import preferences
    return display_money(value, currency, signed=signed, missing=missing, region=preferences().region)


def display_money(value, currency, *, signed=False, missing='—', region='current'):
    """Missing amounts stay missing; signed performance text puts its sign first."""
    if value is None or not math.isfinite(value):
        return missing
    if region == 'de-DE':
        from babel.numbers import format_currency
        sign = '+' if signed and value >= 0 else ''
        from decimal import Decimal
        rounded = Decimal(f'{value:.2f}')
        return sign + format_currency(rounded, currency, locale='de_DE', currency_digits=False)
    symbol = currency_symbol(currency)
    if signed:
        return f'{"-" if value < 0 else "+"}{symbol}{abs(value):,.2f}'
    return f'{symbol}{value:,.2f}'


def euros(value):
    """Fixed-EUR futures/leverage amounts, independent of reporting currency."""
    return format_money(value, 'EUR')
