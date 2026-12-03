import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { API, dateLabel, money } from "./catalog.js";

export default function HistoryDialog({ product, onClose }) {
  const dialog = useRef(null);
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const el = dialog.current;
    el.showModal();
    return () => el.close();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ location: product.location });
    fetch(API + "/products/" + product.id + "/history?" + params, { signal: controller.signal })
      .then(r => { if (!r.ok) throw Error(); return r.json(); })
      .then(result => { if (!controller.signal.aborted) setData(result); })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [product, attempt]);
  return <dialog ref={dialog} aria-labelledby="history-title" className="history-dialog" onCancel={onClose}
    onClick={e => { if (e.target === dialog.current) onClose(); }}>
    <div className="dialog-content">
      <button className="icon-button close" aria-label="Close price history" onClick={onClose}><X /></button>
      <p className="eyebrow">Price history</p>
      <h2 id="history-title">{product.name}</h2>
      <p className="muted">{[product.quantity, product.location].filter(Boolean).join(" · ")}</p>
      {error ? <p role="alert">Couldn’t load price history. <button onClick={() => { setError(false); setAttempt(n => n + 1); }}>Retry</button></p>
        : !data ? <p role="status">Loading observations…</p>
        : !data.platforms.length ? <p>No observations recorded for this product here.</p>
        : data.platforms.map(series => <section className="series" key={[series.listing_id, series.store_id, series.data_status].join("-")}>
          <h3>{series.platform_name}</h3>
          <small>{series.data_status} · {series.location}{series.store_id && " · Store " + series.store_id}</small>
          {[...series.history].reverse().map((point, i) => <div className="history-point" key={i}>
            <time dateTime={point.recorded_at}>{dateLabel(point.recorded_at)}</time>
            <strong>{money(point.price)}</strong>
            {point.price != null && point.mrp > point.price && <del>{money(point.mrp)}</del>}
          </div>)}
        </section>)}
    </div>
  </dialog>;
}
