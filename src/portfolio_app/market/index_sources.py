"""Currency-specific accumulating ETF listings for explicit index comparisons."""
from collections.abc import Callable
from typing import TypeVar

INDEX_NAMES = {'990100': 'MSCI World', '891800': 'MSCI Emerging Markets', '892400': 'MSCI ACWI'}
RETIRED_INDEX = 'Direct MSCI history has been retired. Choose an ETF or another market ticker.'

# Yahoo exchange symbols, not Reuters codes. All track net-return benchmarks.
_LISTINGS = {
    '990100': {'EUR': 'EUNL.DE', 'USD': 'IWDA.L', 'GBP': 'SWDA.L'},  # World
    '891800': {'EUR': 'EUNM.DE', 'USD': 'IEMA.L', 'GBP': 'SEMA.L'},  # EM, not EM IMI
    '892400': {'EUR': 'IUSQ.DE', 'USD': 'ISAC.L', 'GBP': 'SSAC.L'},  # ACWI
}
_ETFS = {f'MSCI:{code}:NETR:{currency}': ticker for code, listings in _LISTINGS.items()
         for currency, ticker in listings.items()}
ACWI_RISK_ETF = _ETFS['MSCI:892400:NETR:EUR']
T = TypeVar('T')


def index_etf(symbol: str) -> str | None:
    return _ETFS.get(symbol)


def select_history(mode: str, direct: Callable[[], T], proxy: Callable[[], T],
                   usable: Callable[[T], bool]) -> tuple[T, bool]:
    """Choose one complete history lazily. Each consumer defines its own coverage test."""
    if mode == 'etf':
        return proxy(), True
    if mode not in {'direct', 'auto'}:
        raise ValueError('Unsupported history source.')
    original = direct()
    if mode == 'direct' or usable(original):
        return original, False
    return proxy(), True
