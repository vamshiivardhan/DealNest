"""Read-only API exercise against real PostgreSQL; export bounded examples."""
import json,sys
from collections import Counter
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from sqlalchemy import text
from db.database import SessionLocal
from api.main import compare_products, product_price_history
out=Path(__file__).parent
before=json.loads((out/'database_before.json').read_text())
with SessionLocal() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    args=dict(q=None,search=None,location=None,platform=None,platform_id=None,multi_store_only=False,
              min_stores=None,sort='lowest_price',limit=100000,skip=0,db=db)
    live=compare_products(**args)
    offers=[o for r in live for o in r['offers']]
    historical=compare_products(**dict(args,data_scope='HISTORICAL',location='all locations'))
    report={
        'default_live_offers':len(offers),
        'live_by_retailer':dict(Counter(o['platform_slug'] for o in offers)),
        'comparison_eligible':sum(o['comparison_eligible'] for o in offers),
        'integrity_issues':dict(Counter(reason for o in offers for reason in o['integrity_issues'])),
        'historical_offers_all_locations':sum(len(r['offers']) for r in historical),
        'historical_by_retailer':dict(Counter(o['platform_slug'] for r in historical for o in r['offers'])),
        'exact_multi_retailer_results':len(compare_products(**dict(args,multi_store_only=True))),
    }
    report['unlinked_listings']=[dict(r) for r in db.execute(text("select p.internal_code,count(*) from store_listings l join platforms p on p.id=l.platform_id left join canonical_products c on c.id=l.canonical_product_id where c.id is null group by 1")).mappings()]
    report['live_price_quality']=[dict(r) for r in db.execute(text("select p.internal_code,count(*) filter(where l.current_selling_price<=0 or l.current_selling_price::text in ('NaN','Infinity','-Infinity')) as invalid_selling,count(*) filter(where l.current_mrp is null or l.current_mrp<=0) as missing_or_invalid_mrp,count(*) filter(where l.current_mrp<l.current_selling_price) as mrp_below_price,count(*) filter(where l.in_stock is null) as unknown_stock,count(*) filter(where l.observed_at=l.imported_at) as observation_equals_import from store_listings l join platforms p on p.id=l.platform_id where l.data_status='LIVE' group by 1")).mappings()]
    report['history_link_mismatches']=db.execute(text("select count(*) from price_history h join store_listings l on l.id=h.store_listing_id where h.product_id is distinct from l.canonical_product_id or h.platform_id is distinct from l.platform_id")).scalar()
    after=[dict(r) for r in db.execute(text("select p.internal_code,l.source_platform,l.source_type,l.data_status,l.location,count(*),count(l.observed_at) as observed,count(l.imported_at) as imported,min(l.observed_at),max(l.observed_at) from store_listings l join platforms p on p.id=l.platform_id group by 1,2,3,4,5 order by 1")).mappings()]
    encoded=json.loads(json.dumps(after,default=str))
    # GROUP BY order within a platform is not guaranteed.
    key=lambda r:json.dumps(r,sort_keys=True)
    assert sorted(encoded,key=key)==sorted(before['listings'],key=key)
    report['listing_provenance_counts_and_timestamp_ranges_unchanged']=True
    examples={
      'live_search':compare_products(**dict(args,q='Gold Drop Sunflower',limit=2)),
      'historical_search':compare_products(**dict(args,q='Tata Salt',data_scope='HISTORICAL',limit=1)),
    }
    if examples['live_search']:
        examples['history']=product_price_history(examples['live_search'][0]['id'],False,db)
    (out/'api_examples.json').write_text(json.dumps(examples,indent=2,default=str))
    (out/'api_validation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
