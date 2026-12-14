import React, { memo, useState } from "react";
import { ArrowUpRight, Check, History, Plus } from "lucide-react";
import { dateLabel, money, STORES, storeOffers } from "./catalog.js";
import { offerPresentation } from "./priceIntegrity.js";

export function ProductImage({ product }) {
  const [failedUrl, setFailedUrl] = useState(null);
  const url = product.image_url;
  if (!url || url === failedUrl) return null;
  return <img className="product-thumbnail" src={url} width={112} height={112} alt=""
    loading="lazy" decoding="async" onError={() => setFailedUrl(url)} />;
}

export function StoreMark({ store }) {
  return <span aria-hidden="true" className={"store-mark mark-" + store.slug}>{store.mark}</span>;
}

export function StorePrice({ offer, selling, quantity = 1, linked = false }) {
  const current = Number(offer.current_price);
  const hasPrice = offer.in_stock !== false && Number.isFinite(current) && current > 0;
  const previous = Number(offer.previous_price);
  const mrp = Number(offer.mrp);
  const hasPrevious = Number.isFinite(previous) && previous > current;
  const reference = hasPrevious ? previous : mrp;
  const showReference = hasPrice && Number.isFinite(reference) && reference > current;
  const discount = hasPrice && offer.comparison_eligible && mrp > current && offer.discount_percent > 0;
  return <span className="store-price">
    <span className="price-pair">
      <span className="selling-price">{selling}</span>
      {showReference && <del title={hasPrevious ? "Previous selling price" : "MRP"}>
        {money(Math.round(reference * 100) * quantity / 100)}
      </del>}
      {linked && <ArrowUpRight size={11} aria-hidden="true" />}
    </span>
    {discount && <span className="discount">{offer.discount_percent}% off MRP</span>}
  </span>;
}

function Offer({ offer, duplicate }) {
  const display = offerPresentation(offer);
  const selling = offer.in_stock === false ? "–" : display.price;
  const availability = offer.in_stock === true ? "In stock" : offer.in_stock === false ? "Out of stock" : "Stock unknown";
  const label = offer.is_stale || offer.data_status !== "LIVE" ? display.label : availability;
  const title = [display.price, display.label, offer.pack_size, offer.location, offer.store_id, display.warning].filter(Boolean).join(" · ");
  const body = <>
    <StorePrice offer={offer} selling={selling} linked={Boolean(offer.url)} />
    <small>{label}{duplicate && offer.store_id && " · " + offer.store_id}</small>
  </>;
  return offer.url
    ? <a className="offer" href={offer.url} target="_blank" rel="noopener noreferrer" title={title}><span className="sr-only">{offer.platform_name} </span>{body}</a>
    : <div className="offer" title={title}>{body}</div>;
}

export const ProductCard = memo(function ProductCard({ product, retailer, onShowHistory, onAdd, quantity, showLocation }) {
  return <article className="product-card">
    <div className="product-head">
      <ProductImage product={product} />
      <div className="product-info">
        {product.brand && <div className="brand">{product.brand}</div>}
        <h3>{product.name}</h3>
        <p>{[product.quantity, product.last_seen && "seen " + dateLabel(product.last_seen), showLocation && product.location].filter(Boolean).join(" · ")}</p>
      </div>
      <div className="card-actions">
        <button className="text-action" onClick={() => onShowHistory(product)}><History />Price History</button>
        <button className="cart-action" onClick={() => onAdd(product)} aria-label={"Add " + product.name + " to cart"}>
          {quantity ? <Check /> : <Plus />}{quantity ? "Cart (" + quantity + ")" : "Cart"}
        </button>
      </div>
    </div>
    <div className={"store-strip" + (retailer ? " single-store" : "")}>{(retailer ? [retailer] : STORES).map(store => {
      const offers = storeOffers(product, store.slug);
      const best = offers.some(o => o.is_lowest && o.in_stock && o.comparison_eligible);
      return <div key={store.slug} className={"store-cell" + (best ? " best" : "") + (!offers.length ? " missing" : "")}>
        <div className="store-name"><StoreMark store={store} />{store.name}</div>
        {offers.length ? offers.map(o => <Offer key={o.listing_id} offer={o} duplicate={offers.length > 1} />)
          : <div className="offer"><span className="selling-price">–</span><small>Unavailable</small></div>}
        {best && product.matched_store_count > 1 && <small className="saving">Best{product.store_savings > 0 && " · Save " + money(product.store_savings)}</small>}
      </div>;
    })}</div>
  </article>;
});
