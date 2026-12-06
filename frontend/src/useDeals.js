import { useEffect, useMemo, useState } from "react";

export const DISPLAY_PAGE = 12;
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

function getView(key, filters, checkedAt) {
  const now = Math.max(Date.now(), checkedAt);
  const direct = cache.get(key);
  if (direct && direct.expires > now) return { data: direct, ready: true };
  const candidates = [...cache.values()].reverse();
  for (const entry of candidates) {
    const source = entry.filters;
    if (entry.expires <= now || source.location !== filters.location || source.search !== filters.search ||
        (source.category !== "all" && source.category !== filters.category)) continue;
    const coversScope = source.scope === filters.scope || source.scope === "all" ||
      (source.scope === "compare" && filters.scope === "five");
    // For coverage-first ordering, all singles come after the entire comparison tier.
    const orderedPrefix = source.sort === filters.sort && (coversScope ||
      (source.scope === "compare" && source.sort === "most_stores"));
    const complete = (entry.complete && coversScope) || (filters.scope === "five" &&
      source.scope === "compare" && source.sort === "most_stores" &&
      entry.rows.length > 0 && matched(entry.rows.at(-1)) < 5);
    if (!complete && !orderedPrefix) continue;
    const rows = entry.rows.filter(row => accepts(row, filters));
    if (!complete && rows.length < DISPLAY_PAGE) continue;
    if (source.sort !== filters.sort) rows.sort((a, b) => compareRows(a, b, filters.sort));
    return { data: { filters, rows, complete, nextOffset: rows.length, expires: entry.expires }, ready: true };
  }
  if (direct) return { data: direct, ready: false };
  // A partial page can provide a preview but can never prove there are no more results.
  const seen = new Map();
  for (const entry of candidates) {
    if (entry.filters.location !== filters.location || entry.expires <= now) continue;
    for (const row of entry.rows) {
      if (!seen.has(row.comparison_key) && accepts(row, filters)) seen.set(row.comparison_key, row);
    }
  }
  const rows = [...seen.values()].sort((a, b) => compareRows(a, b, filters.sort)).slice(0, PAGE);
  return { data: rows.length ? { filters, rows, complete: false } : null, ready: false };
}

function fetchPage(base, key, filters, previous) {
  const offset = previous?.nextOffset || 0;
  const requestKey = JSON.stringify([base, key, offset]);
  if (pending.has(requestKey)) return pending.get(requestKey);
  const { scope, location, search, category, sort } = filters;
  const params = new URLSearchParams({ location, sort, skip: String(offset), limit: String(PAGE + 1), max_age_seconds: "2592000" });
  if (scope === "compare" || scope === "five") params.set("min_stores", scope === "five" ? "5" : "2");
  else if (scope !== "all") params.set("contains_platform", scope);
  if (category !== "all") params.set("category", category);
  if (search) params.set("q", search);
  const task = fetch(base + "/deals?" + params).then(async response => {
    if (!response.ok) throw new Error("Failed to load product comparisons. Please try again.");
    const batch = await response.json();
    const rows = [...(previous?.rows || []), ...batch.slice(0, PAGE)];
    const unique = new Map(rows.map(row => [row.comparison_key, row]));
    const categories = [...new Set(rows.map(row => row.category_group).filter(Boolean))];
    const entry = { filters, categories, rows: [...unique.values()], nextOffset: offset + Math.min(batch.length, PAGE), complete: batch.length <= PAGE,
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
  const [checkedAt, setCheckedAt] = useState(Date.now);
  const [failure, setFailure] = useState(null);
  const [moreKey, setMoreKey] = useState(null);
  const view = useMemo(() => getView(key, filters, checkedAt), [key, filters, checkedAt]);
  useEffect(() => {
    const refresh = () => setCheckedAt(current => Math.max(Date.now(), current + 1));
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
    fetchPage(base, key, filters, previous).then(() => {
      if (active) {
        setMoreKey(null);
        setFailure(null);
        setCheckedAt(current => Math.max(Date.now(), current + 1));
      }
    }).catch(error => {
      if (active) { setFailure({ key, message: error.message, loadMore: Boolean(previous) }); setMoreKey(null); }
    });
    return () => { active = false; };
  }, [base, key, filters, view, moreKey]);
  return {
    categories: [...new Set([...cache.values()].filter(entry => entry.filters.location === location).flatMap(entry => entry.categories))],
    rows: view.data?.rows || [], loading: (!view.ready && failure?.key !== key) || moreKey === key,
    error: failure?.key === key ? failure.message : null,
    hasMore: view.ready && !view.data.complete, loadMore: () => setMoreKey(key),
    retry: () => {
      if (failure?.key === key && failure.loadMore) setMoreKey(key);
      setFailure(null);
      setCheckedAt(current => Math.max(Date.now(), current + 1));
    },
  };
}
