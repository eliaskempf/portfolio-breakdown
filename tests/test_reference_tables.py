"""Synthetic HTML boundaries for public overnight margins and current €STR."""
from datetime import date
from decimal import Decimal

import pytest

from portfolio_app.derivatives.contract_margin import Margins, parse_overnight
from portfolio_app.derivatives.derivative_market import make_contract
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies.futures_reference import _parse_estr
from test_futures_comparison import synthetic_reference_html
from test_margin_sources import CONTRACT, STAMP


ECB, BROKER = synthetic_reference_html()
OTHER_PRODUCT = BROKER.replace('FMWN', 'FXXP')
INTRADAY = (BROKER.replace('Exchange', 'Market').replace('Overnight', 'Intraday')
            .replace('2000', '200').replace('1500', '150'))
ROW_ONLY = BROKER[BROKER.index('<tr><td>'):-len('</table>')]


@pytest.mark.parametrize('bad', [
    OTHER_PRODUCT + INTRADAY,
    OTHER_PRODUCT + '<table>' + ROW_ONLY + '</table>',
    OTHER_PRODUCT + ROW_ONLY,
    OTHER_PRODUCT[:-8] + INTRADAY[7:],
    OTHER_PRODUCT[:-8] + INTRADAY[7:].replace('<th>', '<td>').replace('</th>', '</td>'),
    OTHER_PRODUCT[:-8] + '<tr><th>Changed basis</th></tr>' + ROW_ONLY + '</table>',
    OTHER_PRODUCT[:-8] + '<tr><td>Changed basis</td></tr>' + ROW_ONLY + '</table>',
    OTHER_PRODUCT + '<table><tr><td>Outer' + INTRADAY + '</td></tr></table>',
])
def test_unrelated_rows_never_inherit_overnight_headers(bad):
    book = parse_overnight(bad, observed=STAMP)
    assert book.lookup(CONTRACT, 1) is None
    assert book.lookup(CONTRACT, -1) is None
    assert book.lookup(make_contract('FXXP', '2027-03-19'), 1) == Margins(2000, 1500)


@pytest.mark.parametrize('bad', [
    INTRADAY + ROW_ONLY,
    BROKER.replace('<table>', '').replace('</table>', ''),
    BROKER.replace('<th>Overnight Initial', '<th colspan="2">Overnight Initial'),
    BROKER.replace('<td>2000', '<td rowspan="2">2000'),
    BROKER.replace('<td>2000</td>', '<td>2000'),
    BROKER.replace('<td>2000', '<td><table><tr><td>200</td></tr></table>2000'),
    BROKER.removesuffix('</table>'),
    BROKER + BROKER,
])
def test_missing_ambiguous_or_malformed_overnight_table_is_unavailable(bad):
    with pytest.raises(DataError):
        parse_overnight(bad)


def test_later_headers_can_independently_establish_each_product():
    for text in (INTRADAY + BROKER, INTRADAY[:-8] + BROKER[7:],
                 BROKER.replace('<th>Exchange', '<th>Exchange EUREX'),
                 BROKER.replace('<td>EUREX</td>', '<th scope="row">EUREX</th>')):
        result = parse_overnight(text, observed=STAMP)
        assert result.lookup(CONTRACT, 1) == Margins(2000, 1500)
        assert result.lookup(CONTRACT, -1) == Margins(1800, 1400)


@pytest.mark.parametrize('bad', [
    ECB.replace('</tr><tr>', '</tr></table><table><tr>'),
    ECB.replace('<table>', '').replace('</table>', ''),
    ECB.removesuffix('</table>'),
    ECB.replace('<td>Rate', '<td rowspan="2">Rate'),
    ECB.replace('<td>1.25</td>', '<td></td>'),
    ECB.replace('<td>1.25</td>', '<td>1.25</td><td>2.50</td>'),
    ECB.replace('<td>1.25', '<td><table><tr><td>1.25</td></tr></table>'),
    ECB + ECB,
    ECB + '<table><tr><td>Reference date</td><td>03-01-2025</td></tr></table>',
])
def test_rate_and_date_need_one_table_and_unambiguous_cells(bad):
    with pytest.raises(DataError):
        _parse_estr(bad)


def test_rate_and_date_allow_unrelated_tables_and_inline_markup():
    page = BROKER + ECB.replace('Rate', '<b>Rate</b>').replace('1.25', '<span>1.25</span>') + INTRADAY
    assert _parse_estr(page) == {date(2025, 1, 2): Decimal('1.25')}
