"""Offline entry-point checks: no network, snapshot reads or database writes."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, mock_open, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from bigbasket import sync, seed_data

class ProvenanceTests(unittest.TestCase):
    def test_csv_entrypoint_is_historical(self):
        with patch.object(sys,'argv',['sync.py','--from-daily-csv','test-only','--location','HYDERABAD']), patch.object(sync,'load_daily_csvs',return_value=[]), patch.object(sync,'sync_database',return_value={}) as save:
            sync.main()
        save.assert_called_once_with([],location='HYDERABAD',source_type='CSV_IMPORT',data_status='HISTORICAL')

    def test_seed_entrypoint_is_historical(self):
        db=Mock()
        stats={'processed':0,'created':0,'updated':0,'price_changes':0}
        with patch.object(Path,'open',mock_open(read_data='[]')), patch.object(seed_data,'SessionLocal',return_value=db), patch.object(seed_data,'upsert_platform_items',return_value=stats) as save:
            seed_data.seed_bigbasket_data()
        self.assertEqual(save.call_args.kwargs['source_type'],'STATIC_SEED')
        self.assertEqual(save.call_args.kwargs['data_status'],'HISTORICAL')
        self.assertNotIn('observed_at',save.call_args.kwargs)
        db.close.assert_called_once()

if __name__=='__main__':
    unittest.main()
