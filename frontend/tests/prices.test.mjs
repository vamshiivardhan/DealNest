import assert from 'node:assert/strict';
import test from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';
import { formatPrice, offerPresentation } from '../src/priceIntegrity.js';

const server = await createServer({ root: new URL('..', import.meta.url).pathname, server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom' });
const { ProductCard } = await server.ssrLoadModule('/src/App.jsx');
const offer = { listing_id:1, platform_slug:'blinkit', platform_name:'Blinkit',
  current_price:27, mrp:40, data_status:'LIVE', observed_at:'2026-12-01T08:00:00Z',
  data_age:'5m ago', url:'https://blinkit.com/prn/x/prid/123', url_identity_status:'PRODUCT_ID_MATCH' };
const render = (o) => renderToStaticMarkup(React.createElement(ProductCard, {
  product:{ name:'Acme Salt', offers:[o] }, onShowHistory:()=>{} }));
test('actual product card uses API selling price and its own retailer URL', () => {
  const html=render(offer);
  assert.ok(html.includes('₹27'));
  assert.match(html, /<del title="MRP">₹40<\/del>/);
  assert.ok(html.includes(`href="${offer.url}"`));
});
test('higher previous price takes precedence and comparisons require a valid selling price', () => {
  assert.match(render({...offer,previous_price:32}), /<del title="Previous selling price">₹32<\/del>/);
  assert.match(render({...offer,previous_price:25}), /<del title="MRP">₹40<\/del>/);
  for (const overrides of [{current_price:null}, {in_stock:false}, {mrp:27,previous_price:25}]) {
    assert.doesNotMatch(render({...offer,...overrides}), /<del/);
  }
});
test('historical and stale prices are explicitly labelled', () => {
  assert.match(render({...offer,data_status:'HISTORICAL'}), /Historical observation/);
  assert.match(render({...offer,is_stale:true}), /Stale observation/);
  assert.match(render(offer), /Not a certified comparison/);
});
test('missing selling price never becomes zero or MRP', () => {
  assert.equal(formatPrice(null),'—');
  assert.equal(offerPresentation({...offer,current_price:null}).price,'—');
});
await server.close();
test('different stores of one retailer are not silently collapsed', () => {
  const html=renderToStaticMarkup(React.createElement(ProductCard, {
    product:{name:'Acme Salt',offers:[{...offer,store_id:'A'},{...offer,listing_id:2,store_id:'B',current_price:29}]}, onShowHistory:()=>{} }));
  assert.ok(html.includes('₹27') && html.includes('₹29'));
});
