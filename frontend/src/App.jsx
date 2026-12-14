import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowDownUp, ArrowUpRight, Award, Boxes, ChevronDown, Grid2X2, History, Layers3, MapPin, Search, ShoppingBasket, Zap, X } from "lucide-react";
import { API, DEFAULT_LOCATION, STORES } from "./catalog.js";
import { ProductCard, ProductImage, StoreMark } from "./ProductCard.jsx";
import HistoryDialog from "./HistoryDialog.jsx";
import StoreStatus from "./StoreStatus.jsx";
import SmartCart from "./SmartCart.jsx";
import { DISPLAY_PAGE, useDeals } from "./useDeals.js";

export { ProductCard };
const categories = ["all", "Dairy, Bread & Eggs", "Pantry & Condiments", "Beverages",
  "Meat & Seafood", "Household", "Personal Care", "Fruits & Vegetables", "Staples", "Snacks",
  "Baby Care", "Pet Supplies", "Electronics & Appliances", "Clothing & Accessories",
  "Books & Stationery", "Toys & Recreation", "Other"];
// Delivery estimates are supplied by the design reference, not a live retailer feed.
const retailerStrip = [
  { slug: "blinkit", estimate: "10 min" },
  { slug: "bigbasket", estimate: "30 min" },
  { slug: "amazon-now", estimate: "2 hrs" },
  { slug: "jiomart" },
  { slug: "dmart" },
].map(item => ({ ...STORES.find(store => store.slug === item.slug), ...item }));

const sorts = { most_stores: "Most stores", lowest_price: "Lowest price", most_savings: "Most savings", biggest_drop: "Biggest drop", recent: "Recently seen" };
const views = [["explorer", "Deals Explorer", Grid2X2], ["cart", "Smart Cart", ShoppingBasket], ["history", "Price History", History]];
function currentView() {
  const view = window.location.hash.slice(1);
  if (STORES.some(store => view === "/stores/" + store.slug)) return view;
  return views.some(([key]) => key === view) ? view : "explorer";
}

function Select({ label, icon: Icon, children, value, onChange }) {
  return <label className="select"><Icon size={15} aria-hidden="true" />
    <select value={value} aria-label={label} onChange={e => onChange(e.target.value)}>{children}</select><ChevronDown size={13} aria-hidden="true" />
  </label>;
}

