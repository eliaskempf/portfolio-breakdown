"""Boundary checks with invented prices and a controlled US publication clock."""
from datetime import date, datetime, timedelta

import pytest

from portfolio_app.market import feeds, option_market, rate_feeds
from portfolio_app.market.us_publications import last_due_curve, publication_dates
from portfolio_app.portfolio.holdings import DataError
from test_curve_mirror import CSV, FIRST, blob, setup
from test_option_input_sources import CONTRACT, NOW, Provider, quote
from test_rate_feeds import CURVE, xml_curve

OFFICIAL = [feeds.TREASURY_CSV, feeds.TREASURY_XML]
SOURCES = [*OFFICIAL, feeds.YIELDWATCH]
DAYS = [date(2025, 1, d) for d in (2, 3, 6, 7)]
SECOND = timedelta(seconds=1)


def bulletin(source, days):
    if source == feeds.YIELDWATCH:
        return blob(*days)
    if source == feeds.TREASURY_XML:
        return xml_curve(*days)
    header, row = CURVE.splitlines(keepends=True)
    return header + b''.join(day.strftime('%m/%d/%Y').encode() + row[10:] for day in days)


def estimate(monkeypatch, provider, clock, step, *, reuse=False):
    inputs = option_market.ModelInputs(provider)
    trade = option_market.select_quote(CONTRACT, quote(CONTRACT), 400, NOW, spot_time=NOW)
    if reuse:
        assert inputs(CONTRACT, trade).delta is not None
        clock[0] += step
    else:
        original = provider.dividends

        def delayed(ticker):
            clock[0] += step
            return original(ticker)

        monkeypatch.setattr(provider, 'dividends', delayed)
    return lambda: inputs(CONTRACT, trade)


@pytest.mark.parametrize('source', OFFICIAL)
@pytest.mark.parametrize('reuse', [True, False])
@pytest.mark.parametrize('published', [True, False])
def test_estimate_still_needs_the_due_close_after_slow_dividends_or_annual_reuse(
        monkeypatch, source, reuse, published):
    clock, wire = setup(monkeypatch, source)
    clock[0] = datetime.fromisoformat('2025-01-07T22:59:59Z')
    wire.side_effect = [bulletin(source, DAYS if published else DAYS[:-1])]
    price = estimate(monkeypatch, Provider(), clock, SECOND, reuse=reuse)
    if published:
        assert price().curve.day == '2025-01-07'
    else:
        with pytest.raises(DataError, match='Missing dated Treasury yields'):
            price()
    wire.assert_called_once()


@pytest.mark.parametrize('source', SOURCES)
def test_receipt_from_a_reversed_clock_cannot_supply_a_new_model(monkeypatch, source):
    clock, wire = setup(monkeypatch, source)
    clock[0] = datetime.fromisoformat('2025-01-08T15:00:00Z')

    def transfer(*args, **kwargs):
        clock[0] += 2 * SECOND
        return bulletin(source, DAYS)

    wire.side_effect = transfer
    price = estimate(monkeypatch, Provider(), clock, -SECOND)
    with pytest.raises(DataError, match='Missing dated Treasury yields'):
        price()
    wire.assert_called_once()


@pytest.mark.parametrize('source', [feeds.TREASURY_CSV, feeds.YIELDWATCH])
@pytest.mark.parametrize('crossing', ['warm', 'transit'])
def test_saturday_evening_does_not_invalidate_fridays_delivery(monkeypatch, source, crossing):
    clock, wire = setup(monkeypatch, source)
    clock[0] = datetime.fromisoformat('2026-01-03T22:59:59Z')

    def transfer(*args, **kwargs):
        if crossing == 'transit':
            clock[0] += SECOND
        return blob(FIRST) if source == feeds.YIELDWATCH else CSV

    wire.side_effect = transfer
    assert list(rate_feeds.treasury(2026).require()) == [FIRST]
    if crossing == 'warm':
        clock[0] += SECOND
    assert rate_feeds.treasury(2026).cached
    wire.assert_called_once()


@pytest.mark.parametrize('stamp', ['2026-01-01T22:00Z', '2026-01-02T16:59:59Z'])
def test_no_annual_request_before_the_first_possible_release(monkeypatch, stamp):
    clock, wire = setup(monkeypatch, *SOURCES)
    clock[0] = datetime.fromisoformat(stamp)
    assert rate_feeds.treasury(2026).value is None
    wire.assert_not_called()
    clock[0] = datetime.fromisoformat('2026-01-02T17:00:00Z')
    wire.side_effect = [CSV]
    assert list(rate_feeds.treasury(2026).require()) == [FIRST]
    wire.assert_called_once()


@pytest.mark.parametrize('missing', [False, True])
def test_prior_year_remains_eligible_during_a_new_release_only_if_complete(monkeypatch, missing):
    clock, wire = setup(monkeypatch, feeds.YIELDWATCH)
    clock[0] = datetime.fromisoformat('2026-12-30T22:40:42Z')
    days = sorted(publication_dates(2025))
    wire.side_effect = [blob(*(days[:-1] if missing else days))]
    result = rate_feeds.treasury(2025)
    if missing:
        assert result.value is None
    else:
        assert sorted(result.require()) == days
    assert rate_feeds.treasury(2026).value is None
    wire.assert_called_once()


def test_blank_publication_has_its_own_edition_even_without_an_observed_rate():
    assert last_due_curve(2010, date(2010, 10, 10)) == date(2010, 10, 8)
    assert last_due_curve(2010, date(2010, 10, 11)) == date(2010, 10, 11)


@pytest.mark.parametrize('source', OFFICIAL)
def test_later_deadline_does_not_invalidate_a_historical_mark(monkeypatch, source):
    clock, wire = setup(monkeypatch, source)
    clock[0] = datetime.fromisoformat('2025-01-08T22:59:59Z')
    wire.side_effect = [bulletin(source, DAYS)]
    price = estimate(monkeypatch, Provider(), clock, SECOND, reuse=True)
    assert price().curve.day == '2025-01-07'
    wire.assert_called_once()
