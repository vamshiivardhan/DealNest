import { formatPrice } from "./priceIntegrity.js";

export const API = import.meta.env?.VITE_API_BASE || "http://127.0.0.1:8000/api/v1";
export const DEFAULT_LOCATION = "Hyderabad (500006)";
export const STORES = [
  { slug: "bigbasket", name: "BigBasket", mark: "bb" },
  { slug: "blinkit", name: "Blinkit", mark: "bl" },
  { slug: "dmart", name: "DMart", mark: "D" },
  { slug: "jiomart", name: "JioMart", mark: "Jio" },
  { slug: "amazon-now", name: "Amazon Now", mark: "a" },
];

const dates = new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", timeZone: "Asia/Kolkata" });
export function asTimestamp(value) {
  if (!value) return NaN;
  return Date.parse(/(Z|[+-]\d\d:\d\d)$/i.test(value) ? value : value + "Z");
}
export function dateLabel(value) {
  const time = asTimestamp(value);
  return Number.isFinite(time) ? dates.format(time) : "—";
}
export function money(value) {
  const amount = formatPrice(value);
  return amount === "—" ? amount : "₹" + amount;
}

export function storeOffers(product, slug) {
  return product.offers.filter(o => o.platform_slug.replaceAll("_", "-").replace("-pan-india", "") === slug);
}

// Price comparisons use integer paise and only the API's verified, in-stock offers.
export function cartMatrix(lines, now = Date.now()) {
  const totals = STORES.map(() => ({ paise: 0, missing: 0 }));
  const rows = lines.map(line => {
    const offers = STORES.map(store => storeOffers(line.product, store.slug).find(o =>
        o.comparison_eligible && o.in_stock === true && o.data_status === "LIVE" &&
        !o.is_stale && asTimestamp(o.observed_at) + 86400000 > now && o.current_price > 0));
    const amounts = offers.map((offer, i) => {
      if (!offer) {
        totals[i].missing += line.quantity;
        return null;
      }
      const amount = Math.round(offer.current_price * 100) * line.quantity;
      totals[i].paise += amount;
      return amount;
    });
    return { ...line, amounts, offers };
  });
  const complete = totals.filter(t => !t.missing && lines.length).map(t => t.paise);
  const best = complete.length ? Math.min(...complete) : null;
  const savings = complete.length > 1 ? Math.max(...complete) - best : null;
  return { rows, totals, best, savings };
}
