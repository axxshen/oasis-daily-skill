import json
import subprocess
import sys
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / 'skills/oasis-daily/scripts/prepare_feed.py'

def run(data, *args):
    return subprocess.run([sys.executable, str(CLI), *args], input=data, text=True, capture_output=True)

class FeedTests(unittest.TestCase):
    def test_empty_array(self):
        result = run('[]', '--now', '2026-01-02T00:00:00Z')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {'posts': []})
    def test_window_dedupe_and_order(self):
        posts = [
            {'id': 'b', 'text': 'Second', 'author': 'B', 'created_at': '2026-01-01T23:00:00Z'},
            {'id': 'a', 'text': 'First', 'author': 'A', 'created_at': '2026-01-01T00:00:00Z'},
            {'id': 'c', 'text': ' First ', 'author': 'a', 'created_at': '2026-01-01T01:00:00Z'},
            {'id': 'd', 'text': 'old', 'created_at': '2025-12-31T23:59:59Z'},
            {'id': 'e', 'text': 'future', 'created_at': '2026-01-02T00:00:01Z'},
        ]
        result = run(json.dumps({'posts': posts}), '--now', '2026-01-02T00:00:00Z')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([p['id'] for p in json.loads(result.stdout)['posts']], ['a', 'b'])

    def test_errors_and_help(self):
        for data in ['{}', '[{}]', '[{"id":"x","text":"hi","created_at":"2026-01-01T00:00:00"}]', 'no']:
            result = run(data)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, '')
        self.assertEqual(run('[]', '--now', '2026-01-01T00:00:00').returncode, 2)
        self.assertIn('usage:', run('', '--help').stdout)
    def test_id_url_duplicates_and_custom_window(self):
        rows = [
            {'id': 'same', 'url': 'https://example.org/a', 'text': 'one', 'created_at': '2026-01-01T22:00:00Z'},
            {'id': 'same', 'text': 'two', 'created_at': '2026-01-01T23:00:00Z'},
            {'url': 'https://example.org/a', 'text': 'three', 'created_at': '2026-01-01T23:30:00Z'},
        ]
        result = run(json.dumps(rows), '--now', '2026-01-02T00:00:00Z', '--hours', '2')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)['posts']), 1)
        self.assertNotEqual(run('[]', '--hours', '0').returncode, 0)
