import assert from "node:assert/strict";
import test from "node:test";
import { cartMatrix } from "../src/catalog.js";

const now = Date.parse("2026-12-02T12:00:00Z");
function offer(slug, price, overrides = {}) {
  return { platform_slug: slug, current_price: price, in_stock: true, comparison_eligible: true,
    data_status: "LIVE", observed_at: "2026-12-02T11:00:00", ...overrides };
}
test("partial carts cannot win or inflate complete-cart savings", () => {
  const lines = [
    { product: { offers: [offer("dmart", 10.15), offer("jiomart", 11.25), offer("blinkit", 1)] }, quantity: 3 },
    { product: { offers: [offer("jiomart", 5), offer("dmart", 5)] }, quantity: 1 },
  ];
  const { totals, best, savings } = cartMatrix(lines, now);
  assert.equal(best, 3545);
  assert.equal(savings, 330);
  assert.deepEqual(totals[1], { paise: 300, missing: 1 });
});
test("expired, unverified and out-of-stock observations leave a gap", () => {
  const product = { offers: [offer("dmart", 10, { observed_at: "2026-12-01T12:00:00" }),
    offer("blinkit", 8, { comparison_eligible: false }), offer("jiomart", 9, { in_stock: false })] };
  const { rows, best, savings } = cartMatrix([{ product, quantity: 2 }], now);
  assert.deepEqual(rows[0].amounts, Array(5).fill(null));
  assert.equal(best, null);
  assert.equal(savings, null);
});
