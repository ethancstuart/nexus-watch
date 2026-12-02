"""Saved issuer responses exercise the parsers without network access."""
import importlib
import json
from pathlib import Path
import unittest

DATA = Path(__file__).parent / 'testdata'


class AdapterTests(unittest.TestCase):
    def test_saved_responses_produce_public_evidenced_items(self):
        for row in json.loads((DATA / 'manifest.json').read_text()):
            with self.subTest(adapter=row['adapter']):
                mod = importlib.import_module('api._live.adapters.' + row['adapter'])
                items = mod.parse((DATA / row['file']).read_bytes(), row['read_at'])
                self.assertEqual(len(items), row['count'])
                for item in items:
                    self.assertIs(item['sample'], False)
                    self.assertEqual(item['provenance'], 'live')
                    self.assertEqual(item['read_at'], row['read_at'])
                    self.assertTrue(item['issuer_id'])
                    self.assertTrue(item['evidence_ids'])
                    self.assertEqual(item['kind'], 'FACT')

    def test_ai_product_guard_is_loaded(self):
        from api._live.adapters import ai_feeds
        self.assertIsNotNone(ai_feeds._LINT)
        self.assertIsNotNone(ai_feeds._guard_reason({
            'id': 'public-article', 'title': 'Buy a product',
            'source': {'url': 'https://example.test/products/device'},
        }))