export default function App() {
  const [view, setView] = useState(currentView);
  const [location, setLocation] = useState(DEFAULT_LOCATION);
  const [locations, setLocations] = useState([]);
  const [platforms, setPlatforms] = useState([]);
  const [metaError, setMetaError] = useState(false);
  const [metaAttempt, setMetaAttempt] = useState(0);
  const [scope, setScope] = useState("compare");
  const [category, setCategory] = useState("all");
  const [query, setQuery] = useState("");
  const [term, setTerm] = useState("");
  const [sort, setSort] = useState("most_stores");
  const [selected, setSelected] = useState(null);
  const [cart, setCart] = useState([]);
  const [page, setPage] = useState({ key: "", limit: DISPLAY_PAGE });
  const searchInput = useRef(null);
  useEffect(() => {
    const navigate = () => { setView(currentView()); setSelected(null); window.scrollTo(0, 0); };
    const shortcut = e => {
      if (e.key === "/" && !e.metaKey && !e.ctrlKey && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)
          && !document.querySelector("dialog[open]") && searchInput.current) {
        e.preventDefault(); searchInput.current.focus();
      }
    };
    window.addEventListener("hashchange", navigate);
    window.addEventListener("keydown", shortcut);
    return () => { window.removeEventListener("hashchange", navigate); window.removeEventListener("keydown", shortcut); };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const read = path => fetch(API + path, { signal: controller.signal }).then(r => {
      if (!r.ok) throw Error();
      return r.json();
    });
    Promise.all([read("/locations"), read("/platforms")]).then(([places, stores]) => {
      setLocations(places); setPlatforms(stores); setMetaError(false);
    }).catch(() => { if (!controller.signal.aborted) setMetaError(true); });
    return () => controller.abort();
  }, [metaAttempt]);
  useEffect(() => {
    const timer = setTimeout(() => setTerm(query), 180);
    return () => clearTimeout(timer);
  }, [query]);

  const retailer = STORES.find(store => view === "/stores/" + store.slug);
  const deals = useDeals(API, location, retailer?.slug ?? scope, retailer ? "all" : category,
    retailer ? "" : term, retailer ? "recent" : sort);
  const pageKey = JSON.stringify([location, scope, category, term, sort, view]);
  const limit = page.key === pageKey ? page.limit : DISPLAY_PAGE;
  const products = deals.rows.slice(0, limit);
  const cartHere = cart.filter(line => location === "All locations" || line.product.location === location);
  const units = cartHere.reduce((sum, line) => sum + line.quantity, 0);
  const change = useCallback((product, delta) => {
    setCart(lines => {
      const existing = lines.find(line => line.product.comparison_key === product.comparison_key);
      if (!existing) return delta > 0 ? [...lines, { product, quantity: delta }] : lines;
      return lines.map(line => line === existing ? { product, quantity: line.quantity + delta } : line).filter(line => line.quantity > 0);
    });
  }, []);
  const add = useCallback(product => change(product, 1), [change]);
  function reset() { setQuery(""); setTerm(""); setScope("all"); setCategory("all"); setSort("most_stores"); }
  const history = view === "history";
  const searchBar = <label className="search"><Search size={18} aria-hidden="true" />
    <input ref={searchInput} type="search" aria-label="Search products or brands" placeholder="Search products or brands…" value={query} onChange={e => setQuery(e.target.value)} />
    {query ? <button aria-label="Clear search" onClick={() => { setQuery(""); searchInput.current.focus(); }}><X size={14} /></button> : <kbd>/</kbd>}
  </label>;
  return <>
    <header className="masthead"><div className="wrap mast-inner">
      <a className="wordmark" href="#explorer"><Layers3 aria-hidden="true" />DealNest</a>
      <nav aria-label="Main navigation">{views.map(([key, label, Icon]) =>
        <a href={"#" + key} key={key} aria-current={view === key ? "page" : undefined}><Icon size={15} />{label}{key === "cart" && units > 0 && " (" + units + ")"}</a>)}</nav>
      <div className="location"><Select label="Filter by location" icon={MapPin} value={location} onChange={setLocation}>
        {[...new Set([DEFAULT_LOCATION, ...locations, "All locations"])].map(place => <option key={place} value={place}>{place}</option>)}
      </Select></div>
    </div></header>
    {metaError && <div className="wrap notice" role="alert">Store and location filters couldn’t load. <button onClick={() => setMetaAttempt(n => n + 1)}>Retry</button></div>}
    {view === "cart" ? <SmartCart lines={cartHere} change={change} /> : <main className="wrap explorer">
      {retailer ? <StoreStatus key={retailer.slug + location} retailer={retailer} location={location}
        displayed={products.length} /> : <>
      {history ? <div className="subhead"><h1>Price History</h1><p className="intro">Choose a product to see its recorded prices by store.</p></div> :
        <section className="hero">
          <div className="hero-copy">
            {platforms.length > 0 && <p className="hero-stat"><span className="status-dot" />{platforms.length} connected platforms</p>}
            <h1>Shop smarter. <span>Pay less.</span></h1>
            <p className="intro">Compare live prices across India's leading grocery platforms in one place.</p>
          </div>
        </section>}
      <section className="controls" aria-label="Catalog filters">
        <div className="tools">{searchBar}
          <Select label="Sort products" icon={ArrowDownUp} value={sort} onChange={setSort}>
            {Object.entries(sorts).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
          </Select>
        </div>
        <div className="retailer-strip" role="group" aria-label="Retailer pages">
          {retailerStrip.map(store =>
            <a key={store.slug} className="retailer-card" href={"#/stores/" + store.slug}>
              <StoreMark store={store} />
              <span className="retailer-copy"><strong>{store.name}</strong>
                <small>{store.estimate ? <><Zap size={12} aria-hidden="true" />Est. {store.estimate}</>
                  : "View prices"}</small>
              </span>
            </a>)}
        </div>
        <div className="store-tabs" aria-label="Platform filters">
          {[{ slug: "compare", name: "Compare All 5" }, { slug: "five", name: "5 Stores" }, { slug: "all", name: "All Platforms" }].map(store =>
            <button key={store.slug} aria-pressed={scope === store.slug} onClick={() => setScope(store.slug)}>
              {store.slug === "compare" ? <Layers3 size={15} /> : store.slug === "five" ? <Award size={15} /> : <Boxes size={15} />}{store.name}
            </button>)}
        </div>
        <div className="category-pills" role="group" aria-label="Filter by category">
          {categories.map(name => <button key={name} aria-pressed={category === name} onClick={() => setCategory(name)}>
            {name === "all" ? "All Categories" : name}
          </button>)}
        </div>
      </section></>}
      <section aria-label={history ? "Product price histories" : "Product comparisons"}>
        <div className="section-title"><h2>{history ? "Product histories" : retailer ? "Store listings" : "Product comparisons"}</h2>
          <span aria-live="polite">{(products.length > 0 || (!deals.loading && !deals.error)) ? "Showing " + products.length + (products.length === 1 ? " product" : " products") : ""}</span></div>
        {deals.error && <p role="alert" className="notice">{deals.error} <button onClick={deals.retry}>Try again</button></p>}
        {products.length ? history ? <div className="history-list">{products.map(p =>
          <button key={p.comparison_key} onClick={() => setSelected(p)}><ProductImage product={p} /><span><strong>{p.name}</strong><small>{[p.quantity, p.location].filter(Boolean).join(" · ")}</small></span><ArrowUpRight /></button>)}</div>
          : <div className="cards">{products.map(p => <ProductCard key={p.comparison_key} product={p} retailer={retailer} onShowHistory={setSelected} onAdd={add}
            quantity={cartHere.find(l => l.product.comparison_key === p.comparison_key)?.quantity} showLocation={location === "All locations"} />)}</div>
          : deals.loading ? <div role="status" className="loading-box">Loading products…</div>
          : !deals.error && <div className="empty"><Search /><h2>No matching products</h2>{retailer ? <p>No listings for this location in the past 30 days.</p> : <><p>Try a different store, category or search for this location.</p><button className="button" onClick={reset}>Clear filters</button></>}</div>}
        {(limit < deals.rows.length || deals.hasMore) && <button className="load-more button" disabled={deals.loading && limit >= deals.rows.length} onClick={() => {
          if (limit >= deals.rows.length) deals.loadMore();
          setPage({ key: pageKey, limit: limit + DISPLAY_PAGE });
        }}>Load more products<ChevronDown size={14} /></button>}
      </section>
    </main>}
    {selected && <HistoryDialog product={selected} onClose={() => setSelected(null)} />}
  </>;
}
