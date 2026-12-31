"""A positive finite quote must also be usable as an exact tax divisor."""
from decimal import Decimal
import json

import pytest

from portfolio_app.market import fixing_mirrors, fixings, official_feeds
from portfolio_app.market.acquisition import Capability, Failure, Gateway
from portfolio_app.market.feeds import ECB_EXR, ECB_XML, Feeds, Policy
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.taxes import tax_evidence as tax
from test_fixing_mirror_baskets import DAY, START, TODAY, bulletin
from test_official_feeds import FIRST, HEADER, ROW
from test_tax_chronology import converted, submit
from test_tax_evidence import clock, frame  # noqa: F401


def primary(text):
    return f'<Cube><Cube time="{FIRST}"><Cube currency="USD" rate="{text}"/></Cube></Cube>'.encode()


def secondary(text):
    return (HEADER + '\n' + ROW.replace('2.50', text)).encode()


def mirror(text, currency='USD', day=FIRST):
    return ('[{"date":"%s","base":"EUR","quote":"%s","rate":%s}]' % (day, currency, text)).encode()


@pytest.mark.parametrize('rate', ['1e2000000', '1e-2000000', '0.0000000001', '1000000000', '1.' + '2'*96])
@pytest.mark.parametrize('read', [
    lambda text: fixings.parse_ecb(primary(text)),
    lambda text: official_feeds.ecb_exr(lambda _: secondary(text)),
    lambda text: fixing_mirrors.frankfurter('USD', FIRST, FIRST, lambda _: mirror(text)),
    lambda text: fixing_mirrors.frankfurter_basket(START, TODAY, lambda _: mirror(text, 'AUD', DAY)),
])
def test_unusable_rate_never_enters_a_public_document(read, rate):
    with pytest.raises(DataError):
        read(rate)


def test_bank_rejects_an_oversized_integer_part_even_with_the_correct_decimal_places():
    bank = bulletin().replace('1,1111;', '1000000000,1111;', 1).encode()
    with pytest.raises(DataError):
        fixing_mirrors.bundesbank_basket(START, TODAY, lambda _: bank)


@pytest.mark.parametrize('rate', ['1.2345678901234567890123456789000', '0.000000001', '999999999.0000'])
def test_exact_digits_are_not_rounded_to_the_division_context(rate):
    for result in (fixings.parse_ecb(primary(rate)), official_feeds.ecb_exr(lambda _: secondary(rate)),
                   fixing_mirrors.frankfurter('USD', FIRST, FIRST, lambda _: mirror(rate))):
        assert result[str(FIRST)]['USD'].as_tuple() == Decimal(rate).as_tuple()


def test_bad_publication_cannot_establish_false_comparison_evidence(monkeypatch):
    reg = Feeds(Gateway(), {(Capability.FIXING, 'EUR'): Policy((ECB_XML, ECB_EXR))})
    calls = []

    def fetch(url, **options):
        calls.append(url)
        return primary('1e2000000') if url == fixings._XML else secondary('2.5')

    monkeypatch.setattr(fixings, 'get_bytes', fetch)
    result = fixings.dated_fixings('USD', 2024, FIRST, [str(FIRST)], feeds=reg)
    assert result.require() == {str(FIRST): {'USD': Decimal('2.5')}}
    assert result.source.provider == ECB_EXR.id and result.source.fallback == Failure.INVALID
    assert len(calls) == 2


@pytest.mark.parametrize('invalid', ['1e2000000', '1e-2000000', '0', '-1', 'NaN'])
def test_invalid_divisor_cannot_drop_a_payout_or_silently_use_an_older_fixing(invalid):
    daily = frame([(DAY, 12, 0, 0), ('2026-01-05', 12, 3, 0), ('2026-01-06', 12, 0, 0)])
    rates = {day: {'AUD': Decimal(value)} for day, value in ((DAY, '1.5'), ('2026-01-05', invalid),
                                                              ('2026-01-06', '1.5'))}
    with pytest.raises(DataError):
        tax.market_from_frame(daily, 'AUD', 2026, '2026-01-06', rates)


def test_unsafe_saved_divisor_is_not_used_and_original_bytes_are_recoverable(tmp_path, clock):
    args = tmp_path, 2025, 'invented', 'SYN'
    original = dict(converted(clock.day, units='1e2000000'), year=2025, instrument='invented')
    path = tax.cache_path(*args)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(original).encode()
    path.write_bytes(raw)
    assert not tax.read_market(*args)
    assert path.read_bytes() == raw
    assert submit(args, converted(clock.day))['distributions'] == '2'
    assert any(p.read_bytes() == raw for p in (path.parent/'.backups').glob('*.json'))


@pytest.mark.parametrize('amount', ['1e-2000000', '1e2000000'])
def test_conversion_failure_leaves_no_receipt_for_the_unconverted_amount(amount):
    used = {}
    with pytest.raises(DataError):
        tax.to_eur(Decimal(amount), 'AUD', DAY, {DAY: {'AUD': Decimal('1.50')}}, used=used)
    assert not used


def test_bad_refresh_preserves_valid_fixing_and_original_receipt(tmp_path, clock):
    args = tmp_path, 2025, 'invented', 'SYN'
    good = submit(args, converted(clock.day))
    bad = converted(clock.day, minute=30, units='1e-2000000')
    reported = submit(args, bad)
    assert reported['error']
    for key in ('fixings', 'fixing_source', 'distributions', 'start_price', 'end_price'):
        assert reported[key] == good[key]
