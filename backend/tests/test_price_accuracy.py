"""Regression coverage for retailer observation and outbound identity boundaries."""
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from db.database import Base
from db.models import StoreListing
from db.upsert import upsert_platform_items
from api.integrity import retailer_link
from blinkit.sync import build_headers, LATITUDE, LONGITUDE
from dmart.sync import parse_products


def test_blinkit_location_does_not_rotate():
    for _ in range(20):
        h = build_headers('')
        assert (h['lat'], h['lon']) == (LATITUDE, LONGITUDE)


def test_missing_fetch_time_is_never_import_time():
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        upsert_platform_items(db, 'dmart', 'DMart', 'Hyderabad (500006)',
            [{'name':'Acme Salt','price':27,'mrp':40,'external_id':'1'}])
        row = db.query(StoreListing).one()
        assert row.observed_at is None
        assert row.imported_at is not None
        assert row.current_selling_price == 27


def test_links_require_exact_source_id():
    p = SimpleNamespace(slug='blinkit')
    l = SimpleNamespace(platform_uid='123',url='https://blinkit.com/prn/x/prid/123')
    assert retailer_link(l,p)[1] == 'PRODUCT_ID_MATCH'
    l.url = 'https://blinkit.com/prn/x/prid/1234'
    assert retailer_link(l,p)[0] is None
    l.url = 'https://evil.test/prn/x/prid/123'
    assert retailer_link(l,p)[0] is None
    p.slug='dmart';l.url='https://www.dmart.in/product/acme'
    assert retailer_link(l,p)[1] == 'VARIANT_UNVERIFIED'


def test_dmart_selling_price_and_fetch_scope():
    observed = datetime(2026,12,1,8)
    rows = parse_products({'_observed_at':observed,'products':[{
        'name':'Acme Salt','manufacturer':'Acme','seo_token_ntk':'acme-salt',
        'sKUs':[{'skuUniqueID':'123','name':'Acme Salt 1 kg','priceMRP':40,'priceSALE':27}]}]})
    assert rows[0]['price'] == 27 and rows[0]['mrp'] == 40
    assert rows[0]['observed_at'] == observed
    assert rows[0]['store_id'] == '10742'


def test_jiomart_exact_store_standard_price_not_range_or_coupon():
    from unittest.mock import Mock
    from jiomart import sync
    def fetch(entry):
        raw={'uid':'123','name':'Acme Salt 1 kg','price':{'effective':{'min':1}},
             'price_list':[entry]}
        response=Mock(status_code=200)
        response.json.return_value={'items':[raw],'page':{'has_next':False}}
        session=Mock();session.get.return_value=response
        return sync.fetch_jcp_category(session,{'l1':'test','l2':'test','name':'test'},'')[0]
    entry={'store_id':3767,'journey':'quickcommerce','is_sellable':True,
           'discount_meta':{'discount_price_type':'standard'},
           'price':{'effective':{'min':27,'max':27},'marked':{'min':40}}}
    item=fetch(entry)[0]
    assert item['price']==27 and item['store_id']=='3767' and item['location_verified']
    assert fetch(dict(entry,store_id=999))==[]
    assert fetch(dict(entry,discount_meta={'discount_price_type':'coupon'}))==[]
    assert fetch(dict(entry,price={'effective':{'min':20,'max':27}}))==[]
