"""Read-only BigBasket provenance audit; never imports or modifies listings."""
import json
import os
import sys
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from bigbasket import sync
from db.database import engine
from sqlalchemy import text

queries = {
 'platforms': "select id,name,internal_code from platforms where lower(name) like '%bigbasket%' or internal_code like '%bigbasket%'",
 'listings': "select l.source_platform,l.source_type,l.data_status,l.location,count(*),min(l.observed_at) as first_observed,max(l.observed_at) as last_observed,min(l.imported_at) as first_imported,max(l.imported_at) as last_imported from store_listings l join platforms p on p.id=l.platform_id where (p.internal_code='bigbasket' or lower(p.name)='bigbasket') group by 1,2,3,4",
 'duplicate_uids': "select l.platform_uid,count(*) from store_listings l join platforms p on p.id=l.platform_id where (p.internal_code='bigbasket' or lower(p.name)='bigbasket') group by 1 having count(*)>1",
 'history': "select h.source_platform,h.source_type,h.data_status,h.is_synthetic,count(*),min(h.observed_at) as first_observed,max(h.observed_at) as last_observed from price_history h join store_listings l on l.id=h.store_listing_id join platforms p on p.id=l.platform_id where (p.internal_code='bigbasket' or lower(p.name)='bigbasket') group by 1,2,3,4",
 'history_duplicate_groups': "select h.store_listing_id,h.recorded_at,h.observed_at,h.selling_price,h.mrp,h.in_stock,count(*) from price_history h join store_listings l on l.id=h.store_listing_id join platforms p on p.id=l.platform_id where (p.internal_code='bigbasket' or lower(p.name)='bigbasket') group by 1,2,3,4,5,6 having count(*)>1",
}
evidence = {'checked_at_utc':datetime.utcnow().isoformat(), 'configured_categories':len(sync.CATEGORIES), 'cookie_pool_exists':(Path(sync.__file__).parent/'bb_cookie_pool.txt').is_file(), 'endpoint':sync.MATRIX_URL, 'product_requests_made':0}
with engine.connect() as conn:
 conn.execute(text('SET TRANSACTION READ ONLY'))
 evidence['database'] = conn.execute(text('select current_database(), version()')).first()._asdict()
 evidence.update({key:[dict(row) for row in conn.execute(text(sql)).mappings()] for key,sql in queries.items()})
Path(__file__).with_name('database_audit.json').write_text(json.dumps(evidence,indent=2,default=str))
print(json.dumps(evidence,indent=2,default=str))
