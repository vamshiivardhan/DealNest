"""API integrity tests using isolated SQLite data, never production records."""
import sys
import unittest
import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from db.database import Base, get_db
from db.models import Platform, Product, StoreListing, PriceHistory
from db.upsert import upsert_platform_items, _parse_observed_at
from api.main import app, compare_products, product_price_history
from api.integrity import pack_key

class IntegrityTests(unittest.TestCase):
    def test_timezone_observation_is_converted_to_utc(self):
        self.assertEqual(_parse_observed_at('2026-12-01T15:30:00+05:30'),datetime(2026,12,1,10))

    def test_inconsistent_history_links_are_excluded(self):
        listing=self.add()
        other=Product(name='Other product');self.db.add(other);self.db.flush()
        self.db.add(PriceHistory(store_listing_id=listing.id,product_id=other.id,
                    platform_id=listing.platform_id,selling_price=999,is_synthetic=False,
                    source_platform='dmart',source_type='LIVE',data_status='LIVE',
                    observed_at=self.now-timedelta(hours=1),imported_at=self.now,
                    location=listing.location,store_id=listing.store_id))
        self.db.commit()
        self.assertEqual(product_price_history(other.id,False,self.db)['platforms'],[])
        self.assertIsNone(self.compare()[0]['offers'][0]['previous_price'])

    def setUp(self):
        self.engine=create_engine('sqlite:///:memory:', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db=sessionmaker(bind=self.engine)()
        self.now=datetime.utcnow()
        self.product=Product(name='Acme Salt',brand='Acme',quantity='1 kg')
        self.db.add(self.product)
        self.db.flush()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def add(self,slug='dmart',uid=None,**kwargs):
        platform=self.db.query(Platform).filter_by(slug=slug).first()
        if platform is None:
            platform=Platform(name=slug,slug=slug);self.db.add(platform);self.db.flush()
        values=dict(canonical_product_id=self.product.id,platform_id=platform.id,platform_uid=uid or slug,
                    raw_title='Acme Salt',source_brand='Acme',source_quantity='1 kg',current_selling_price=30,
                    current_mrp=40,in_stock=True,url='https://example.test/item',location='Hyderabad (500006)',
                    store_id=slug+'-store',location_verified=True,source_platform=slug,source_type='LIVE',
                    data_status='LIVE',observed_at=self.now-timedelta(minutes=5),imported_at=self.now,
                    last_updated=self.now)
        values.update(kwargs); listing=StoreListing(**values);self.db.add(listing);self.db.commit();return listing

    def compare(self,**kwargs):
        args=dict(q=None,search=None,location=None,platform=None,platform_id=None,multi_store_only=False,
                  min_stores=None,sort='lowest_price',limit=2500,skip=0,db=self.db)
        args.update(kwargs);return compare_products(**args)

    def test_live_historical_separation_and_retailer_gate(self):
        self.add();self.add('bigbasket',source_type='CSV_IMPORT',data_status='HISTORICAL',observed_at=None)
        self.add('unverified-retailer') # unverified claim must not become LIVE
        self.assertEqual(len(self.compare()),1)
        rows=self.compare(data_scope='ALL')
        self.assertEqual({r['data_status'] for r in rows},{'LIVE','HISTORICAL','UNAVAILABLE'})
        self.assertTrue(all(len({o['data_status'] for o in r['offers']})==1 for r in rows))
        hist=self.compare(data_scope='HISTORICAL')[0]
        self.assertIsNone(hist['lowest_price'])

    def test_search_keeps_all_exact_offers_and_cart_identity(self):
        self.add(raw_title='Acme Iodised Salt')
        self.add('jiomart', raw_title='Acme Iodized Salt')
        row = self.compare()[0]
        result = self.compare(q='iodised', min_stores=2)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['comparison_key'], row['comparison_key'])
        self.assertEqual(result[0]['matched_store_count'], 2)

    def test_equivalent_pack_and_different_pack(self):
        self.add();self.add('jiomart',source_quantity='1000 g',current_selling_price=25)
        rows=self.compare(multi_store_only=True)
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['lowest_price'],25)
        self.add('blinkit',source_quantity='500 g')
        rows=self.compare();self.assertEqual(len(rows),2)
        self.assertEqual(pack_key('0.5 kg'),pack_key('500 g'))
        self.assertNotEqual(pack_key('2 x 500 g'),pack_key('1 kg'))
        self.assertNotEqual(pack_key('500 ml'),pack_key('500 g'))

    def test_variants_and_brands_never_fuzzy_matched(self):
        self.add(raw_title='Acme Salted Butter');self.add('jiomart',raw_title='Acme Unsalted Butter')
        self.assertEqual(self.compare(multi_store_only=True),[])
        self.add('blinkit',source_brand='Other',raw_title='Other Salted Butter')
        self.assertEqual(len(self.compare()),3)

    def test_uncertain_canonical_pack_not_source_evidence(self):
        self.add(source_quantity=None);self.add('jiomart',source_quantity=None)
        rows=self.compare();self.assertEqual(len(rows),2)
        self.assertTrue(all(r['offers'][0]['match_status']=='UNCERTAIN' for r in rows))
        self.assertEqual(self.compare(multi_store_only=True),[])

    def test_conflicting_title_quantity(self):
        self.add(raw_title='Acme Salt 500 g',source_quantity='1 kg')
        offer=self.compare()[0]['offers'][0]
        self.assertIn('conflicting_source_pack',offer['integrity_issues'])
        self.assertFalse(offer['comparison_eligible'])

    def test_locations_stores_and_blinkit_pool(self):
        self.add();self.add('jiomart',location='Hyderabad (500028)')
        self.assertEqual(len(self.compare()),1)
        self.assertEqual(len(self.compare(location='all locations')),2)
        self.assertEqual(self.compare(location='all locations',multi_store_only=True),[])
        self.add('blinkit',location_verified=None,store_id=None)
        offer=next(o for r in self.compare() for o in r['offers'] if o['platform_slug']=='blinkit')
        self.assertIn('rotating_location_pool_not_preserved',offer['integrity_issues'])
        self.assertFalse(offer['comparison_eligible'])

    def test_multiple_dark_stores_not_collapsed(self):
        self.add(uid='same',store_id='store-a');self.add(uid='same',store_id='store-b')
        row=self.compare()[0];self.assertEqual(len(row['offers']),2)
        self.assertIsNone(row['lowest_price'])
        self.assertEqual(len(self.compare(store_id='store-a')[0]['offers']),1)

    def test_missing_future_timestamps_and_source_mismatch(self):
        self.add(observed_at=None)
        self.add('jiomart',observed_at=self.now+timedelta(days=1))
        self.add('blinkit',source_platform='dmart')
        self.assertEqual(self.compare(),[])
        self.assertTrue(all(r['data_status']=='UNAVAILABLE' for r in self.compare(data_scope='ALL')))

    def test_stale_is_not_freshened_by_import_or_last_updated(self):
        self.add(observed_at=self.now-timedelta(days=2),last_updated=self.now,imported_at=self.now)
        self.assertEqual(self.compare(),[])
        row=self.compare(include_stale=True)[0]
        self.assertTrue(row['offers'][0]['is_stale']);self.assertIsNone(row['lowest_price'])
        self.assertEqual(row['data_status'],'LIVE')

    def test_duplicate_uid_uses_observation_not_import(self):
        self.add(uid='same',observed_at=self.now-timedelta(hours=2),current_selling_price=10)
        self.add(uid='same',observed_at=self.now-timedelta(hours=1),current_selling_price=20,last_updated=None)
        self.assertEqual(self.compare()[0]['offers'][0]['current_price'],20)

    def test_prices_stock_discount_missing_delivery(self):
        self.add(current_selling_price=30,current_mrp=40,in_stock=False)
        row=self.compare()[0];self.assertIsNone(row['lowest_price'])
        self.assertEqual(row['offers'][0]['discount_percent'],25)
        self.assertIsNone(row['offers'][0]['delivery_charge'])
        self.add('jiomart',current_mrp=20)
        offer=next(o for r in self.compare() for o in r['offers'] if o['platform_slug']=='jiomart')
        self.assertIsNone(offer['discount_percent'])

    def test_history_synthetic_location_and_previous_price_isolation(self):
        listing=self.add()
        for value,synthetic,location,source,status in [(999,True,listing.location,'STATIC_SEED','HISTORICAL'),(80,False,'Elsewhere','LIVE','LIVE'),(70,False,listing.location,'CSV_IMPORT','HISTORICAL'),(40,False,listing.location,'LIVE','LIVE')]:
            self.db.add(PriceHistory(store_listing_id=listing.id,product_id=self.product.id,platform_id=listing.platform_id,selling_price=value,mrp=value,
                         source_platform='dmart',source_type=source,data_status=status,is_synthetic=synthetic,
                         observed_at=self.now-timedelta(hours=1),imported_at=self.now,recorded_at=self.now-timedelta(hours=1),location=location,store_id=listing.store_id))
        self.db.commit()
        self.assertEqual(self.compare()[0]['offers'][0]['previous_price'],40)
        result=product_price_history(self.product.id,False,self.db)
        self.assertEqual(sum(len(s['history']) for s in result['platforms']),3)
        self.assertTrue(all(len({p['data_status'] for p in s['history']})==1 for s in result['platforms']))
        result=product_price_history(self.product.id,False,self.db,data_scope='LIVE',location=listing.location)
        self.assertEqual([p['price'] for s in result['platforms'] for p in s['history']],[40])

    def test_upsert_preserves_scope_source_evidence_and_stale_live(self):
        item={'name':'Acme Salt','brand':'Acme','quantity':'1 kg','price':30,'external_id':'uid',
              'store_id':'A','location_verified':True,'observed_at':self.now,'url':'https://example.test/'}
        upsert_platform_items(self.db,'dmart','DMart','Hyderabad (500006)',[item])
        upsert_platform_items(self.db,'dmart','DMart','Hyderabad (500028)',[dict(item,price=40)])
        rows=self.db.query(StoreListing).all();self.assertEqual(len(rows),2)
        self.assertTrue(all(r.source_quantity=='1 kg' and r.source_brand=='Acme' for r in rows))
        stats=upsert_platform_items(self.db,'dmart','DMart','Hyderabad (500006)',[dict(item,price=1,observed_at=self.now-timedelta(hours=2))])
        self.assertEqual(stats['skipped_stale'],1)
        self.assertEqual(self.db.query(StoreListing).filter_by(location='Hyderabad (500006)').one().current_selling_price,30)

    def test_http_routes_defaults_validation_and_serialization(self):
        self.add()
        self.add('bigbasket', source_type='CSV_IMPORT', data_status='HISTORICAL', observed_at=None)
        async def request(path, query=b''):
            messages=[]
            async def receive():
                return {'type':'http.request','body':b'', 'more_body':False}
            async def send(message):
                messages.append(message)
            scope={'type':'http','asgi':{'version':'3.0'},'http_version':'1.1','method':'GET',
                   'scheme':'http','path':path,'raw_path':path.encode(),'query_string':query,
                   'root_path':'','headers':[], 'client':('127.0.0.1',123), 'server':('test',80)}
            await app(scope,receive,send)
            return messages[0]['status'],json.loads(b''.join(m.get('body',b'') for m in messages[1:]))
        app.dependency_overrides[get_db]=lambda:self.db
        try:
            for path in ['/api/v1/products/compare','/deals','/api/v1/products/search']:
                status,body=asyncio.run(request(path))
                self.assertEqual(status,200)
                self.assertEqual(len(body),1)
                self.assertEqual(body[0]['offers'][0]['platform_slug'],'dmart')
                self.assertIsInstance(body[0]['offers'][0]['observed_at'],str)
            status,body=asyncio.run(request('/products/compare',b'data_scope=HISTORICAL'))
            self.assertEqual(body[0]['offers'][0]['platform_slug'],'bigbasket')
            status,_=asyncio.run(request('/products/compare',b'max_age_seconds=-1'))
            self.assertEqual(status,422)
            status,_=asyncio.run(request('/products/compare',b'data_scope=FAKE'))
            self.assertEqual(status,422)
        finally:
            app.dependency_overrides.clear()

if __name__=='__main__':
    unittest.main()
