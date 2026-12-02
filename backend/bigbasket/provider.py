"""Contract for a future authorized BigBasket price provider.

Implementations must supply source capture time and delivery-area evidence from
an actual response. This module deliberately makes no network or database calls.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Iterable, Protocol


@dataclass(frozen=True)
class Observation:
    retailer: str
    product_id: str
    name: str
    pack_size: str
    variant: str
    location_key: str
    store_id: str | None
    price: Decimal
    in_stock: bool | None
    observed_at: datetime
    evidence: str

    def validate(self) -> None:
        for field in ('retailer', 'product_id', 'name', 'pack_size', 'variant', 'location_key', 'evidence'):
            if not str(getattr(self, field) or '').strip():
                raise ValueError(f'{field} is required')
        if not isinstance(self.price, Decimal) or not self.price.is_finite() or self.price <= 0:
            raise ValueError('price must be a positive finite Decimal')
        if self.in_stock is not None and not isinstance(self.in_stock, bool):
            raise ValueError('in_stock must be true, false, or unknown')
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            raise ValueError('observed_at must have a timezone')
        if self.observed_at > datetime.now(timezone.utc):
            raise ValueError('observed_at cannot be in the future')


class BigBasketProvider(Protocol):
    """Provider implementations return observations, or raise on failure.

    location_key must be provider-confirmed, not merely a requested pincode.
    A provider with cached responses must return the original capture time.
    An unknown variant or unverified location cannot satisfy this contract.
    """
    def fetch(self, product_ids: Iterable[str], location_key: str) -> Iterable[Observation]: ...


def compare_prices(old: Observation, new: Observation) -> tuple[Decimal, Decimal] | None:
    """Return signed absolute and percentage changes only for evidenced identity."""
    old.validate()
    new.validate()
    keys = ('retailer', 'product_id', 'pack_size', 'variant', 'location_key')
    if any(getattr(old, k) != getattr(new, k) for k in keys):
        return None
    # A store identifier on either side requires the same identifier on both.
    if old.store_id != new.store_id or new.observed_at <= old.observed_at:
        return None
    difference = new.price - old.price
    return difference, difference * Decimal('100') / old.price
