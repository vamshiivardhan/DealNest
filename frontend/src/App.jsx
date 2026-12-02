import React, { useEffect, useState } from "react";

import { useDeals } from "./useDeals.js";
import { formatPrice, offerPresentation } from "./priceIntegrity.js";

const API_BASE = "http://127.0.0.1:8000/api/v1";

const CATEGORY_PILLS = [
  { key: "all", label: "All Categories" },
  { key: "Fruits & Vegetables", label: "Fruits & Vegetables" },
  { key: "Dairy, Bread & Eggs", label: "Dairy, Bread & Eggs" },
  { key: "Staples", label: "Staples" },
  { key: "Snacks", label: "Snacks" },
  { key: "Beverages", label: "Beverages" },
  { key: "Household", label: "Household" },
  { key: "Personal Care", label: "Personal Care" },
];

const STORE_COLUMNS = [
  { key: "bigbasket", label: "BigBasket", slugs: ["bigbasket", "bigbasket_pan_india"] },
  { key: "jiomart", label: "JioMart", slugs: ["jiomart"] },
  { key: "dmart", label: "DMart", slugs: ["dmart"] },
  { key: "amazon-now", label: "Amazon Now", slugs: ["amazon-now", "amazon_now"] },
  { key: "blinkit", label: "Blinkit", slugs: ["blinkit"] },
];

const dayFormat = new Intl.DateTimeFormat("en-GB", { day: "2-digit", month: "short" });
const formatDate = (value) => {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return dayFormat.format(date);
};

function belongsToStore(offer, store) {
  return store.slugs.includes((offer.platform_slug || "").toLowerCase()) ||
    (offer.platform_name || "").toLowerCase() === store.label.toLowerCase();
}

const DEFAULT_TABS = STORE_COLUMNS.map(({ key, label }) => ({ slug: key, name: label }))
  .sort((a, b) => a.name.localeCompare(b.name));

function ProductImage({ product }) {
  const fallback = (
    <div className="flex h-full w-full flex-col items-center justify-center gap-0.5 rounded-lg bg-[#f3f4f6] text-[#9ca3af]">
      <svg className="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
        <path strokeLinecap="round" strokeLinejoin="round" d="M4 7.5 12 3l8 4.5v9L12 21l-8-4.5v-9Z" />
        <path strokeLinecap="round" strokeLinejoin="round" d="m4.5 7.8 7.5 4.4 7.5-4.4M12 12.2V21" />
      </svg>
      <span className="text-[8px] font-semibold uppercase tracking-wide">No image</span>
    </div>
  );

  return (
    <div className="h-16 w-16 shrink-0 overflow-hidden rounded-xl border border-white/15 bg-white p-1.5 shadow-sm sm:h-[72px] sm:w-[72px]">
      {product.image_url ? (
        <>
          <img
            src={product.image_url}
            alt={product.name}
            loading="lazy"
            className="h-full w-full object-contain"
            onError={(event) => {
              event.currentTarget.style.display = "none";
              event.currentTarget.nextElementSibling.style.display = "flex";
            }}
          />
          <div className="hidden h-full w-full">{fallback}</div>
        </>
      ) : fallback}
    </div>
  );
}

