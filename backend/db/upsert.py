"""Shared persistence for retailer listings and price snapshots."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, inspect, or_, select, text, update
from sqlalchemy.orm import Session, selectinload

from db.database import Base
from db.identity import source_identity, identity, pack_key
from db.models import Platform, PriceHistory, Product, StoreListing


_UNIT_ALIASES = {
    "milliliter": "ml", "milliliters": "ml", "millilitre": "ml", "millilitres": "ml",
    "liter": "l", "liters": "l", "litre": "l", "litres": "l",
    "gram": "g", "grams": "g", "kilogram": "kg", "kilograms": "kg",
    "milligram": "mg", "milligrams": "mg", "piece": "pc", "pieces": "pc",
    "pcs": "pc", "count": "pc", "unit": "pc", "units": "pc",
}
_BASE_UNITS = {
    "l": (1000, "ml"),
    "kg": (1000, "g"),
    "mg": (0.001, "g"),
}
_UNIT_WORDS = (
    r"(?:kgs?|kilograms?|gms?|grams?|g|ltr|litres?|liters?|l|ml|millilitres?|"
    r"milliliters?|pcs?|pieces?|units?|unit|u|pack|packs)"
)
_PACK_OF_WORDS = r"(?:pack|set)\s+of\s+\d+"
_QTY_EXPR = (
    rf"(?:"
    rf"\d+(?:[.,]\d+)?\s*(?:{_UNIT_WORDS})?\s*[x×]\s*\d+(?:[.,]\d+)?\s*(?:{_UNIT_WORDS})|"
    rf"\d+(?:[.,]\d+)?\s*(?:{_UNIT_WORDS})\s*[x×]\s*\d+(?:[.,]\d+)?|"
    rf"\d+(?:[.,]\d+)?\s*(?:{_UNIT_WORDS})|"
    rf"{_PACK_OF_WORDS}"
    rf")"
)
_CANONICAL_QUANTITY_PATTERN = re.compile(
    rf"(?:\s*(?::|[-–—,])\s*)?(?<!/)(?<!\d/)\b(?P<quantity>{_QTY_EXPR})\s*$",
    re.IGNORECASE,
)
_ANYWHERE_QUANTITY_PATTERN = re.compile(
    rf"(?<!/)(?<!\d/)\b(?P<quantity>{_QTY_EXPR})\b(?!/\w)(?!\s*protein\b)",
    re.IGNORECASE,
)
_CANONICAL_UNIT_ALIASES = {
    "kgs": "kg", "kilogram": "kg", "kilograms": "kg",
    "gm": "g", "gms": "g", "gram": "g", "grams": "g",
    "ltr": "l", "litre": "l", "litres": "l", "liter": "l", "liters": "l",
    "millilitre": "ml", "millilitres": "ml", "milliliter": "ml", "milliliters": "ml",
    "pc": "u", "pcs": "u", "piece": "u", "pieces": "u", "unit": "u", "units": "u",
}
_NAME_NOTES = re.compile(
    r"\s*\(\s*(?:"
    r"100%\s*atta(?:,\s*0%\s*maida)?|0%\s*maida|\d+%\s*less\s*sodium|"
    r"godhuma\s+pindi|kandi\s+pappu|jidi\s+pappu|jeedi\s+pappu|uppu|pasupu\s+podi|"
    r"miriyalu|minapa\s+pappu|senaga\s+pappu|kalcina\s+suji|karam\s+podi|"
    r"dhaniyalu\s+podi|verusenaga\s+nune|vanta\s+nune|sonamasuri\s+biyyam|"
    r"basmati\s+biyyam|sharbati\s+godhuma\s+pindi|multigrain\s+pindi|senaga\s+pindi|"
    r"kadale\s+hittu/senagapindi|ravva|tetra\s+pack|tetra\s+pak|pouch|bottle|pack|"
    r"carton|opalware|no\s+added\s+sugar|frozen|chiplets|unpolished|polished"
    r")\s*\)\s*",
    re.IGNORECASE,
)
_NAME_FILLER_WORDS = {
    # Packaging / containers
    "pouch", "bottle", "pack", "packet", "jar", "box", "tin", "carton",
    "can", "tub", "cup", "sachet", "sachets", "container", "tetra", "pak",
    "bag", "pet", "refill", "dispenser", "roll", "rolls", "spray", "polypack",
    "poly", "tray", "foil", "blister", "blisters", "casserole", "packaged",
    # Marketing / value fluff
    "fresh", "homogenised", "homogenized", "standardised", "standardized",
    "original", "classic", "super", "saver", "combo", "value", "economy",
    "special", "promo", "smart", "offer", "free", "extra", "delight", "premium",
    "daily", "easy", "pure", "natural", "regular", "trial", "instant",
    # Processing / descriptors
    "pasteurised", "pasteurized", "unpolished", "polished",
    "iodised", "iodized", "vacuum", "evaporated", "filtered", "refined",
    "double", "roasted", "chakki", "fortified",
    # Regional dual-language words
    "godhuma", "pindi", "godihittu", "uppu", "pappu", "biyyam", "nune",
    "miriyalu", "pasupu", "podi", "senaga", "minapa", "kandi", "verusenaga",
    "dhaniyalu", "ravva", "suji", "sooji", "kalcina", "karam", "bansi",
    # Prepositions / connectors
    "by", "with", "and", "in", "of", "for", "the",
}
_SIMILARITY_GENERIC_WORDS = _NAME_FILLER_WORDS | {
    "powder", "masala", "dal", "rice", "salt", "milk", "water", "juice", "tea",
    "oil", "oils", "ghee", "sugar", "atta", "flour", "cream", "noodles",
    "biscuit", "biscuits", "cookie", "cookies", "snack", "food", "product", "products",
    "dairy",
}
_FUZZY_VARIANT_WORDS = {
    "added", "almond", "barbeque", "bbq", "berry", "blueberry", "chilli", "citrus",
    "dark", "flavored", "flavoured", "garlic", "gardenia", "hazelnut", "lemon",
    "lavender", "mango", "mint", "orange", "rose", "salted", "sunflower", "tomato",
    "vanilla", "water", "women", "woman", "men", "man", "set", "combo",
    "front", "top", "unsalted", "capsules", "liquid", "powder", "mat",
}
_PLACEHOLDER_BRANDS = {"general", "amazon brand", "generic", "unbranded"}
_PACK_SIZE_IN_TITLE = re.compile(r"\d+(?:[.,]\d+)?\s*(?:kg|kgs|g|gm|gms|ml|ltr|litres?|liters?|l)\b", re.IGNORECASE)


def format_display_quantity(quantity: Any) -> str:
    """Format a pack size cleanly for storage and UI display (e.g. '500 g', '1 L', 'Pack of 2')."""
    raw = unicodedata.normalize("NFKC", str(quantity or "")).strip()
    if not raw or raw.upper() == "N/A" or "/" in raw:
        return ""
    if not re.search(r"\d", raw):
        return ""
    if re.search(r"(?i)\bprotein\b", raw):
        return ""
    raw = raw.replace("×", "x")
    raw = " ".join(raw.split())
    pack_match = re.fullmatch(r"(?:pack|set)\s+of\s+(\d+)", raw, flags=re.IGNORECASE)
    if pack_match:
        return f"Pack of {pack_match.group(1)}"

    # Handle multipliers like '200g x 2' -> '2 x 200 g'
    m_post = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([a-zA-Z]+)\s*[xX]\s*(\d+)", raw)
    if m_post:
        raw = f"{m_post.group(3)} x {m_post.group(1)} {m_post.group(2)}"
    m_pre = re.fullmatch(r"(\d+)\s*[xX]\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]+)", raw)
    if m_pre:
        raw = f"{m_pre.group(1)} x {m_pre.group(2)} {m_pre.group(3)}"

    raw = re.sub(r"(?<=\d)\s*(?:kgs?|kilograms?)\b", " kg", raw, flags=re.IGNORECASE)
    raw = re.sub(r"(?<=\d)\s*(?:gms?|grams?|g)\b", " g", raw, flags=re.IGNORECASE)
    raw = re.sub(r"(?<=\d)\s*(?:ltr|litres?|liters?|l)\b", " L", raw, flags=re.IGNORECASE)
    raw = re.sub(r"(?<=\d)\s*(?:millilitres?|milliliters?|ml)\b", " ml", raw, flags=re.IGNORECASE)
    raw = re.sub(r"(?<=\d)\s*(?:pieces?|pcs)\b", " pcs", raw, flags=re.IGNORECASE)
    raw = re.sub(r"(?<=\d)\s*(?:piece|pc)\b", " pc", raw, flags=re.IGNORECASE)
    raw = re.sub(r"(?<=\d)\s*(?:units?)\b", " units", raw, flags=re.IGNORECASE)
    raw = re.sub(r"(?<=\d)\s*(?:pack|packs)\b", " pack", raw, flags=re.IGNORECASE)
    return " ".join(raw.split())


def _url_quantity(url: str | None) -> str:
    """Extract and normalize quantity from store product URLs (e.g. BigBasket, JioMart)."""
    if not url:
        return ""
    # BigBasket dotless 3-digit: e.g. 225-l -> 2.25 L, 125-l -> 1.25 L, 455-kg -> 4.55 kg
    m_dotless = re.search(r"[-/]([1-9])(\d{2})-(l|kg)(?:/|-|$)", url, re.IGNORECASE)
    if m_dotless:
        val = f"{m_dotless.group(1)}.{m_dotless.group(2)} {m_dotless.group(3)}"
        return format_display_quantity(val)
    match = re.search(
        r"(?:^|[-/_])(\d+(?:[.-]\d+)?-(?:kg|kgs|g|gm|gms|l|ltr|ml|pc|pcs|pack)|pack-of-\d+)(?:[-/_]|$)",
        url,
        re.IGNORECASE,
    )
    if not match:
        return ""
    raw = match.group(1).replace("-", " ")
    raw = re.sub(r"(\d)\s*\.\s*(\d)", r"\1.\2", raw)
    return format_display_quantity(raw)


def _extract_name_quantity(name: str, quantity: Any = "") -> tuple[str, str]:
    """Split a pack size from a title when the quantity field is empty."""
    title = unicodedata.normalize("NFKC", str(name or "")).strip()
    title = re.sub(r"(?i)(?<=\s)[li](?=\s*(?:kg|g|ml|l|ltr)\b)", "1", title)
    pack = format_display_quantity(quantity)

    # 1. Check parenthesized quantity anywhere in title
    paren_matches = list(re.finditer(r"\(([^)]+)\)", title))
    for pm in reversed(paren_matches):
        inner = pm.group(1).strip()
        q_search = _ANYWHERE_QUANTITY_PATTERN.search(inner)
        if q_search:
            candidate = format_display_quantity(q_search.group("quantity"))
            if candidate:
                if not pack:
                    pack = candidate
                remainder = inner[:q_search.start()] + " " + inner[q_search.end():]
                remainder = re.sub(r"^[,\s–—:-]+|[,\s–—:-]+$", "", remainder).strip()
                if remainder:
                    title = title[:pm.start()] + f"({remainder})" + title[pm.end():]
                else:
                    title = title[:pm.start()] + " " + title[pm.end():]
                break

    title = _NAME_NOTES.sub(" ", title).strip()
    title = re.sub(r"\(\s*\)", " ", title)

    # 2. Check canonical trailing quantity
    m_trail = _CANONICAL_QUANTITY_PATTERN.search(title)
    if m_trail:
        candidate = format_display_quantity(m_trail.group("quantity"))
        if candidate:
            if not pack:
                pack = candidate
            title = title[:m_trail.start()].rstrip(" :,-–—")

    # 3. Check anywhere quantity (ignoring /price or protein)
    if not pack:
        m_any = _ANYWHERE_QUANTITY_PATTERN.search(title)
        if m_any:
            candidate = format_display_quantity(m_any.group("quantity"))
            if candidate:
                pack = candidate
                title = title[:m_any.start()] + " " + title[m_any.end():]

    return " ".join(title.split()).strip(" :,-–—"), pack


def _canonical_quantity(quantity: Any) -> str:
    pack = pack_key(quantity)
    if pack:
        count, amount, unit = pack
        size = f"{format(amount.normalize(), 'f')}{unit}"
        return f"{count}x{size}" if count != 1 else size
    value = unicodedata.normalize("NFKC", str(quantity or "")).casefold().strip()
    if not value or value == "n/a":
        return ""
    value = value.replace("×", "x")
    pack_match = re.fullmatch(r"(?:pack|set)\s+of\s+(\d+)", value, flags=re.IGNORECASE)
    if pack_match:
        return f"packof{pack_match.group(1)}"
    m_mul = re.fullmatch(r"(\d+)\s*[xX]\s*(\d+(?:\.\d+)?)\s*([a-z]+)", value)
    if m_mul:
        unit = _CANONICAL_UNIT_ALIASES.get(m_mul.group(3), m_mul.group(3))
        return f"{m_mul.group(1)}x{m_mul.group(2)}{unit}"
    value = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", value)
    value = re.sub(r"\b([a-z]+)\b", lambda m: _CANONICAL_UNIT_ALIASES.get(m.group(1), m.group(1)), value)
    value = re.sub(r"\s*([x./-])\s*", r"\1", value)
    value = re.sub(r"(?<=\d)-(?=[a-z])", "", value)
    value = re.sub(r"\s+", "", value)
    value = re.sub(r"(\d+(?:\.\d+)?)(kg|ml|l|g|u)\b", r"\1\2", value)
    value = re.sub(r"^1000g$", "1kg", value)
    value = re.sub(r"^1000ml$", "1l", value)
    return value


def _canonical_name(name: Any) -> str:
    value = unicodedata.normalize("NFKC", str(name or "")).casefold()
    value = _NAME_NOTES.sub(" ", value)
    value = _CANONICAL_QUANTITY_PATTERN.sub(" ", value)
    value = re.sub(r"&", " and ", value)
    value = re.sub(r"[/\\|:;,\-–—.]", " ", value)
    tokens = re.findall(r"[a-z0-9]+", value)
    cleaned = []
    prev = None
    for tok in tokens:
        if tok in _NAME_FILLER_WORDS:
            continue
        if tok == prev:
            continue
        cleaned.append(tok)
        prev = tok
    return " ".join(cleaned)


def canonical_product_key(name: str, quantity: str) -> tuple[str, str]:
    """Return a stable matching key from product name and pack size."""
    clean_name, clean_quantity = _extract_name_quantity(name, quantity)
    return _canonical_name(clean_name), _canonical_quantity(clean_quantity)


def _brand_anchor(name: str, brand: Any = None) -> str:
    brand_tokens = _canonical_name(brand).split()
    if " ".join(brand_tokens) in _PLACEHOLDER_BRANDS:
        brand_tokens = []
    name_tokens = _canonical_name(name).split()
    return brand_tokens[0] if brand_tokens else (name_tokens[0] if name_tokens else "")


def _product_similarity(left_name: str, left_brand: Any, right_name: str, right_brand: Any,
                        *, quantity_known: bool = False,
                        left_price: float | None = None, right_price: float | None = None,
                        left_platform: str | None = None, right_platform: str | None = None) -> float:
    if _brand_anchor(left_name, left_brand) != _brand_anchor(right_name, right_brand):
        return 0.0
    if not quantity_known and (_PACK_SIZE_IN_TITLE.search(left_name) or _PACK_SIZE_IN_TITLE.search(right_name)):
        return 0.0
    if len(_PACK_SIZE_IN_TITLE.findall(left_name)) > 1 or len(_PACK_SIZE_IN_TITLE.findall(right_name)) > 1:
        return 0.0

    # -------------------------------------------------------------------
    # Block false cross-store merges when quantity is unknown and
    # the prices diverge (> 2.0x). A 50 g pouch and a 1 kg bag
    # from different stores can share a name yet differ in size.
    # -------------------------------------------------------------------
    if not quantity_known and left_price and right_price:
        ratio = max(left_price, right_price) / min(left_price, right_price)
        if ratio > 2.0:
            return 0.0

    left = set(_canonical_name(left_name).split())
    right = set(_canonical_name(right_name).split())
    for brand in (left_brand, right_brand):
        brand_tokens = _canonical_name(brand).split()
        if " ".join(brand_tokens) not in _PLACEHOLDER_BRANDS:
            left.difference_update(brand_tokens)
            right.difference_update(brand_tokens)
    left.difference_update(_SIMILARITY_GENERIC_WORDS)
    right.difference_update(_SIMILARITY_GENERIC_WORDS)
    if not left or not right:
        return 0.0
    if min(len(left), len(right)) < 2:
        return 0.0
    intersection = len(left & right)
    if (left ^ right) & _FUZZY_VARIANT_WORDS:
        return 0.0
    jaccard = intersection / len(left | right)
    return jaccard


def normalize_product_name(value: Any) -> str:
    """Case and punctuation-insensitive name key used for product matching."""
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    normalized = normalized.replace("'", "").replace("’", "")
    return " ".join("".join(char if char.isalnum() else " " for char in normalized).split())


def normalize_quantity(value: Any) -> str:
    """Normalize common pack-size spelling differences, e.g. 500 ML -> 500ml."""
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold().strip()
    normalized = normalized.replace("×", "x")
    normalized = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", normalized)
    normalized = re.sub(r"\b([a-z]+)\b", lambda m: _UNIT_ALIASES.get(m.group(1), m.group(1)), normalized)
    def canonical_number(match: re.Match[str]) -> str:
        try:
            number = Decimal(match.group(0)).normalize()
            return format(number, "f")
        except InvalidOperation:
            return match.group(0)

    normalized = re.sub(r"\d+(?:\.\d+)?", canonical_number, normalized)
    normalized = re.sub(r"\s*([x./-])\s*", r"\1", normalized)
    normalized = re.sub(r"(?<=\d)-(?=[a-z])", "", normalized)
    normalized = re.sub(r"\s+", "", normalized)

    def canonical_unit(match: re.Match[str]) -> str:
        amount = Decimal(match.group(1))
        unit = match.group(2)
        factor, base_unit = _BASE_UNITS.get(unit, (1, unit))
        result = amount * Decimal(str(factor))
        return f"{format(result.normalize(), 'f')}{base_unit}"

    normalized = re.sub(r"(\d+(?:\.\d+)?)(kg|mg|ml|l|g|pc)\b", canonical_unit, normalized)
    return normalized


def _quantity_label(product: Product) -> str:
    if product.quantity:
        return product.quantity
    if product.base_quantity is not None:
        amount = format(product.base_quantity, "f").rstrip("0").rstrip(".")
        return f"{amount} {product.base_unit or ''}".strip()
    return ""


def ensure_upsert_schema(db: Session) -> None:
    """Add the small set of fields needed by shared upserts to older databases."""
    bind = db.get_bind()
    engine = getattr(bind, "engine", bind)
    if getattr(engine.dialect, "name", "") == "postgresql" and getattr(engine, "_dealnest_upsert_schema_ready", False):
        return
    Base.metadata.create_all(bind=bind)
    inspector = inspect(bind)
    additions = {
        "canonical_products": {
            "quantity": "VARCHAR(100)",
            "image_url": "TEXT",
        },
        "store_listings": {
            "identity_key": "VARCHAR(64)",
            "source_brand": "VARCHAR(100)",
            "source_quantity": "VARCHAR(100)",
            "store_id": "VARCHAR(100)",
            "location_verified": "BOOLEAN",
            "source_platform": "VARCHAR(100)",
            "source_type": "VARCHAR(32)",
            "observed_at": "TIMESTAMP",
            "imported_at": "TIMESTAMP",
            "data_status": "VARCHAR(32)",
        },
        "price_history": {
            "location": "VARCHAR(100)",
            "store_id": "VARCHAR(100)",
            "product_id": "INTEGER REFERENCES canonical_products(id)",
            "platform_id": "INTEGER REFERENCES platforms(id)",
            "source_platform": "VARCHAR(100)",
            "source_type": "VARCHAR(32)",
            "observed_at": "TIMESTAMP",
            "imported_at": "TIMESTAMP",
            "data_status": "VARCHAR(32)",
            "is_synthetic": "BOOLEAN DEFAULT FALSE",
        },
    }
    statements = []
    for table_name, columns in additions.items():
        existing = {column["name"] for column in inspector.get_columns(table_name)}
        for column_name, column_type in columns.items():
            if column_name not in existing:
                statements.append(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")
    try:
        for statement in statements:
            db.execute(text(statement))
        db.execute(
            update(PriceHistory)
            .where(or_(PriceHistory.product_id.is_(None), PriceHistory.platform_id.is_(None)))
            .values(
                product_id=select(StoreListing.canonical_product_id)
                .where(StoreListing.id == PriceHistory.store_listing_id)
                .scalar_subquery(),
                platform_id=select(StoreListing.platform_id)
                .where(StoreListing.id == PriceHistory.store_listing_id)
                .scalar_subquery(),
            )
            .execution_options(synchronize_session=False)
        )
        # Safely backfill legacy records without inventing observed_at.
        db.execute(
            update(StoreListing)
            .where(StoreListing.source_platform.is_(None))
            .values(
                source_platform=select(Platform.slug)
                .where(Platform.id == StoreListing.platform_id)
                .scalar_subquery(),
            )
            .execution_options(synchronize_session=False)
        )
        db.execute(
            update(StoreListing)
            .where(StoreListing.source_type.is_(None))
            .values(source_type="UNKNOWN")
            .execution_options(synchronize_session=False)
        )
        db.execute(
            update(StoreListing)
            .where(StoreListing.data_status.is_(None))
            .values(data_status="HISTORICAL")
            .execution_options(synchronize_session=False)
        )
        db.execute(
            update(StoreListing)
            .where(StoreListing.imported_at.is_(None))
            .values(imported_at=func.coalesce(StoreListing.last_updated, func.current_timestamp()))
            .execution_options(synchronize_session=False)
        )
        db.execute(
            update(PriceHistory)
            .where(PriceHistory.source_platform.is_(None))
            .values(
                source_platform=select(Platform.slug)
                .where(Platform.id == PriceHistory.platform_id)
                .scalar_subquery(),
            )
            .execution_options(synchronize_session=False)
        )
        db.execute(
            update(PriceHistory)
            .where(PriceHistory.source_type.is_(None))
            .values(source_type="UNKNOWN")
            .execution_options(synchronize_session=False)
        )
        db.execute(
            update(PriceHistory)
            .where(PriceHistory.data_status.is_(None))
            .values(data_status="HISTORICAL")
            .execution_options(synchronize_session=False)
        )
        db.execute(
            update(PriceHistory)
            .where(PriceHistory.imported_at.is_(None))
            .values(imported_at=func.coalesce(PriceHistory.recorded_at, func.current_timestamp()))
            .execution_options(synchronize_session=False)
        )
        db.execute(
            update(PriceHistory)
            .where(PriceHistory.is_synthetic.is_(None))
            .values(is_synthetic=False)
            .execution_options(synchronize_session=False)
        )
        db.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_price_history_store_listing_id "
                "ON price_history (store_listing_id, recorded_at DESC, id DESC)"
            )
        )
        db.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_store_listings_platform_uid "
                "ON store_listings (platform_id, platform_uid)"
            )
        )
        db.execute(text("CREATE INDEX IF NOT EXISTS ix_live_source_identity ON store_listings(identity_key) "
                        "WHERE data_status='LIVE' AND identity_key<>''"))
        db.execute(text("CREATE INDEX IF NOT EXISTS ix_unindexed_live_listings ON store_listings(id) "
                        "WHERE data_status='LIVE' AND identity_key IS NULL"))
        db.commit()
        if getattr(engine.dialect, "name", "") == "postgresql":
            engine._dealnest_upsert_schema_ready = True
    except Exception:
        db.rollback()
        raise


def _as_price(value: Any, *, required: bool) -> float | None:
    if value is None or value == "":
        if required:
            raise ValueError("Each item must include a price")
        return None
    try:
        price = round(float(value), 2)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid price: {value!r}") from exc
    if price < 0:
        raise ValueError("Prices cannot be negative")
    return price


def _platform_for(db: Session, slug: str, name: str) -> Platform:
    name = name.strip()
    if not name:
        raise ValueError("platform_name cannot be empty")
    normalized_slug = normalize_product_name(slug).replace(" ", "-")
    if not normalized_slug:
        raise ValueError("platform_slug cannot be empty")
    platform = db.query(Platform).filter(
        or_(func.lower(Platform.slug) == normalized_slug, func.lower(Platform.name) == name.casefold())
    ).first()
    if platform is None:
        platform = Platform(name=name[:50], slug=normalized_slug[:100])
        db.add(platform)
        db.flush()
    elif platform.slug != normalized_slug:
        platform.slug = normalized_slug[:100]
    return platform


_VALID_SOURCE_TYPES = {"LIVE", "CSV_IMPORT", "STATIC_SEED", "AUTHORIZED_API"}
_VALID_DATA_STATUSES = {"LIVE", "HISTORICAL", "UNAVAILABLE"}


def _parse_observed_at(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, str):
        try:
            return _parse_observed_at(datetime.fromisoformat(value.strip().replace("Z", "+00:00")))
        except ValueError:
            return None
    return None


def expire_stale_listings(
    db: Session,
    platform_slug: str,
    location: str | None = None,
    *,
    active_uids: set[str] | None = None,
    max_age_seconds: int = 86400,
) -> int:
    """Mark stale, off-location, or unrefreshed LIVE listings as HISTORICAL."""
    normalized_slug = normalize_product_name(platform_slug).replace(" ", "-")
    platform = db.query(Platform).filter(func.lower(Platform.slug) == normalized_slug).first()
    if platform is None:
        return 0

    cutoff = datetime.utcnow() - timedelta(seconds=max_age_seconds)
    rows = (
        db.query(StoreListing)
        .filter(
            StoreListing.platform_id == platform.id,
            StoreListing.data_status == "LIVE",
        )
        .all()
    )
    expired = 0
    for listing in rows:
        is_wrong_location = bool(location and listing.location != location)
        is_expired_age = listing.observed_at is None or listing.observed_at < cutoff
        is_missing_from_full_sync = active_uids is not None and listing.platform_uid not in active_uids
        if is_wrong_location or is_expired_age or is_missing_from_full_sync:
            listing.data_status = "HISTORICAL"
            expired += 1
    if expired:
        db.commit()
    return expired


def upsert_platform_items(
    db: Session,
    platform_slug: str,
    platform_name: str,
    location: str,
    items: list[dict],
    *,
    source_type: str = "LIVE",
    observed_at: datetime | None = None,
    data_status: str | None = None,
) -> dict:
    """Upsert shared products, platform listings, and changed-price history.

    ``created`` and ``updated`` count store listings. ``price_changes`` counts
    history snapshots written, including the initial snapshot for a new pair.
    The function commits once after processing the supplied batch.
    """
    if not isinstance(items, list):
        raise TypeError("items must be a list of dictionaries")
    if not isinstance(platform_name, str):
        raise TypeError("platform_name must be a string")
    if not isinstance(platform_slug, str):
        raise TypeError("platform_slug must be a string")
    if source_type not in _VALID_SOURCE_TYPES:
        raise ValueError(f"Invalid source_type: {source_type!r}")
    batch_observed_at = _parse_observed_at(observed_at)
    effective_status = data_status or ("LIVE" if source_type in {"LIVE", "AUTHORIZED_API"} else "HISTORICAL")
    if effective_status not in _VALID_DATA_STATUSES:
        raise ValueError(f"Invalid data_status: {effective_status!r}")

    try:
        ensure_upsert_schema(db)
        is_postgres = getattr(db.get_bind().dialect, "name", "") == "postgresql"
        if is_postgres:
            db.execute(text("SELECT pg_advisory_xact_lock(74638201)"))
        platform = _platform_for(db, platform_slug, platform_name)
        products = (
            db.query(Product)
            .options(selectinload(Product.listings))
            .order_by(Product.id)
            .all()
        )
        platform_listings = (
            db.query(StoreListing)
            .filter(StoreListing.platform_id == platform.id)
            .order_by(StoreListing.id)
            .all()
        )
        listings_by_uid_exact: dict[tuple[str, str | None, str | None], StoreListing] = {}
        listings_by_uid_any: dict[str, StoreListing] = {}
        listings_by_product: dict[tuple[int, str | None, str | None], StoreListing] = {}
        listings_by_product_obj: dict[tuple[int, str | None, str | None], StoreListing] = {}
        unkeyed_listings = {}
        listing_obj_by_id: dict[int, StoreListing] = {}
        for existing_listing in platform_listings:
            listing_obj_by_id[existing_listing.id] = existing_listing
            if existing_listing.platform_uid.startswith("product-"):
                evidence = (existing_listing.raw_title, existing_listing.source_brand, existing_listing.source_quantity,
                            existing_listing.location, existing_listing.store_id)
                unkeyed_listings.setdefault(evidence, existing_listing)
            if existing_listing.platform_uid:
                listings_by_uid_exact.setdefault(
                    (existing_listing.platform_uid, existing_listing.location, existing_listing.store_id),
                    existing_listing,
                )
                listings_by_uid_any.setdefault(existing_listing.platform_uid, existing_listing)
            if existing_listing.canonical_product_id is not None:
                listings_by_product.setdefault(
                    (existing_listing.canonical_product_id, existing_listing.location, existing_listing.store_id),
                    existing_listing,
                )

        # Preload non-synthetic PriceHistory once per batch instead of 3 SQL queries per item.
        latest_price_by_listing: dict[int, float] = {}
        history_prices_by_listing: dict[int, set[float]] = {}
        if listing_obj_by_id:
            history_rows = (
                db.query(PriceHistory.store_listing_id, PriceHistory.selling_price)
                .filter(
                    PriceHistory.store_listing_id.in_(listing_obj_by_id.keys()),
                    PriceHistory.is_synthetic.is_(False),
                )
                .order_by(
                    PriceHistory.store_listing_id,
                    PriceHistory.recorded_at.desc(),
                    PriceHistory.id.desc(),
                )
                .all()
            )
            for lid, selling_price in history_rows:
                listing_ref = listing_obj_by_id.get(lid)
                if listing_ref is None:
                    continue
                lkey = id(listing_ref)
                raw_price = float(selling_price)
                if lkey not in latest_price_by_listing:
                    latest_price_by_listing[lkey] = round(raw_price, 2)
                history_prices_by_listing.setdefault(lkey, set()).add(raw_price)

        product_by_key = {}
        for existing_product in products:
            keys = {row.identity_key if row.identity_key is not None else identity(row)[0]
                    for row in existing_product.listings}
            if len(keys) == 1:
                key = keys.pop()
                if key:
                    product_by_key.setdefault(key, existing_product)

        created_listings: list[StoreListing] = []
        stats = {"processed": 0, "created": 0, "updated": 0, "price_changes": 0, "skipped_stale": 0}
        for item in items:
            if not isinstance(item, dict):
                raise TypeError("each item must be a dictionary")
            name = str(item.get("name") or "").strip()
            clean_title, quantity = _extract_name_quantity(name, item.get("quantity") or "")
            if not normalize_product_name(name):
                raise ValueError("Each item must include a non-empty name")

            price = _as_price(item.get("price"), required=True)
            mrp = _as_price(item.get("mrp"), required=False)
            previous_price = _as_price(item.get("previous_price"), required=False)
            image_url = str(item.get("image_url") or "").strip() or None
            brand_value = str(item.get("brand") or "").strip()
            if _canonical_name(brand_value) in _PLACEHOLDER_BRANDS:
                brand_value = ""
            external_id = str(item.get("external_id") or "").strip() or None
            item_url = str(item.get("url") or "").strip()
            in_stock = bool(item.get("in_stock", True))
            item_store_id = str(item["store_id"]) if item.get("store_id") is not None else None
            source_quantity = str(item.get("quantity") or quantity or "").strip()[:100] or None
            key, _ = source_identity(name[:500], brand_value[:100], source_quantity)
            product = product_by_key.get(key)
            # An uncertain SKU can keep its own row on repeat imports.
            evidence = (name[:500], brand_value[:100] or None, source_quantity, location, item_store_id)
            listing = listings_by_uid_exact.get((external_id, location, item_store_id))
            if external_id and listing is None:
                old = listings_by_uid_any.get(external_id)
                if old and (is_postgres or old.store_id is None or old.location in {None, "", "GUDIMALKAPUR"}):
                    listing = old
            if not external_id:
                listing = unkeyed_listings.get(evidence)
            if product is None and listing and listing.product:
                same_source = (listing.raw_title, listing.source_brand, listing.source_quantity) == evidence[:3]
                if same_source and (not key or len(listing.product.listings) == 1):
                    product = listing.product
            if product is None:
                product = Product(
                    name=(clean_title or name)[:255],
                    quantity=quantity or None,
                    brand=brand_value[:100] or None,
                    category=(str(item.get("category") or "").strip()[:100] or None),
                    image_url=image_url,
                )
                db.add(product)
                if key:
                    product_by_key[key] = product
            else:
                if not product.quantity and quantity:
                    product.quantity = quantity
                if not product.image_url and image_url:
                    product.image_url = image_url
            if product.brand and _canonical_name(product.brand) in _PLACEHOLDER_BRANDS:
                product.brand = None
            if not product.brand and brand_value:
                product.brand = brand_value[:100] or None
            if not product.category and item.get("category"):
                product.category = str(item["category"]).strip()[:100] or None

            if not external_id and listing is None:
                listing = listings_by_product_obj.get((id(product), location, item_store_id))
                if listing is None and product.id is not None:
                    listing = listings_by_product.get((product.id, location, item_store_id))

            now = datetime.utcnow()
            item_observed_at = _parse_observed_at(item.get("observed_at")) or batch_observed_at
            # Persistence time is not evidence of when the retailer was fetched.
            effective_observed_at = item_observed_at

            if listing is None:
                if not external_id and product.id is None:
                    db.flush()
                uid_value = external_id or f"product-{product.id}"
                listing = StoreListing(
                    **({"canonical_product_id": product.id} if product.id is not None else {"product": product}),
                    platform_id=platform.id,
                    platform_uid=uid_value,
                    raw_title=name[:500],
                    url=item_url,
                    image_url=image_url,
                    current_mrp=mrp,
                    current_selling_price=price,
                    in_stock=in_stock,
                    location=location,
                    store_id=item_store_id,
                    last_updated=effective_observed_at,
                    source_platform=platform.slug,
                    source_type=source_type,
                    observed_at=effective_observed_at,
                    imported_at=now,
                    data_status=effective_status,
                )
                db.add(listing)
                created_listings.append(listing)
                listings_by_uid_exact[(uid_value, location, item_store_id)] = listing
                listings_by_uid_any.setdefault(uid_value, listing)
                listings_by_product_obj[(id(product), location, item_store_id)] = listing
                if product.id is not None:
                    listings_by_product[(product.id, location, item_store_id)] = listing
                stats["created"] += 1
            else:
                existing_is_live = (
                    listing.data_status == "LIVE"
                    or listing.source_type in {"LIVE", "AUTHORIZED_API"}
                )
                incoming_is_live = (
                    source_type in {"LIVE", "AUTHORIZED_API"}
                    and effective_status == "LIVE"
                )
                stale_overwrite = False
                if existing_is_live and not incoming_is_live:
                    if effective_observed_at is None or (
                        listing.observed_at is not None and effective_observed_at <= listing.observed_at
                    ):
                        stale_overwrite = True
                elif not incoming_is_live and listing.observed_at is not None:
                    if effective_observed_at is None or effective_observed_at < listing.observed_at:
                        stale_overwrite = True
                elif incoming_is_live and listing.observed_at is not None:
                    if effective_observed_at is None or effective_observed_at < listing.observed_at:
                        stale_overwrite = True

                if stale_overwrite:
                    if effective_observed_at is not None:
                        hist_product = listing.product or product
                        db.add(PriceHistory(
                            **({"store_listing_id": listing.id} if listing.id is not None else {"listing": listing}),
                            **({"product_id": hist_product.id} if hist_product.id is not None else {"product": hist_product}),
                            platform_id=platform.id,
                            selling_price=price,
                            mrp=mrp,
                            in_stock=in_stock,
                            recorded_at=effective_observed_at,
                            source_platform=platform.slug,
                            source_type=source_type,
                            observed_at=effective_observed_at,
                            imported_at=now,
                            data_status="HISTORICAL",
                            is_synthetic=False,
                            location=location,
                            store_id=str(item["store_id"]) if item.get("store_id") is not None else None,
                        ))
                        history_prices_by_listing.setdefault(id(listing), set()).add(price)
                        stats["price_changes"] += 1
                    stats["skipped_stale"] += 1
                    stats["processed"] += 1
                    continue

                old_product = listing.product
                if product.id is not None:
                    listing.canonical_product_id = product.id
                else:
                    listing.product = product
                listing.raw_title = name[:500]
                listing.url = item_url
                listing.image_url = image_url or listing.image_url
                listing.current_mrp = mrp
                listing.current_selling_price = price
                listing.in_stock = in_stock
                listing.location = location
                listing.source_platform = platform.slug
                listing.source_type = source_type
                listing.observed_at = effective_observed_at
                listing.imported_at = now
                listing.data_status = effective_status
                if effective_observed_at is not None:
                    listing.last_updated = effective_observed_at
                stats["updated"] += 1
                if old_product is not product and listing.id is not None:
                    if product.id is None:
                        db.flush()
                    db.query(PriceHistory).filter(
                        PriceHistory.store_listing_id == listing.id
                    ).update({PriceHistory.product_id: product.id,
                              PriceHistory.platform_id: platform.id},
                             synchronize_session=False)

            if not external_id:
                unkeyed_listings[evidence] = listing
            listing.identity_key = key or ""
            listing.source_brand = brand_value[:100] or None
            listing.source_quantity = source_quantity
            listing.store_id = item_store_id
            listing.location_verified = item.get("location_verified") is True
            if listing.platform_uid:
                listings_by_uid_exact[(listing.platform_uid, listing.location, listing.store_id)] = listing
                listings_by_uid_any.setdefault(listing.platform_uid, listing)
            listings_by_product_obj[(id(product), listing.location, listing.store_id)] = listing
            if listing.canonical_product_id is not None:
                listings_by_product[(listing.canonical_product_id, listing.location, listing.store_id)] = listing

            lkey = id(listing)
            latest_price = latest_price_by_listing.get(lkey)
            has_older_different = any(p != price for p in history_prices_by_listing.get(lkey, ()))
            listing_ref_kwargs = {"store_listing_id": listing.id} if listing.id is not None else {"listing": listing}
            product_ref_kwargs = {"product_id": product.id} if product.id is not None else {"product": product}

            history_recorded_at = effective_observed_at or now
            if (
                previous_price is not None
                and previous_price > 0
                and previous_price != price
                and not has_older_different
            ):
                db.add(PriceHistory(
                    **listing_ref_kwargs,
                    **product_ref_kwargs,
                    platform_id=platform.id,
                    selling_price=previous_price,
                    mrp=mrp,
                    in_stock=in_stock,
                    recorded_at=history_recorded_at - timedelta(hours=24),
                    source_platform=platform.slug,
                    source_type="STATIC_SEED",
                    observed_at=None,
                    imported_at=now,
                    data_status="HISTORICAL",
                    is_synthetic=True,
                    location=location,
                    store_id=str(item["store_id"]) if item.get("store_id") is not None else None,
                ))
                db.add(PriceHistory(
                    **listing_ref_kwargs,
                    **product_ref_kwargs,
                    platform_id=platform.id,
                    selling_price=price,
                    mrp=mrp,
                    in_stock=in_stock,
                    recorded_at=history_recorded_at,
                    source_platform=platform.slug,
                    source_type=source_type,
                    observed_at=effective_observed_at,
                    imported_at=now,
                    data_status=effective_status,
                    is_synthetic=False,
                    location=location,
                    store_id=str(item["store_id"]) if item.get("store_id") is not None else None,
                ))
                latest_price_by_listing[lkey] = price
                history_prices_by_listing.setdefault(lkey, set()).add(price)
                stats["price_changes"] += 2
            elif latest_price is None or latest_price != price:
                db.add(PriceHistory(
                    **listing_ref_kwargs,
                    **product_ref_kwargs,
                    platform_id=platform.id,
                    selling_price=price,
                    mrp=mrp,
                    in_stock=in_stock,
                    recorded_at=history_recorded_at,
                    source_platform=platform.slug,
                    source_type=source_type,
                    observed_at=effective_observed_at,
                    imported_at=now,
                    data_status=effective_status,
                    is_synthetic=False,
                    location=location,
                    store_id=str(item["store_id"]) if item.get("store_id") is not None else None,
                ))
                latest_price_by_listing[lkey] = price
                history_prices_by_listing.setdefault(lkey, set()).add(price)
                stats["price_changes"] += 1
            stats["processed"] += 1

        db.commit()
        return stats
    except Exception:
        db.rollback()
        raise
