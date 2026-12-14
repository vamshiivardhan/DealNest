import { useEffect, useState } from "react";
import { API } from "./catalog.js";
import { StoreMark } from "./ProductCard.jsx";

const syncedAt = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata" });

export default function StoreStatus({ retailer, location, displayed }) {
  const [stats, setStats] = useState(null);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer;
    async function refresh() {
      try {
        const response = await fetch(API + "/stores/" + retailer.slug + "/status?" + new URLSearchParams({ location }),
          { signal: controller.signal });
        if (!response.ok) throw Error();
        const data = await response.json();
        if (!controller.signal.aborted) { setStats(data); setError(false); }
      } catch {
        if (!controller.signal.aborted) setError(true);
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(refresh, 60000);
      }
    }
    refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [retailer.slug, location, attempt]);
  return <header className="store-status">
    <a href="#explorer">← Deals Explorer</a>
    <h1><StoreMark store={retailer} />{retailer.name} offers</h1>
    <p>{location}</p>
    {error ? <p role="alert">Store status couldn’t load. <button onClick={() => { setError(false); setAttempt(n => n + 1); }}>Retry</button></p>
      : !stats ? <p role="status">Loading store status…</p>
      : <dl>
        <div><dt>Live deals</dt><dd>{stats.live_deals.toLocaleString("en-IN")}</dd><small>In stock and below MRP in the past 24 hours</small></div>
        <div><dt>Tracked listings</dt><dd>{stats.tracked_listings.toLocaleString("en-IN")}</dd></div>
        <div><dt>Items displayed</dt><dd>{displayed.toLocaleString("en-IN")}</dd></div>
        <div><dt>Last synced</dt><dd>{stats.last_synced ? <time dateTime={stats.last_synced}>{syncedAt.format(new Date(stats.last_synced))} IST</time> : "No recorded sync"}</dd><small>Latest listing import</small></div>
      </dl>}
  </header>;
}
