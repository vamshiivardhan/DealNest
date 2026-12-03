import os
from datetime import datetime, timedelta
from collections import OrderedDict
from threading import Lock
from time import monotonic
from pydantic_core import to_json
from fastapi import Request, Response
from api.deals_page import live_page
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import and_, desc, func, or_
from sqlalchemy.orm import Session

from db.database import SessionLocal, get_db
from db.models import Platform, PriceHistory, Product, StoreListing
from db.upsert import _extract_name_quantity, ensure_upsert_schema, format_display_quantity
from api.integrity import DEFAULT_LOCATION, DEFAULT_MAX_AGE, identity, price, provenance, utc, retailer_link


def initialize_database() -> None:
    """Create missing tables and add comparison columns to existing databases."""
    db = SessionLocal()
    try:
        ensure_upsert_schema(db)
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app):
    initialize_database()
    yield


app = FastAPI(
    lifespan=lifespan,
    title="DealNest API",
    version="1.0.0",
    description="Grocery price aggregation and cross-platform comparison",
)

_extra_origins = [
    origin.strip()
    for origin in os.getenv("ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "https://deallnest.netlify.app",
        *_extra_origins,
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def prevent_price_caching(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


def _data_age(observed_at: datetime | None, now: datetime | None = None) -> tuple[int | None, str | None]:
    if observed_at is None:
        return None, None
    ref = now or datetime.utcnow()
    seconds = int((utc(ref) - utc(observed_at)).total_seconds())
    if seconds < 0:
        return None, None
    if seconds < 60:
        label = f"{seconds}s ago"
    elif seconds < 3600:
        label = f"{seconds // 60}m ago"
    elif seconds < 86400:
        label = f"{seconds // 3600}h ago"
    else:
        label = f"{seconds // 86400}d ago"
    return seconds, label


def _quantity_for(product: Product, offers: list[dict[str, Any]] | None = None) -> str | None:
    if product.quantity:
        formatted = format_display_quantity(product.quantity)
        if formatted:
            return formatted
    if product.base_quantity is not None:
        amount = format(product.base_quantity, "f")
        formatted = format_display_quantity(f"{amount} {product.base_unit or ''}".strip())
        if formatted:
            return formatted
    _, parsed = _extract_name_quantity(product.name, "")
    if parsed:
        return parsed
    if offers:
        for offer in offers:
            listing = offer.get("listing")
            if listing and listing.raw_title:
                _, listing_qty = _extract_name_quantity(listing.raw_title, "")
                if listing_qty:
                    return listing_qty
    return None


_CATEGORY_RULES = [
    ("Fruits & Vegetables", ("fruits-vegetables", "fresh_vegetables", "fresh_fruits", "vegetable", "fruit", "herbs", "exotics", "leafies", "mangoes", "apples_pears")),
    ("Dairy, Bread & Eggs", ("bakery-cakes-dairy", "dairy_bread_eggs", "dairy & beverages", "milk", "bread", "butter", "curd", "yogurt", "paneer", "cheese", "eggs", "lassi", "cream_whitener")),
    ("Beverages", ("beverages", "drinks_juices", "coffee_tea", "soft_drinks", "fruit_juice", "energy_drinks", "mango_drinks", "pure_juices", "concentrates", "coconut_water", "tea", "coffee", "water_ice_cubes", "herbal_drinks", "cold_coffee")),
    ("Staples", ("foodgrains-oil-masala", "rice_atta_dal", "oils_ghee_masala", "grocery", "rice", "atta", "dal", "oil", "ghee", "masala", "spices", "salt", "sugar", "dry_fruits", "pulses", "flours", "noodles")),
    ("Snacks", ("snacks-branded-foods", "packaged food", "chips", "biscuits", "cookies", "chocolates", "candies", "ready_to_cook", "breakfast_foods", "muesli", "oats", "flakes", "indian_snacks", "indian_sweets", "pastes_sauces", "ice_cream", "energy_bars", "cakes_rolls", "bhujia", "gourmet-world-food")),
    ("Household", ("cleaning-household", "laundry_dishcare", "household_cleaners", "home cleaners", "home utility", "home_utilities", "kitchen & dining", "kitchen_utilities", "tissues_napkins", "home furnishing", "detergent", "dishcare", "pooja")),
    ("Personal Care", ("personal care", "hair_care", "bath_body", "oral_care", "feminine_hygiene", "feminine_care", "mens_grooming", "makeup_beauty", "lip_cosmetics", "face_cosmetics", "skin_care", "bath_hand_wash", "face_care", "pharma_wellness", "pure_otc", "nutritional_supplements", "health_wellness", "diapers_more")),
]


_TITLE_RULES = [
    ("Fruits & Vegetables", ("onion", "potato", "tomato", "banana", "apple", "coriander", "spinach", "capsicum", "carrot", "beetroot")),
    ("Dairy, Bread & Eggs", ("milk", "curd", "dahi", "paneer", "butter", "cheese", "bread", "eggs", "yogurt", "lassi")),
    ("Staples", ("atta", "rice", "dal", "oil", "ghee", "salt", "sugar", "masala", "turmeric", "jeera")),
    ("Beverages", ("juice", "cola", "pepsi", "sprite", "coffee", "tea", "water", "sting", "red bull", "buttermilk")),
    ("Snacks", ("biscuit", "cookie", "chips", "chocolate", "noodles", "maggi", "ice cream", "namkeen", "bhujia", "wafer")),
    ("Household", ("detergent", "dishwash", "cleaner", "harpic", "lizol", "tissue", "napkin", "toilet", "garbage")),
]


def _category_group(raw_category: str | None, product_name: str | None = None) -> str:
    cat = (raw_category or "").strip().casefold()
    for group_name, tokens in _CATEGORY_RULES:
        if any(tok in cat for tok in tokens):
            return group_name
    title = (product_name or "").strip().casefold()
    for group_name, tokens in _TITLE_RULES:
        if any(token in title for token in tokens):
            return group_name
    return "Other"


def _previous_prices(db: Session, offers) -> dict[int, float]:
    """Use only genuine prior live observations of this exact listing/store."""
    listings = {o['listing'].id: o for o in offers if o['eligible']}
    previous = {}
    ids = list(listings)
    for start in range(0, len(ids), 500):
        rows = db.query(PriceHistory).join(StoreListing, StoreListing.id == PriceHistory.store_listing_id).filter(
            PriceHistory.data_status == 'LIVE',
            PriceHistory.observed_at < StoreListing.observed_at,
            PriceHistory.selling_price != StoreListing.current_selling_price,
            PriceHistory.store_listing_id.in_(ids[start:start+500]),
            PriceHistory.is_synthetic.is_(False),
        ).order_by(PriceHistory.observed_at.desc(), PriceHistory.id.desc()).all()
        for point in rows:
            offer = listings[point.store_listing_id]
            listing, platform = offer['listing'], offer['platform']
            if point.store_listing_id in previous or not offer['eligible']:
                continue
            if provenance(point, platform)[0] != 'LIVE':
                continue
            if point.product_id != listing.canonical_product_id or point.platform_id != listing.platform_id:
                continue
            if point.location != listing.location or point.store_id != listing.store_id:
                continue
            if utc(point.observed_at) >= utc(listing.observed_at):
                continue
            old = price(point.selling_price)
            if old is not None and old != price(listing.current_selling_price):
                previous[listing.id] = old
    return previous


@app.get("/", tags=["Health"])
@app.get("/health", tags=["Health"])
def health_check(db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        db.execute(StoreListing.__table__.select().limit(1))
        database_status = "connected"
    except Exception as exc:
        database_status = f"unreachable: {exc}"
    return {"status": "healthy", "database": database_status, "timestamp": datetime.utcnow()}


# Bound serialized responses by both bytes and age. Rendering a cached page requires
# no ORM/session objects and does not repeat FastAPI's per-field serialization.
_pages = OrderedDict()
_page_lock = Lock()
_page_bytes = 0


def _cached_page(key):
    with _page_lock:
        entry = _pages.get(key)
        if entry and monotonic() < entry[0]:
            _pages.move_to_end(key)
            return Response(entry[1], media_type='application/json')


def _remember_page(key, page, expires_in):
    global _page_bytes
    body = to_json(page)
    with _page_lock:
        old = _pages.pop(key, None)
        if old:
            _page_bytes -= len(old[1])
        _pages[key] = (monotonic() + max(0, min(30, expires_in)), body)
        _page_bytes += len(body)
        while _page_bytes > 32 * 1024 * 1024 or len(_pages) > 256:
            _page_bytes -= len(_pages.popitem(last=False)[1][1])
    return Response(body, media_type='application/json')


@app.get("/api/v1/products/search", tags=["Products"])
@app.get("/products/search", tags=["Products"])
@app.get("/api/v1/deals", tags=["Products"])
@app.get("/deals", tags=["Products"])
@app.get("/api/v1/products/compare", tags=["Products"])
@app.get("/products/compare", tags=["Products"])
def compare_products(
    q: str | None = Query(default=None, description="Search canonical product names"),
    search: str | None = Query(default=None, description="Legacy search parameter"),
    location: str | None = Query(default=None),
    platform: str | None = Query(default=None, description="Platform slug or name"),
    platform_id: int | None = Query(default=None, description="Legacy platform filter"),
    multi_store_only: bool = Query(default=False, description="Only return products with offers from 2+ platforms"),
    min_stores: int | None = Query(default=None, ge=1, le=5, description="Only return products with offers from at least N platforms"),
    category: Annotated[str | None, Query(description="Category group filter")] = None,
    sort: str = Query(default="lowest_price", pattern="^(most_stores|lowest_price|biggest_drop|most_savings|recent)$"),
    limit: int = Query(default=2500, ge=1, le=2500),
    skip: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    data_scope: Literal['LIVE', 'HISTORICAL', 'ALL'] = 'LIVE',
    include_stale: bool = False,
    max_age_seconds: Annotated[int, Query(ge=1, le=2592000)] = DEFAULT_MAX_AGE,
    store_id: str | None = None,
    contains_platform: str | None = None,
    request: Request = None,
) -> list[dict[str, Any]]:
    query = (db.query(Product, StoreListing, Platform)
             .join(StoreListing, StoreListing.canonical_product_id == Product.id)
             .join(Platform, Platform.id == StoreListing.platform_id))
    search_term = (q or search or '').strip()
    requested_location = location or DEFAULT_LOCATION
    if requested_location.casefold() != 'all locations':
        query = query.filter(StoreListing.location == requested_location.strip())
    if store_id:
        query = query.filter(StoreListing.store_id == store_id)
    if platform_id is not None:
        query = query.filter(Platform.id == platform_id)
    elif platform and platform.casefold() != 'all':
        slug = platform.casefold().replace('_', '-')
        query = query.filter(or_(func.lower(Platform.slug) == slug, func.lower(Platform.name) == platform.casefold()))

    now = datetime.utcnow()
    required = min_stores if min_stores is not None else (2 if multi_store_only else 1)
    ranked_ids = None
    cache_key = None
    if data_scope == 'LIVE' and not include_stale and db.get_bind().dialect.name == 'postgresql':
        if request is not None:
            cache_key = (db.get_bind(), requested_location, platform, platform_id, store_id, search_term,
                         category, required, sort, limit, skip, contains_platform, max_age_seconds)
            cached = _cached_page(cache_key)
            if cached is not None:
                return cached
            # Rank, hydrate, and read history from the same catalog revision.
            if not db.in_transaction():
                db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        ranked_ids = live_page(db, now=now, max_age=max_age_seconds, location=requested_location,
            platform=platform, platform_id=platform_id, store_id=store_id, search=search_term,
            category=category, category_rules=_CATEGORY_RULES, title_rules=_TITLE_RULES,
            required=required, sort=sort, limit=limit, skip=skip, contains_platform=contains_platform)
        if ranked_ids is not None:
            query = query.filter(StoreListing.id.in_([i for group in ranked_ids for i in group]))
    if data_scope in {'LIVE', 'HISTORICAL'}:
        query = query.filter(StoreListing.data_status == data_scope) if data_scope == 'LIVE' else query.filter(
            or_(StoreListing.data_status == 'HISTORICAL', StoreListing.data_status.is_(None)))
    if data_scope == 'LIVE' and not include_stale:
        query = query.filter(StoreListing.observed_at.between(now-timedelta(seconds=max_age_seconds), now))
    search_hits = None
    if search_term and ranked_ids is None:
        pattern = f'%{search_term}%'
        hits = query.filter(or_(Product.name.ilike(pattern), Product.brand.ilike(pattern),
                                StoreListing.raw_title.ilike(pattern), StoreListing.source_brand.ilike(pattern)))
        search_hits = {row.id for row in hits.with_entities(StoreListing.id)}
    deduped = {}
    for product, listing, retailer in query.order_by(StoreListing.id).all():
        status, issues = provenance(
            listing,
            retailer,
            now,
            max_age_seconds=None if include_stale else max_age_seconds,
        )
        if data_scope != 'ALL' and status != data_scope:
            continue
        age, age_label = _data_age(listing.observed_at, now)
        stale = age is not None and age > max_age_seconds
        if status == 'LIVE' and stale and not include_stale:
            continue
        key = (retailer.id, listing.platform_uid, listing.location, listing.store_id, status)
        rank = (utc(listing.observed_at) or datetime.min, listing.id)
        if key not in deduped or rank > deduped[key]['rank']:
            match_key, match_issues = identity(listing)
            location_issues = []
            if listing.location_verified is not True or not listing.store_id:
                location_issues.append('unverified_location_or_store')
                if retailer.slug == 'blinkit':
                    location_issues.append('rotating_location_pool_not_preserved')
            issues = issues + match_issues + location_issues
            if status == 'LIVE' and utc(listing.observed_at) == utc(listing.imported_at):
                issues.append('fetch_time_not_separately_recorded')
            if price(listing.current_selling_price) is None:
                issues.append('invalid_selling_price')
            if listing.in_stock is None:
                issues.append('unknown_availability')
            if stale:
                issues.append('stale')
            deduped[key] = dict(product=product, listing=listing, platform=retailer,
                                rank=rank, status=status, issues=issues, match_key=match_key,
                                match_issues=match_issues, age=age, age_label=age_label,
                                stale=stale, eligible=status == 'LIVE' and not issues)

    grouped = {}
    for offer in deduped.values():
        listing = offer['listing']
        # Unknown source identity is never promoted to an exact canonical match.
        match = ('uncertain', listing.id) if offer['match_issues'] else offer['match_key']
        key = (offer['status'], listing.location, match) if not offer['match_issues'] else (offer['product'].id, offer['status'], listing.location, match)
        grouped.setdefault(key, []).append(offer)
    for offers in grouped.values():
        for offer in offers:
            same_retailer = [o for o in offers if o['platform'].id == offer['platform'].id]
            if len(same_retailer) > 1:
                offer['eligible'] = False
                offer['issues'].append('multiple_store_or_uid_candidates')

    previous = _previous_prices(db, list(deduped.values()))
    result = []
    for key, offers in grouped.items():
        if search_hits is not None and not any(o['listing'].id in search_hits for o in offers):
            continue
        if contains_platform and not any(o["platform"].slug == contains_platform for o in offers):
            continue
        eligible_platforms = {o['platform'].id for o in offers if o['eligible']}
        if required > 1 and len(eligible_platforms) < required:
            continue
        product = offers[0]['product']
        cat_group = _category_group(product.category, offers[0]['listing'].raw_title)
        if isinstance(category, str) and category.strip() and category.strip().casefold() not in {'all', 'all categories'}:
            if cat_group.casefold() != category.strip().casefold() and (product.category or '').casefold() != category.strip().casefold():
                continue
        eligible = [o for o in offers if o['eligible'] and o['listing'].in_stock is True]
        eligible_prices = [price(o['listing'].current_selling_price) for o in eligible if price(o['listing'].current_selling_price) is not None]
        lowest = min(eligible_prices, default=None)
        highest = max(eligible_prices, default=None)
        store_savings = round(highest - lowest, 2) if (lowest is not None and highest is not None and len(eligible_prices) >= 2 and highest > lowest) else 0.0
        mrp_savings_list = [
            round(price(o['listing'].current_mrp) - price(o['listing'].current_selling_price), 2)
            for o in eligible
            if price(o['listing'].current_mrp) is not None and price(o['listing'].current_selling_price) is not None and price(o['listing'].current_mrp) > price(o['listing'].current_selling_price)
        ]
        mrp_savings = max(mrp_savings_list, default=0.0)
        winner = next((o['platform'].name for o in eligible if price(o['listing'].current_selling_price) == lowest), None)
        canonical_quantity = _quantity_for(product)
        rendered = []
        drops = []
        for offer in sorted(offers, key=lambda o: (o['platform'].name, o['listing'].id)):
            listing, retailer = offer['listing'], offer['platform']
            selling, mrp = price(listing.current_selling_price), price(listing.current_mrp)
            link, link_status = retailer_link(listing, retailer)
            discount = round((mrp-selling)*100/mrp, 2) if selling is not None and mrp is not None and mrp >= selling else None
            previous_price = previous.get(listing.id)
            if previous_price is not None and selling is not None:
                drops.append(previous_price-selling)
            rendered.append({
                'listing_id': listing.id, 'platform_uid': listing.platform_uid,
                'platform_slug': retailer.slug, 'platform_name': retailer.name,
                'name': listing.raw_title, 'brand': listing.source_brand,
                'pack_size': listing.source_quantity, 'canonical_pack_size': canonical_quantity,
                'current_price': selling, 'mrp': mrp, 'discount_percent': discount,
                'in_stock': listing.in_stock, 'delivery_charge': None,
                'location': listing.location, 'store_id': listing.store_id,
                'location_verified': listing.location_verified is True and bool(listing.store_id),
                'url': link, 'url_identity_status': link_status,
                'website_location_verified': False,
                'offer_conditions': 'UNKNOWN',
                'price_basis': 'RETAILER_REPORTED_SELLING_PRICE',
                'last_updated': listing.last_updated,
                'source_platform': listing.source_platform, 'source_type': listing.source_type or 'UNKNOWN',
                'data_status': offer['status'], 'declared_data_status': listing.data_status,
                'observed_at': listing.observed_at, 'imported_at': listing.imported_at,
                'data_age_basis': 'stored_observed_at',
                'data_age_seconds': offer['age'], 'data_age': offer['age_label'],
                'is_stale': offer['stale'], 'match_status': 'UNCERTAIN' if offer['match_issues'] else 'EXACT',
                'comparison_eligible': offer['eligible'], 'integrity_issues': offer['issues'],
                'is_lowest': offer['eligible'] and listing.in_stock is True and lowest is not None and selling == lowest,
                'previous_price': previous_price,
            })
        result.append({
            'id': product.id, 'comparison_key': ':'.join(str(o['listing'].id) for o in offers),
            'name': offers[0]['listing'].raw_title, 'canonical_name': product.name,
            'brand': offers[0]['listing'].source_brand, 'canonical_brand': product.brand,
            'category': product.category, 'category_group': cat_group,
            'quantity': offers[0]['listing'].source_quantity or _quantity_for(product),
            'quantity_basis': 'SOURCE' if offers[0]['listing'].source_quantity else 'CANONICAL_UNVERIFIED',
            'image_url': product.image_url or next((o['listing'].image_url for o in offers if o['listing'].image_url), None),
            'data_status': key[0] if len(key) == 3 else key[1], 'location': key[1] if len(key) == 3 else key[2],
            'comparison_status': 'EXACT' if len(eligible_platforms) >= 2 else 'INSUFFICIENT_VERIFIED_OFFERS',
            'last_seen': max((utc(o['listing'].observed_at) for o in offers if o['listing'].observed_at), default=None),
            'lowest_price': lowest, 'lowest_platform': winner, 'best_platform': winner,
            'store_savings': store_savings, 'mrp_savings': mrp_savings, 'offers': rendered,
            'matched_store_count': len(eligible_platforms), 'biggest_drop': max([0]+drops), '_savings': (store_savings, mrp_savings),
        })
    if ranked_ids is not None:
        ranks = {ids[0]: rank for rank, ids in enumerate(ranked_ids)}
        result.sort(key=lambda r: ranks[min(o['listing_id'] for o in r['offers'])])
    elif sort == 'most_stores':
        result.sort(key=lambda r: (-r['matched_store_count'], r['lowest_price'] if r['lowest_price'] is not None else float('inf'), -r['store_savings'], r['name'], r['id']))
    elif sort == 'recent':
        result.sort(key=lambda r: (r['last_seen'] is None, -(r['last_seen'].timestamp() if r['last_seen'] else 0), r['id'], r['comparison_key']))
    elif sort == 'biggest_drop':
        result.sort(key=lambda r: (-r['biggest_drop'], r['name'], r['id'], r['comparison_key']))
    elif sort == 'most_savings':
        result.sort(key=lambda r: (-r['_savings'][0], -r['_savings'][1], r['lowest_price'] if r['lowest_price'] is not None else float('inf'), r['name']))
    else:
        result.sort(key=lambda r: (r['lowest_price'] is None, r['lowest_price'] if r['lowest_price'] is not None else float('inf'), r['name'], r['id'], r['comparison_key']))
    page = result if ranked_ids is not None else result[skip:skip+limit]
    for row in page:
        row.pop('_savings')
    if cache_key is not None:
        expires = min((utc(o['observed_at']) + timedelta(seconds=max_age_seconds)
                       for r in page for o in r['offers']), default=now + timedelta(seconds=30))
        return _remember_page(cache_key, page, (expires - datetime.utcnow()).total_seconds())
    return page


@app.get("/api/v1/products/{product_id}/history", tags=["History"])
@app.get("/products/{product_id}/history", tags=["History"])
def product_price_history(
    product_id: int,
    include_synthetic: bool = Query(default=False, description="Include synthetic fallback history points"),
    db: Session = Depends(get_db),
    data_scope: Literal["LIVE", "HISTORICAL", "ALL"] = "ALL",
    location: str | None = None,
    store_id: str | None = None,
) -> dict[str, Any]:
    product = db.query(Product).filter(Product.id == product_id).first()
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    history_query = (
        db.query(PriceHistory, Platform)
        .join(Platform, Platform.id == PriceHistory.platform_id)
        .join(StoreListing, StoreListing.id == PriceHistory.store_listing_id)
        .filter(PriceHistory.product_id == product_id)
        .filter(PriceHistory.product_id == StoreListing.canonical_product_id,
                PriceHistory.platform_id == StoreListing.platform_id)
    )
    if not include_synthetic:
        history_query = history_query.filter(PriceHistory.is_synthetic.is_(False))
    points = history_query.order_by(Platform.name, PriceHistory.recorded_at, PriceHistory.id).all()
    grouped = {}
    for history, platform_row in points:
        status, issues = provenance(history, platform_row)
        if data_scope != 'ALL' and status != data_scope:
            continue
        if location and history.location != location:
            continue
        if store_id and history.store_id != store_id:
            continue
        # Separate provenance, physical scope AND listing identity into series.
        key = (platform_row.id, status, history.location, history.store_id, history.store_listing_id)
        series = grouped.setdefault(key, {
            'platform_slug': platform_row.slug, 'platform_name': platform_row.name,
            'data_status': status, 'location': history.location, 'store_id': history.store_id,
            'listing_id': history.store_listing_id, 'history': [],
        })
        series['history'].append({
            'price': price(history.selling_price), 'mrp': price(history.mrp),
            'in_stock': history.in_stock, 'recorded_at': history.recorded_at,
            'source_platform': history.source_platform, 'source_type': history.source_type or 'UNKNOWN',
            'data_status': status, 'declared_data_status': history.data_status,
            'observed_at': history.observed_at, 'imported_at': history.imported_at,
            'data_age_seconds': _data_age(history.observed_at)[0],
            'is_synthetic': history.is_synthetic, 'integrity_issues': issues,
        })

    return {
        "product_id": product.id,
        "product_name": product.name,
        "quantity": _quantity_for(product),
        "platforms": sorted(grouped.values(), key=lambda item: item["platform_name"].casefold()),
    }


@app.get("/api/v1/locations", tags=["Locations"])
@app.get("/locations", tags=["Locations"])
def get_available_locations(db: Session = Depends(get_db)) -> list[str]:
    results = db.query(StoreListing.location).distinct().all()
    return sorted(location for (location,) in results if location)


@app.get("/api/v1/platforms", tags=["Platforms"])
@app.get("/platforms", tags=["Platforms"])
def get_available_platforms(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    platforms = db.query(Platform).join(StoreListing).distinct().order_by(Platform.name).all()
    return [{"id": platform.id, "slug": platform.slug, "name": platform.name} for platform in platforms]
