"""Read-only provenance and matching audit; no API initialization or writes."""
import json, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from db.database import engine
from sqlalchemy import text
queries={
 'listings':"select p.internal_code,l.source_platform,l.source_type,l.data_status,l.location,count(*),count(l.observed_at) as observed,count(l.imported_at) as imported,min(l.observed_at),max(l.observed_at) from store_listings l join platforms p on p.id=l.platform_id group by 1,2,3,4,5 order by 1",
 'history':"select p.internal_code,h.source_platform,h.source_type,h.data_status,h.is_synthetic,count(*),count(h.observed_at) as observed,count(h.imported_at) as imported from price_history h join platforms p on p.id=h.platform_id group by 1,2,3,4,5 order by 1",
 'duplicates':"select p.internal_code,l.platform_uid,l.location,count(*) from store_listings l join platforms p on p.id=l.platform_id group by 1,2,3 having count(*)>1",
 'matched_samples':"select c.id,c.name,c.brand,c.quantity,p.internal_code,l.platform_uid,l.raw_title,l.location,l.current_selling_price,l.source_type from canonical_products c join store_listings l on l.canonical_product_id=c.id join platforms p on p.id=l.platform_id where c.id in (select canonical_product_id from store_listings where data_status='LIVE' group by 1 having count(distinct platform_id)>1 limit 10) order by c.id,p.id"
}
with engine.connect() as conn:
 conn.execute(text('SET TRANSACTION READ ONLY'))
 result={k:[dict(r) for r in conn.execute(text(v)).mappings()] for k,v in queries.items()}
Path(__file__).with_name('database_before.json').write_text(json.dumps(result,indent=2,default=str))
print(json.dumps(result,indent=2,default=str))
