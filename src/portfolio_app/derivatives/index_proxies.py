"""Composition references for listed index futures, independent of price feeds."""
from portfolio_app.funds.etf import matching_fund
from portfolio_app.portfolio.holdings import DataError


# Exact index matches only. Related sector, style and ESG indices need their own weights.
DEFAULT_PROXIES = {
    **dict.fromkeys(('FMWN', 'FMWO', 'FMWB'), 'IE00BJ0KDQ92'),
    'FMEU': 'IE00B4K48X80',
    'FXXP': 'DE0002635307',
    **dict.fromkeys(('FESX', 'FSXE'), 'IE0008471009'),
    **dict.fromkeys(('FDAX', 'FDXM', 'FDXS'), 'DE0005933931'),
    'FTUK': 'IE0005042456',
}


def listed_product(contract):
    from portfolio_app.derivatives.derivative_market import _known_product
    try:
        product = _known_product(contract)
    except DataError:
        return ''
    if contract.return_convention != product.return_convention:
        return ''
    return product.product


def proxy_isins(holdings):
    if not {'index_proxy_isin', 'instrument_type'}.issubset(holdings):
        return set()
    return set(holdings.loc[holdings.instrument_type.eq('future'), 'index_proxy_isin'].dropna()) - {''}


def proxy_fund(source, positions, funds):
    """An explicit position link takes precedence, even if it is now unavailable."""
    linked = source.get('proxy_position_id')
    if isinstance(linked, str) and linked:
        return matching_fund(positions.loc[linked].to_dict(), funds) if linked in positions.index else None
    isin = source.get('index_proxy_isin')
    if not isinstance(isin, str) or not isin:
        return None
    fund = matching_fund({'isin': isin}, funds)
    if (fund and (fund.asset_class == 'equity' or (not fund.asset_class and fund.equity_fund))
            and fund.replication in ('', 'physical') and fund.breakdown_basis == 'holdings'
            and not fund.proxy_source):
        return fund
    return None
