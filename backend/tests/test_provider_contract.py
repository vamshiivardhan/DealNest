from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import pytest
from bigbasket.provider import Observation, compare_prices


def observation():
    return Observation('bigbasket', '123', 'Milk', '500 ml', 'toned', 'service-area-1',
                       'store-1', Decimal('20'), True,
                       datetime.now(timezone.utc) - timedelta(minutes=2), 'response location and store')


def test_comparison_requires_same_evidenced_identity():
    old = observation()
    new = replace(old, price=Decimal('25'), observed_at=old.observed_at + timedelta(minutes=1))
    assert compare_prices(old, new) == (Decimal('5'), Decimal('25'))
    for field in ('product_id', 'pack_size', 'variant', 'location_key', 'store_id'):
        assert compare_prices(old, replace(new, **{field: 'different'})) is None
    assert compare_prices(old, replace(new, observed_at=old.observed_at)) is None


def test_rejects_unverifiable_or_invalid_observations():
    old = observation()
    for kwargs in ({'evidence': ''}, {'pack_size': ''}, {'price': Decimal('0')},
                   {'price': Decimal('NaN')}, {'observed_at': datetime.now()}):
        with pytest.raises(ValueError):
            replace(old, **kwargs).validate()
