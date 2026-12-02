import { useEffect, useMemo, useState } from "react";

const PAGE = 48;
const TTL = 30_000;
const cache = new Map();
const pending = new Map();

function matched(row) {
  return row.matched_store_count;
}

function accepts(row, { scope, category, search }) {
  if (category !== "all" && row.category_group !== category) return false;
  if (scope === "compare" && matched(row) < 2) return false;
  if (scope === "five" && matched(row) !== 5) return false;
  if (!["compare", "five", "all"].includes(scope) && !row.offers.some(o => o.platform_slug === scope)) return false;
  const term = search.toLowerCase();
  return !term || [row.canonical_name, row.canonical_brand, ...row.offers.flatMap(o => [o.name, o.brand])]
    .some(value => value?.toLowerCase().includes(term));
}

function compareRows(a, b, sort) {
  const price = (a.lowest_price ?? Infinity) - (b.lowest_price ?? Infinity);
  let order = 0;
  if (sort === "most_stores") order = matched(b) - matched(a) || price || b.store_savings - a.store_savings;
  if (sort === "most_savings") order = b.store_savings - a.store_savings || b.mrp_savings - a.mrp_savings || price;
  if (sort === "lowest_price") order = price;
  if (sort === "biggest_drop") order = b.biggest_drop - a.biggest_drop;
  if (sort === "recent") order = (b.last_seen || "").localeCompare(a.last_seen || "");
  return order || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0) || a.id - b.id;
}

function covers(source, filters) {
  const f = source.filters;
  if (f.location !== filters.location || f.search !== filters.search ||
      (f.category !== "all" && f.category !== filters.category)) return false;
  if (f.scope !== filters.scope && f.scope !== "all" && !(f.scope === "compare" && filters.scope === "five")) return false;
  // The first lower-coverage row proves that the entire five-store tier is loaded.
  return source.complete || (filters.scope === "five" && f.sort === "most_stores" &&
    source.rows.length > 0 && matched(source.rows.at(-1)) < 5);
}

function getView(key, filters, last) {
  const now = Date.now();
  const direct = cache.get(key);
  if (direct && direct.expires > now) return { data: direct, ready: true };
  const candidates = [...cache.values()].reverse();
  const source = candidates.find(entry => entry.expires > now && covers(entry, filters));
  if (source) {
    const rows = source.rows.filter(r => accepts(r, filters)).sort((a, b) => compareRows(a, b, filters.sort));
    return { data: { filters, rows, complete: true, expires: source.expires }, ready: true };
  }
  if (direct) return { data: direct, ready: false };
  // A partial page can provide a preview but can never prove there are no more results.
  const seen = new Map();
  for (const entry of candidates) {
    if (entry.filters.location !== filters.location || entry.expires <= now) continue;
    for (const row of entry.rows) {
      if (accepts(row, filters)) seen.set(row.comparison_key, row);
    }
  }
  const rows = [...seen.values()].sort((a, b) => compareRows(a, b, filters.sort)).slice(0, PAGE);
  return { data: rows.length ? { filters, rows, complete: false } : last, ready: false };
}

function fetchPage(base, key, filters, previous) {
  const offset = previous?.nextOffset || 0;
  const requestKey = JSON.stringify([base, key, offset]);
  if (pending.has(requestKey)) return pending.get(requestKey);
  const { scope, location, search, category, sort } = filters;
  const params = new URLSearchParams({ location, sort, skip: String(offset), limit: String(PAGE + 1) });
  if (scope === "compare" || scope === "five") params.set("min_stores", scope === "five" ? "5" : "2");
  else if (scope !== "all") params.set("contains_platform", scope);
  if (category !== "all") params.set("category", category);
  if (search) params.set("q", search);
  const task = fetch(base + "/deals?" + params).then(async response => {
    if (!response.ok) throw new Error("Failed to load product comparisons. Please try again.");
    const batch = await response.json();
    const rows = [...(previous?.rows || []), ...batch.slice(0, PAGE)];
    const unique = new Map(rows.map(row => [row.comparison_key, row]));
    const entry = { filters, rows: [...unique.values()], nextOffset: offset + Math.min(batch.length, PAGE), complete: batch.length <= PAGE,
      expires: previous?.expires ?? (Date.now() + TTL) };
    cache.delete(key);
    cache.set(key, entry);
    if (cache.size > 48) cache.delete(cache.keys().next().value);
    return entry;
  }).finally(() => pending.delete(requestKey));
  pending.set(requestKey, task);
  return task;
}

export function useDeals(base, location, scope, category, search, sort) {
  const filters = useMemo(() => ({ location, scope, category, search: search.trim(), sort }),
    [location, scope, category, search, sort]);
  const key = JSON.stringify(filters);
  const [snapshot, setSnapshot] = useState({ last: null });
  const [failure, setFailure] = useState(null);
  const [moreKey, setMoreKey] = useState(null);
  const view = useMemo(() => getView(key, filters, snapshot.last), [key, filters, snapshot]);
  useEffect(() => {
    const refresh = () => setSnapshot(current => ({ ...current }));
    const timer = setInterval(refresh, TTL);
    window.addEventListener("focus", refresh);
    return () => { clearInterval(timer); window.removeEventListener("focus", refresh); };
  }, []);
  useEffect(() => {
    let active = true;
    const previous = moreKey === key && view.ready && !view.data.complete ? view.data : null;
    if (view.ready && !previous) {
      return;
    }
    fetchPage(base, key, filters, previous).then(entry => {
      if (active) {
        setMoreKey(null);
        setFailure(null);
        setSnapshot({ last: entry });
      }
    }).catch(error => {
      if (active) { setFailure({ key, message: error.message }); setMoreKey(null); }
    });
    return () => { active = false; };
  }, [base, key, filters, view, moreKey, snapshot]);
  return {
    rows: view.data?.rows || [], loading: (!view.ready && failure?.key !== key) || moreKey === key,
    error: failure?.key === key ? failure.message : null,
    hasMore: view.ready && !view.data.complete, loadMore: () => setMoreKey(key),
    retry: () => { setFailure(null); setSnapshot(current => ({ ...current })); },
  };
}
