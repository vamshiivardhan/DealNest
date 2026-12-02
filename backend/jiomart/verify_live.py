"""Run the real JioMart collector and retain auditable live response metadata.

No snapshots are read as inputs. Responses are captured in memory during HTTPS
requests, then compared with PostgreSQL after the collector commits.
"""
from __future__ import annotations

import json
import argparse
from collections import Counter
from datetime import datetime
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from jiomart import sync
from db.database import engine
from sqlalchemy import text

OUT = Path(__file__).with_name('verification')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start-category', type=int, default=1)
    parser.add_argument('--output-prefix', default='live')
    args = parser.parse_args()
    categories = sync.load_categories()
    if not 1 <= args.start_category <= len(categories['jcp']):
        parser.error('--start-category must refer to a configured JCP category')
    categories['jcp'] = categories['jcp'][args.start_category - 1:]
    OUT.mkdir(exist_ok=True)
    evidence = {'started_at_utc': datetime.utcnow().isoformat(), 'location': sync.LOCATION,
                'store_id': sync.LOCAL_STORE_ID, 'requests': [], 'categories': [], 'samples': []}
    original_request = sync.requests.Session.request
    original_fetch = sync.fetch_jcp_category
    originals = {}

    def request(session, method, url, **kwargs):
        record = {'method': method, 'url': url}
        evidence['requests'].append(record)
        try:
            response = original_request(session, method, url, **kwargs)
        except Exception as exc:
            record['error'] = str(exc)
            raise
        record.update(status=response.status_code, content_type=response.headers.get('content-type'))
        try:
            payload = response.json()
            record['json_type'] = type(payload).__name__
            if isinstance(payload, dict):
                if response.status_code != 200:
                    record['error_payload'] = payload
                raw = payload.get('items', [])
                record['raw_items'] = len(raw)
                record['page'] = payload.get('page')
                for item in raw:
                    uid = str(item.get('uid'))
                    if len(originals) < 5 or uid in originals:
                        originals[uid] = item
        except ValueError:
            record['invalid_json'] = True
            record['body_excerpt'] = response.text[:500]
        return response

    def fetch(session, category, cookie):
        result = original_fetch(session, category, cookie)
        items, status, rejected = result
        evidence['categories'].append({'name': category['name'], 'parsed': len(items),
                                       'http_status': status, 'rejected': rejected})
        for item in items:
            if item['external_id'] in originals:
                originals[item['external_id']]['parsed'] = item
        return result

    sync.requests.Session.request = request
    sync.fetch_jcp_category = fetch
    try:
        evidence['stats'] = sync.sync_live(categories=categories)
        with engine.connect() as conn:
            queries = {
                'listings': "select source_platform,source_type,data_status,location,count(*),min(observed_at) as first_observed,max(observed_at) as last_observed,min(imported_at) as first_imported,max(imported_at) as last_imported from store_listings where platform_id in (select id from platforms where internal_code='jiomart') group by 1,2,3,4",
                'duplicate_uids': "select platform_uid,count(*) from store_listings where platform_id in (select id from platforms where internal_code='jiomart') group by 1 having count(*)>1",
                'history': "select h.source_type,h.data_status,h.is_synthetic,count(*) from price_history h join store_listings l on l.id=h.store_listing_id join platforms p on p.id=l.platform_id where p.internal_code='jiomart' group by 1,2,3",
                'history_duplicate_groups': "select h.store_listing_id,h.observed_at,h.recorded_at,h.selling_price,h.mrp,h.in_stock,count(*) from price_history h join store_listings l on l.id=h.store_listing_id join platforms p on p.id=l.platform_id where p.internal_code='jiomart' group by 1,2,3,4,5,6 having count(*)>1",
                'invalid_live_provenance': "select count(*) from store_listings l join platforms p on p.id=l.platform_id where p.internal_code='jiomart' and l.data_status='LIVE' and (l.source_platform is distinct from 'jiomart' or l.source_type is distinct from 'LIVE' or l.observed_at is null or l.imported_at is null or l.observed_at>l.imported_at)",
            }
            evidence['database'] = {k:[dict(r) for r in conn.execute(text(q)).mappings()] for k,q in queries.items()}
            for uid, raw in originals.items():
                row = conn.execute(text("select l.platform_uid,l.raw_title,p.quantity,p.brand,l.current_selling_price,l.current_mrp,l.in_stock,l.location,l.source_platform,l.source_type,l.data_status,l.observed_at,l.imported_at from store_listings l left join canonical_products p on p.id=l.canonical_product_id where l.platform_id in (select id from platforms where internal_code='jiomart') and l.platform_uid=:uid"), {'uid':uid}).mappings().one_or_none()
                evidence['samples'].append({'uid':uid,'api':raw,'database':dict(row) if row else None})
    finally:
        sync.requests.Session.request = original_request
        sync.fetch_jcp_category = original_fetch
        evidence['finished_at_utc'] = datetime.utcnow().isoformat()
        (OUT / f'{args.output_prefix}_evidence.json').write_text(json.dumps(evidence, indent=2, default=str))
    print('HTTP counts:', dict(Counter(r.get('status', 'error') for r in evidence['requests'])))
    print('Stats:', evidence.get('stats'))
    print('Evidence:', OUT / f'{args.output_prefix}_evidence.json')


if __name__ == '__main__':
    main()
