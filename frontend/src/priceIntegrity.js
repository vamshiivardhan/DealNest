export function formatPrice(value) {
  if (value == null || value === "") return "—";
  const price = Number(value);
  if (!Number.isFinite(price) || price <= 0) return "—";
  return Number.isInteger(price) ? String(price) : price.toFixed(2);
}

export function offerPresentation(offer) {
  const status = offer.data_status;
  const label = status === "HISTORICAL" ? "Historical observation" :
    status !== "LIVE" ? "Unverified observation" :
    offer.is_stale ? "Stale observation" : "Last observed selling price";
  const warnings = [];
  if (!offer.comparison_eligible) warnings.push("Not a certified comparison.");
  if (offer.url_identity_status !== "PRODUCT_ID_MATCH") warnings.push("Select the exact pack on retailer page.");
  warnings.push("Confirm delivery location and offers on retailer site.");
  return { price: formatPrice(offer.current_price) === "—" ? "—" : `₹${formatPrice(offer.current_price)}`,
    label: `${label} · ${offer.data_age || "observation time unknown"}`,
    warning: warnings.join(" ") };
}