function PriceHistoryModal({ product, onClose }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    const loadHistory = async () => {
      setLoading(true);
      setError(null);
      try {
        const response = await fetch(`${API_BASE}/products/${product.id}/history`, { signal: controller.signal, cache: "no-store" });
        if (!response.ok) throw new Error(`Server returned ${response.status}`);
        setData(await response.json());
      } catch (err) {
        if (err.name !== "AbortError") setError("Could not load price history. Please try again.");
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    };
    loadHistory();
    return () => controller.abort();
  }, [product.id]);

  useEffect(() => {
    const handleKeyDown = (event) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      <section role="dialog" aria-modal="true" aria-labelledby="history-title" className="max-h-[85vh] w-full max-w-2xl overflow-hidden rounded-2xl border border-[#2d303c] bg-[#14151b] shadow-2xl">
        <header className="flex items-start justify-between gap-4 border-b border-[#252732] px-5 py-4 sm:px-6">
          <div className="min-w-0">
            <p className="mb-1 text-[10px] font-semibold uppercase tracking-[0.16em] text-[#7c7f90]">Price History</p>
            <h2 id="history-title" className="truncate text-base font-bold text-[#f2ede4]">{data?.product_name || product.name}</h2>
            {data?.quantity && <p className="mt-1 text-xs text-[#858796]">{data.quantity}</p>}
          </div>
          <button onClick={onClose} aria-label="Close price history" className="rounded-lg p-2 text-[#858796] transition hover:bg-[#252630] hover:text-white">✕</button>
        </header>

        <div className="max-h-[calc(85vh-82px)] space-y-4 overflow-y-auto p-5 sm:p-6">
          {loading ? (
            <div className="space-y-3 animate-pulse">
              <div className="h-24 rounded-xl bg-[#20212a]" />
              <div className="h-24 rounded-xl bg-[#20212a]" />
            </div>
          ) : error ? (
            <p className="rounded-xl border border-red-900 bg-red-950/30 p-4 text-sm text-red-200">{error}</p>
          ) : !data?.platforms?.length ? (
            <p className="py-8 text-center text-sm text-[#858796]">No price history has been recorded for this product yet.</p>
          ) : (
            data.platforms.map((platform) => (
              <section key={`${platform.platform_slug}-${platform.listing_id}-${platform.data_status}-${platform.store_id}`} className="rounded-xl border border-[#292a34] bg-[#191a21] p-4">
                <div className="mb-3 flex items-center justify-between gap-3">
                  <h3 className="text-sm font-semibold text-[#e9e5dd]">{platform.platform_name}</h3>
                  <span className="text-[10px] text-[#777989]">{platform.data_status} · {platform.location} · Store {platform.store_id || "unverified"} · {platform.history.length} snapshots</span>
                </div>
                <div className="space-y-2">
                  {[...platform.history].reverse().map((point, index) => (
                    <div key={`${point.recorded_at}-${index}`} className="flex items-center justify-between border-t border-[#282932] pt-2 text-xs">
                      <time className="text-[#858796]" dateTime={point.recorded_at}>{formatDate(point.recorded_at)}</time>
                      <div className="flex items-baseline gap-2">
                        <span className="font-bold text-[#f2ede4]">₹{formatPrice(point.price)}</span>
                        {point.mrp != null && point.mrp > point.price && <span className="text-[10px] text-[#696b79] line-through">₹{formatPrice(point.mrp)}</span>}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            ))
          )}
        </div>
      </section>
    </div>
  );
}

function StoreOffer({ offer, store }) {
  const display = offerPresentation(offer);
  const strikeValue = offer.comparison_eligible && offer.mrp != null && offer.mrp > offer.current_price
    ? offer.mrp
    : (offer.previous_price != null && offer.previous_price > offer.current_price ? offer.previous_price : null);
  const tooltipText = [
    `${store.label}: ${display.price}`,
    offer.pack_size || "Pack unverified",
    offer.location || "Location unverified",
    `Store ${offer.store_id || "unverified"}`,
    display.label,
    display.warning,
  ].filter(Boolean).join(" · ");

  const cellClasses = `group flex flex-col justify-between rounded-xl border px-2.5 py-2 transition ${
    offer.is_lowest
      ? "border-emerald-500/55 bg-emerald-950/35 ring-1 ring-emerald-500/20 hover:border-emerald-400/75"
      : "border-[#262835] bg-[#181a23] hover:border-[#3e4257] hover:bg-[#1e202b]"
  }`;

  const content = (
    <>
      <div className="flex items-center justify-between gap-1">
        <span className={`truncate text-[10px] font-semibold ${offer.is_lowest ? "text-emerald-200" : "text-[#a9acb9] group-hover:text-white"}`}>
          {store.label}
        </span>
        {offer.is_lowest ? (
          <span className="shrink-0 rounded bg-emerald-400/20 px-1 py-0.5 text-[8px] font-bold uppercase tracking-wide text-emerald-300">
            Lowest
          </span>
        ) : !offer.in_stock ? (
          <span className="shrink-0 rounded bg-amber-500/15 px-1 py-0.5 text-[8px] font-semibold uppercase text-amber-300">
            OOS
          </span>
        ) : offer.url ? (
          <span className="shrink-0 text-[9px] text-[#6d7082] opacity-70 transition group-hover:text-white group-hover:opacity-100">
            ↗
          </span>
        ) : null}
      </div>

      <div className="mt-1.5 flex flex-wrap items-baseline gap-1">
        <span className={`text-[15px] font-extrabold leading-none tracking-tight ${
          !offer.in_stock
            ? "text-[#7a7d8d]"
            : offer.is_lowest
            ? "text-emerald-300"
            : "text-[#f2ede4]"
        }`}>
          {display.price}
        </span>
        {strikeValue != null && (
          <span className="text-[10px] text-[#707384] line-through">
            ₹{formatPrice(strikeValue)}
          </span>
        )}
      </div>
    </>
  );

  return offer.url ? (
    <a
      href={offer.url}
      target="_blank"
      rel="noopener noreferrer"
      title={tooltipText}
      className={cellClasses}
    >
      {content}
    </a>
  ) : (
    <div title={tooltipText} className={cellClasses}>
      {content}
    </div>
  );
}

export function ProductCard({ product, onShowHistory }) {
  const offers = Array.isArray(product.offers) ? product.offers : [];
  const bestStore = product.best_platform || product.lowest_platform;
  const storeSavings = Number(product.store_savings || 0);

  const footerAlerts = [];
  for (const offer of offers) {
    const display = offerPresentation(offer);
    if (offer.data_status !== "LIVE" || offer.is_stale) {
      footerAlerts.push(`${offer.platform_name || offer.platform_slug}: ${display.label}`);
    } else if (!offer.comparison_eligible) {
      footerAlerts.push(`${offer.platform_name || offer.platform_slug}: ${display.warning}`);
    }
  }
  const storeSummary = offers
    .map((o) => `${o.platform_name || o.platform_slug} (${o.store_id || "unverified"})`)
    .join(" · ");

  return (
    <article className="flex flex-col justify-between rounded-2xl border border-[#232530] bg-[#14151c] p-4 transition-colors hover:border-[#373a4a]">
      <div className="flex min-w-0 items-start gap-3.5">
        <ProductImage product={product} />

        <div className="flex min-w-0 flex-1 flex-col">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <h2 className="line-clamp-2 text-sm font-semibold leading-snug text-[#f4f1ea] sm:text-[15px]">
                {product.name}
              </h2>
              <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] font-medium text-[#8a8d9e]">
                <span>
                  {product.quantity ? `${product.quantity} · ` : ""}seen {formatDate(product.last_seen)}
                </span>
                {product.category_group && product.category_group !== "Other" && (
                  <span className="rounded bg-[#1e202b] px-1.5 py-0.5 text-[10px] text-[#9ea2b5]">
                    {product.category_group}
                  </span>
                )}
              </div>
            </div>

            <button
              onClick={() => onShowHistory(product)}
              className="shrink-0 rounded-lg border border-[#303342] bg-[#1a1c25] px-2.5 py-1 text-[11px] font-semibold text-[#c9cbd6] transition hover:border-[#4b5066] hover:bg-[#232531] hover:text-white"
            >
              Price History
            </button>
          </div>

          <div className="mt-2.5 flex flex-wrap items-center gap-2">
            {product.lowest_price != null ? (
              <span className="inline-flex items-center gap-1 rounded-md border border-emerald-500/35 bg-emerald-500/12 px-2 py-0.5 text-[11px] font-semibold text-emerald-300">
                Best: ₹{formatPrice(product.lowest_price)}
                {bestStore ? ` on ${bestStore}` : ""}
              </span>
            ) : (
              <span className="text-[11px] font-medium text-[#707384]">No verified comparable offers</span>
            )}
            {storeSavings > 0 && (
              <span className="inline-flex items-center rounded-md border border-emerald-500/20 bg-emerald-950/35 px-2 py-0.5 text-[10px] font-semibold text-emerald-400">
                Save ₹{formatPrice(storeSavings)} across stores
              </span>
            )}
          </div>
        </div>
      </div>

      <div className="mt-3.5 grid grid-cols-2 gap-1.5 sm:grid-cols-5">
        {STORE_COLUMNS.map((store) => {
          const matches = offers.filter(offer => belongsToStore(offer, store));
          if (!matches.length) {
            return (
              <div key={store.key} className="flex flex-col justify-between rounded-xl border border-[#1e2028] bg-[#101116] px-2.5 py-2">
                <span className="truncate text-[10px] font-medium text-[#606374]">{store.label}</span>
                <span className="mt-1.5 text-sm font-semibold text-[#474a59]">-</span>
              </div>
            );
          }
          return (
            <div key={store.key} className="flex min-w-0 flex-col gap-1">
              {matches.map(offer => <StoreOffer key={offer.listing_id} offer={offer} store={store} />)}
            </div>
          );
        })}
      </div>

      <footer
        className="mt-2.5 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-t border-[#1d1f28] pt-2 text-[10px] text-[#6d7080]"
        title={`Stores: ${storeSummary}. ${offers[0] ? offerPresentation(offers[0]).label : ""}`}
      >
        <span className="truncate">
          {product.location || "Hyderabad (500006)"} · Hover a store price for store ID &amp; verification details
        </span>
        {footerAlerts.length > 0 && (
          <span className="truncate text-amber-200/80">{footerAlerts[0]}</span>
        )}
      </footer>
    </article>
  );
}

export default function App() {
  const [platforms, setPlatforms] = useState(DEFAULT_TABS);
  const [locations, setLocations] = useState([]);
  const [selectedLocation, setSelectedLocation] = useState("Hyderabad (500006)");
  const [selectedPlatform, setSelectedPlatform] = useState("compare");
  const [selectedCategory, setSelectedCategory] = useState("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [sortOrder, setSortOrder] = useState("most_stores");
  const [historyProduct, setHistoryProduct] = useState(null);

  useEffect(() => {
    const handler = setTimeout(() => setDebouncedSearch(searchQuery), 300);
    return () => clearTimeout(handler);
  }, [searchQuery]);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      fetch(`${API_BASE}/platforms`, { signal: controller.signal, cache: "no-store" }).then((response) => response.ok ? response.json() : []),
      fetch(`${API_BASE}/locations`, { signal: controller.signal, cache: "no-store" }).then((response) => response.ok ? response.json() : []),
    ]).then(([platformData, locationData]) => {
      setPlatforms(Array.isArray(platformData) && platformData.length ? platformData : DEFAULT_TABS);
      setLocations(Array.isArray(locationData) ? locationData : []);
    }).catch((err) => {
      if (err.name !== "AbortError") console.error("Could not load DealNest filters:", err);
    });
    return () => controller.abort();
  }, []);

  const { rows: products, loading, error, retry, hasMore, loadMore } = useDeals(
    API_BASE, selectedLocation, selectedPlatform, selectedCategory, debouncedSearch, sortOrder);

  return (
    <div className="min-h-screen bg-[#0c0d11] font-sans text-[#f2ede4] antialiased selection:bg-[#2c2d38]">
      <header className="sticky top-0 z-30 border-b border-[#20222b] bg-[#111218]/95 px-4 py-3.5 backdrop-blur-md sm:px-6">
        <div className="mx-auto flex max-w-7xl flex-col justify-between gap-3 md:flex-row md:items-center">
          <div className="flex items-center gap-3">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#f2ede4] text-sm font-black text-[#0e0f12]">DN</span>
            <div>
              <h1 className="text-base font-bold tracking-tight text-[#f2ede4]">DealNest</h1>
              <p className="text-[10px] font-medium uppercase tracking-wide text-[#737688]">5-Store Live Grocery Comparison</p>
            </div>
          </div>

          <div className="relative w-full max-w-md flex-1">
            <svg className="absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#5e6070]" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="m21 21-6-6m2-5a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z" />
            </svg>
            <input
              type="search"
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
              placeholder="Search products or brands (e.g. Amul, Maggi, Salt)..."
              aria-label="Search products or brands"
              className="w-full rounded-lg border border-[#272834] bg-[#181920] py-2 pl-10 pr-4 text-xs text-[#f2ede4] placeholder-[#65687a] transition-colors focus:border-[#4d5064] focus:outline-none"
            />
          </div>

          <select
            value={selectedLocation}
            onChange={(event) => setSelectedLocation(event.target.value)}
            aria-label="Filter by location"
            className="cursor-pointer rounded-lg border border-[#272834] bg-[#181920] px-3 py-2 text-xs font-semibold uppercase tracking-wider text-[#f2ede4] focus:border-[#4d5064] focus:outline-none"
          >
            <option value="All locations">All locations</option>
            {[...new Set(["Hyderabad (500006)", ...locations])].map((location) => <option key={location} value={location}>{location}</option>)}
          </select>
        </div>

        <div className="mx-auto mt-3 flex max-w-7xl flex-wrap items-center gap-1.5 border-t border-[#1b1c24] pt-3">
          {[
            { slug: "compare", name: "Compare" }, { slug: "five", name: "5 Stores" },
            { slug: "all", name: "All Platforms" }, ...platforms,
          ].map(tab => (
            <button key={tab.slug} onClick={() => setSelectedPlatform(tab.slug)}
              aria-pressed={selectedPlatform === tab.slug}
              className={`rounded-md border px-2.5 py-1.5 text-xs font-semibold transition-colors ${
                selectedPlatform === tab.slug
                  ? "border-emerald-500/45 bg-emerald-950/50 text-emerald-300"
                  : "border-[#272834] text-[#8a8d9e] hover:border-[#393b4c] hover:text-white"
              }`}>
              {tab.name}
            </button>
          ))}
          <div className="ml-auto flex items-center gap-2.5">
            <select
              value={sortOrder}
              onChange={(event) => setSortOrder(event.target.value)}
              aria-label="Sort products"
              className="rounded-md border border-[#292a34] bg-[#181920] px-2.5 py-1.5 text-[11px] font-medium text-[#c5c7d3] focus:outline-none"
            >
              <option value="most_stores">Most stores matched</option>
              <option value="lowest_price">Lowest price</option>
              <option value="most_savings">Most savings</option>
              <option value="biggest_drop">Biggest drop</option>
              <option value="recent">Recently seen</option>
            </select>
            <span className="whitespace-nowrap text-[11px] font-medium text-[#707384]">
              {loading ? <span role="status">Updating…</span> : `Showing ${products.length} products`}
            </span>
          </div>
        </div>

        <div className="no-scrollbar mx-auto mt-2.5 flex max-w-7xl items-center gap-1.5 overflow-x-auto pb-0.5">
          {CATEGORY_PILLS.map((cat) => {
            const active = selectedCategory === cat.key;
            return (
              <button
                key={cat.key}
                onClick={() => setSelectedCategory(cat.key)}
                aria-pressed={active}
                className={`shrink-0 rounded-full px-3 py-1 text-[11px] font-medium transition-colors ${
                  active
                    ? "border border-[#f2ede4]/40 bg-[#f2ede4] text-[#0e0f12]"
                    : "border border-[#242632] bg-[#16171f] text-[#8d90a1] hover:border-[#3c3f52] hover:text-white"
                }`}
              >
                {cat.label}
              </button>
            );
          })}
        </div>
      </header>

      <main className="mx-auto max-w-7xl p-4 sm:p-6">
        {error && (
          <div className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-800 bg-red-950/40 p-4 text-xs text-red-200">
            <span>{error}</span>
            <button onClick={retry} className="rounded-md border border-red-700 px-3 py-1.5 font-semibold hover:bg-red-900/50">
              Try again
            </button>
          </div>
        )}
        {loading && !products.length ? (
          <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2">
            {Array.from({ length: 6 }, (_, index) => <div key={index} className="h-44 animate-pulse rounded-2xl border border-[#21222b] bg-[#15161d]" />)}
          </div>
        ) : products.length === 0 ? (
          <div className="py-24 text-center">
            <p className="text-sm text-[#7e8092]">No matching products found for the selected filters.</p>
            <button
              onClick={() => {
                setSelectedLocation("Hyderabad (500006)");
                setSelectedPlatform("compare");
                setSelectedCategory("all");
                setSearchQuery("");
                setSortOrder("most_stores");
              }}
              className="mt-3 text-xs text-[#a2a5b8] underline underline-offset-4 hover:text-white"
            >
              Reset all filters
            </button>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-2">
            {products.map((product) => <ProductCard key={product.comparison_key || product.id} product={product} onShowHistory={setHistoryProduct} />)}
          </div>
        )}
        {hasMore && <button disabled={loading} onClick={loadMore}
          className="mx-auto mt-5 block rounded-md border border-[#393b4c] px-4 py-2 text-xs font-semibold">
          Load more products
        </button>}
      </main>

      {historyProduct && <PriceHistoryModal product={historyProduct} onClose={() => setHistoryProduct(null)} />}
    </div>
  );
}
