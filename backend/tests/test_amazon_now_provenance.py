"""Offline fixtures only; no HTTP requests or PostgreSQL writes."""
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from amazon_now import sync

class AmazonNowTests(unittest.TestCase):
    def test_missing_cookie_never_requests_or_saves(self):
        with patch.object(sync, '_load_cookie', return_value=''), patch.object(sync.requests, 'Session') as session, patch.object(sync,'save_items') as save:
            with self.assertRaisesRegex(RuntimeError, 'No live request was made'):
                sync.sync_live([{'name':'test','node_id':'test'}])
            session.assert_not_called()
            save.assert_not_called()

    def test_fetch_timestamp_and_repeated_page_stop(self):
        response=Mock(status_code=200)
        response.json.return_value={'data':{'widgets':[{'template':'PRODUCT_GRID','data':{'products':[{'asin':'TEST_ONLY','title':'Test Rice 1 kg','buyingPrice':{'amount':50},'listPrice':{'amount':60},'availability':{'type':'IN_STOCK'}}]}}]}}
        session=Mock()
        session.get.return_value=response
        before=datetime.utcnow()
        with patch.object(sync.time,'sleep'):
            items=sync.fetch_category(session,{'name':'test','node_id':'test'},'test-only')
        self.assertEqual(session.get.call_count,2)
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]['quantity'],'1 kg')
        self.assertEqual(items[0]['price'],50)
        self.assertTrue(items[0]['in_stock'])
        self.assertLessEqual(before,items[0]['observed_at'])
        self.assertLessEqual(items[0]['observed_at'],datetime.utcnow())

    def test_reference_modes_are_historical(self):
        for flag,path,source in [('--from-reference','test.json','STATIC_SEED'),('--from-reference','test.csv','CSV_IMPORT'),('--from-daily-csv','test.csv','CSV_IMPORT')]:
            with self.subTest(flag=flag,path=path), patch.object(sys,'argv',['sync.py',flag,path]), patch.object(sync,'_reference_roots',return_value=[Path(path)]), patch.object(sync,'load_reference_items',return_value=[]), patch.object(sync,'save_items',return_value={}) as save:
                sync.main()
                save.assert_called_once_with([],source_type=source,data_status='HISTORICAL')

if __name__=='__main__':
    unittest.main()
