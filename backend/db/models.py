from datetime import datetime
from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, Numeric, String, Text, Boolean
from sqlalchemy.orm import relationship, synonym
from db.database import Base


class Platform(Base):
    __tablename__ = "platforms"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(50), unique=True, nullable=False)
    # The existing database calls this field internal_code.
    slug = Column("internal_code", String(100), unique=True, nullable=False)
    # Relationships
    listings = relationship("StoreListing", back_populates="platform", cascade="all, delete-orphan")


class Product(Base):
    __tablename__ = "canonical_products"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    category = Column(String(100), nullable=True, index=True)
    brand = Column(String(100), nullable=True)
    base_quantity = Column(Numeric(12, 3), nullable=True)
    base_unit = Column(String(32), nullable=True)
    quantity = Column(String(100), nullable=True)
    image_url = Column(Text, nullable=True)

    # Relationships
    listings = relationship("StoreListing", back_populates="product")

# Backwards-compatible name for older seed scripts and callers.
CanonicalProduct = Product


class StoreListing(Base):
    __tablename__ = "store_listings"

    id = Column(Integer, primary_key=True, index=True)
    canonical_product_id = Column(Integer, ForeignKey("canonical_products.id"), nullable=True)
    product_id = synonym("canonical_product_id")
    platform_id = Column(Integer, ForeignKey("platforms.id"), nullable=False)
    platform_uid = Column(String(255), nullable=False, index=True)
    raw_title = Column(String(500), nullable=False)
    # Source-level evidence must not be inferred from a merged canonical product.
    identity_key = Column(String(64), nullable=True)
    source_brand = Column(String(100), nullable=True)
    source_quantity = Column(String(100), nullable=True)
    store_id = Column(String(100), nullable=True)
    location_verified = Column(Boolean, nullable=True)
    url = Column(Text, nullable=False)
    image_url = Column(Text, nullable=True)
    current_mrp = Column(Float, nullable=True)
    current_selling_price = Column(Float, nullable=False)
    price = synonym("current_selling_price")
    mrp = synonym("current_mrp")
    external_id = synonym("platform_uid")
    in_stock = Column(Boolean, default=True)
    
    # Map the new location column
    location = Column(String(100), default="GUDIMALKAPUR", index=True)
    last_updated = Column(DateTime, nullable=True)
    source_platform = Column(String(100), nullable=True)
    source_type = Column(String(32), nullable=True)
    observed_at = Column(DateTime, nullable=True)
    imported_at = Column(DateTime, default=datetime.utcnow, nullable=True)
    data_status = Column(String(32), nullable=True)

    # Relationships
    platform = relationship("Platform", back_populates="listings")
    product = relationship("Product", back_populates="listings")
    canonical_product = synonym("product")
    price_history = relationship("PriceHistory", back_populates="listing", cascade="all, delete-orphan")



class PriceHistory(Base):
    __tablename__ = "price_history"

    id = Column(Integer, primary_key=True, index=True)
    store_listing_id = Column(Integer, ForeignKey("store_listings.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("canonical_products.id"), nullable=True, index=True)
    platform_id = Column(Integer, ForeignKey("platforms.id"), nullable=True, index=True)
    selling_price = Column(Float, nullable=False)
    price = synonym("selling_price")
    mrp = Column(Float, nullable=True)
    in_stock = Column(Boolean, default=True)
    recorded_at = Column(DateTime, default=datetime.utcnow, index=True)
    source_platform = Column(String(100), nullable=True)
    source_type = Column(String(32), nullable=True)
    observed_at = Column(DateTime, nullable=True)
    imported_at = Column(DateTime, default=datetime.utcnow, nullable=True)
    data_status = Column(String(32), nullable=True)
    is_synthetic = Column(Boolean, default=False, nullable=False)
    location = Column(String(100), nullable=True)
    store_id = Column(String(100), nullable=True)

    # Relationships
    listing = relationship("StoreListing", back_populates="price_history")
    product = relationship("Product", foreign_keys=[product_id])
    platform = relationship("Platform", foreign_keys=[platform_id])
