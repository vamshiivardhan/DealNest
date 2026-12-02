"""Conservative presentation rules; canonical links alone are not match evidence."""
from datetime import datetime, timezone
from db.identity import identity, pack_key
import math


VERIFIED_PLATFORMS = {'bigbasket', 'blinkit', 'dmart', 'jiomart', 'amazon-now'}
DEFAULT_LOCATION = 'Hyderabad (500006)'
DEFAULT_MAX_AGE = 86400


def utc(value):
    if value is None:
        return None
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def provenance(record, platform, now=None, *, max_age_seconds=DEFAULT_MAX_AGE):
    now = utc(now or datetime.utcnow())
    observed, imported = utc(record.observed_at), utc(record.imported_at)
    reasons = []
    declared = record.data_status or 'HISTORICAL'
    if declared != 'LIVE':
        return ('HISTORICAL' if declared == 'HISTORICAL' else 'UNAVAILABLE'), reasons
    if platform.slug not in VERIFIED_PLATFORMS:
        reasons.append('retailer_not_verified_live')
    if record.source_platform != platform.slug or record.source_type not in {'LIVE', 'AUTHORIZED_API'}:
        reasons.append('inconsistent_provenance')
    if observed is None:
        reasons.append('missing_observed_at')
    elif observed > now:
        reasons.append('future_observed_at')
    elif max_age_seconds is not None and (now - observed).total_seconds() > max_age_seconds:
        reasons.append('stale_observed_at')
    if imported is None or (observed and imported < observed):
        reasons.append('invalid_imported_at')
    if hasattr(record, 'is_synthetic') and record.is_synthetic is not False:
        reasons.append('synthetic_or_unknown_history_origin')
    return ('UNAVAILABLE' if reasons else 'LIVE'), reasons


def price(value):
    if value is None:
        return None
    value = float(value)
    return round(value, 2) if math.isfinite(value) and value > 0 else None


def retailer_link(listing, platform):
    """Do not imply a parent page selects the priced SKU or delivery location."""
    from urllib.parse import urlsplit
    url = listing.url or ''
    parsed = urlsplit(url)
    hosts = {'bigbasket': {'www.bigbasket.com', 'bigbasket.com'},
             'blinkit': {'blinkit.com', 'www.blinkit.com'},
             'dmart': {'www.dmart.in', 'dmart.in'},
             'jiomart': {'www.jiomart.com', 'jiomart.com', 'store1.jiomartjcp.com'},
             'amazon-now': {'www.amazon.in', 'amazon.in'}}
    if parsed.scheme != 'https' or parsed.hostname not in hosts.get(platform.slug, set()):
        return None, 'UNVERIFIED'
    parts = parsed.path.rstrip('/').split('/')
    uid = str(listing.platform_uid)
    if platform.slug == 'blinkit':
        exact = parts[-2:] == ['prid', uid]
    elif platform.slug == 'jiomart':
        exact = parts[-1] == uid or parts[-1].endswith('-' + uid)
    elif platform.slug in {'bigbasket', 'amazon-now'}:
        segment = 'pd' if platform.slug == 'bigbasket' else 'dp'
        exact = (segment, uid) in zip(parts, parts[1:])
    else:
        exact = False
    if platform.slug in {'bigbasket', 'blinkit', 'jiomart', 'amazon-now'} and not exact:
        return None, 'UNVERIFIED'
    return url, 'PRODUCT_ID_MATCH' if exact else 'VARIANT_UNVERIFIED'
