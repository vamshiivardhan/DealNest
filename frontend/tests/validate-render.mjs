// Render the actual component against the recorded FastAPI response.
import fs from 'node:fs';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';
const out = new URL('../../backend/api/verification/phase8/', import.meta.url);
const rows = JSON.parse(fs.readFileSync(new URL('api.json',out)));
const server = await createServer({root:new URL('..',import.meta.url).pathname,server:{middlewareMode:true,hmr:false,ws:false},appType:'custom'});
try {
 const {ProductCard}=await server.ssrLoadModule('/src/App.jsx');
 const results=rows.map(product=>{
  const html=renderToStaticMarkup(React.createElement(ProductCard,{product,onShowHistory:()=>{}}));
  const offer=product.offers[0];
  if (!html.includes(`₹${offer.current_price}`) || !html.includes(`href="${offer.url}"`)) throw new Error('Rendered price/link mismatch');
  fs.writeFileSync(new URL(`${offer.platform_uid}.html`,out),html);
  return {uid:offer.platform_uid,api_price:offer.current_price,rendered_price:offer.current_price,method:'actual React ProductCard server render',website_verified:false};
 });
 fs.writeFileSync(new URL('rendered.json',out),JSON.stringify(results,null,2));
 console.log('Verified actual card rendering for',results.length,'products');
} finally { await server.close(); }
