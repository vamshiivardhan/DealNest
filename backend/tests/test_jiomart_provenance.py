"""Offline regression checks; synthetic fixtures are never saved to PostgreSQL."""
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jiomart import sync


class JioMartProvenanceTests(unittest.TestCase):
    def test_bad_request_is_not_auth_rejection(self):
        session = Mock()
        session.get.return_value = Mock(status_code=400)
        items, status, rejected = sync.fetch_jcp_category(
            session, {'l1': 'test', 'l2': 'test', 'name': 'test'}, '')
        self.assertEqual(items, [])
        self.assertEqual(status, 400)
        self.assertFalse(rejected)

    def test_page_observation_time_is_attached(self):
        response = Mock(status_code=200)
        response.json.return_value = {
            'items': [{'uid': 'test-only', 'name': 'Test Milk 500 ml',
                       'price': {'effective': {'min': 25}, 'marked': {'min': 30}},
                       'brand': {'name': 'Test'}, 'sellable': False}],
            'page': {'has_next': False},
        }
        session = Mock()
        session.get.return_value = response
        before = datetime.utcnow()
        items, status, rejected = sync.fetch_jcp_category(
            session, {'l1': 'test', 'l2': 'test', 'name': 'test'}, '')
        self.assertEqual(status, 200)
        self.assertFalse(rejected)
        self.assertEqual(items[0]['quantity'], '500 ml')
        self.assertFalse(items[0]['in_stock'])
        self.assertLessEqual(before, items[0]['observed_at'])
        self.assertLessEqual(items[0]['observed_at'], datetime.utcnow())

    def test_reference_cli_never_defaults_to_live(self):
        with patch.object(sys, 'argv', ['sync.py', '--from-reference', '/test-only']), \
             patch.object(sync, 'load_reference_items', return_value=[]) as load, \
             patch.object(sync, 'save_items', return_value={}) as save:
            sync.main()
        load.assert_called_once_with('/test-only')
        save.assert_called_once_with([], source_type='CSV_IMPORT', data_status='HISTORICAL')


if __name__ == '__main__':
    unittest.main()
