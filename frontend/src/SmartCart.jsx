import { ArrowLeft, Minus, Plus, ShoppingBasket, Trash2 } from "lucide-react";
import { cartMatrix, money, STORES } from "./catalog.js";
import { ProductImage, StoreMark, StorePrice } from "./ProductCard.jsx";

function Matrix({ location, lines, change }) {
  const { rows, totals, best, savings } = cartMatrix(lines);
  const winners = STORES.filter((_, i) => !totals[i].missing && totals[i].paise === best);
  return <section className="cart-location">
    <h2>{location}</h2>
    <div className="matrix-scroll" tabIndex={0} role="region" aria-label={"Cart comparison for " + location}>
      <table className="matrix">
        <thead><tr><th scope="col">Shopping list</th>{STORES.map(s => <th key={s.slug} scope="col"><span className="store-name"><StoreMark store={s} />{s.name}</span></th>)}</tr></thead>
        <tbody>{rows.map(({ product, quantity, amounts, offers }) => <tr key={product.comparison_key}>
          <th scope="row"><div className="cart-product"><ProductImage product={product} />
            <span><strong>{product.name}</strong><small>{product.quantity}</small></span></div>
            <div className="quantity">
              <button aria-label={"Decrease quantity of " + product.name} disabled={quantity === 1} onClick={() => change(product, -1)}><Minus /></button>
              <span>{quantity}</span>
              <button aria-label={"Increase quantity of " + product.name} onClick={() => change(product, 1)}><Plus /></button>
              <button className="remove" aria-label={"Remove " + product.name} onClick={() => change(product, -quantity)}><Trash2 /></button>
            </div>
          </th>
          {amounts.map((amount, i) => <td key={STORES[i].slug}>{amount === null ? "–" :
            <StorePrice offer={offers[i]} selling={money(amount / 100)} quantity={quantity} />}</td>)}
        </tr>)}</tbody>
        <tfoot><tr><th scope="row">Cart total</th>{totals.map(({ paise, missing }, i) => <td key={i} className={best === paise && !missing ? "best-total" : undefined}>
          <strong>{paise ? money(paise / 100) : "–"}</strong>
          <small>{missing ? "Partial · " + missing + " missing" : "Complete cart"}</small>
        </td>)}</tr></tfoot>
      </table>
    </div>
    <p className="cart-summary">{best === null ? "No store has a verified in-stock price for every item." :
      <>Lowest complete cart <strong>{money(best / 100)}</strong> at {winners.map(s => s.name).join(", ")}.
        {savings !== null && (savings > 0 ? " Save " + money(savings / 100) + " versus the highest complete cart." : " Complete carts are equally priced.")}</>}</p>
  </section>;
}

export default function SmartCart({ lines, change }) {
  const groups = Map.groupBy(lines, line => line.product.location);
  return <main className="wrap subpage">
    <h1>Smart Cart</h1>
    <p className="intro">Compare your shopping list across five stores using observed in-stock prices.</p>
    {!lines.length ? <div className="empty"><ShoppingBasket /><h2>Your cart is empty here.</h2>
      <p>Add a product from the explorer to compare basket totals.</p><a className="button" href="#explorer"><ArrowLeft />Deals Explorer</a></div>
      : [...groups].map(([location, items]) => <Matrix key={location} location={location} lines={items} change={change} />)}
  </main>;
}
