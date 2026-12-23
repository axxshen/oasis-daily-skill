import io
import json
import subprocess
import sys
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

CLI = Path(__file__).resolve().parents[1] / 'skills/oasis-daily/scripts/prepare_feed.py'
sys.path.insert(0, str(CLI.parent))
import prepare_feed


def run_module(data, **limits):
    with ExitStack() as stack:
        for name, value in limits.items():
            stack.enter_context(patch.object(prepare_feed, name, value, create=True))
        stack.enter_context(patch('sys.argv', [str(CLI), '--now', '2026-01-02T00:00:00Z']))
        stack.enter_context(patch('sys.stdin', io.StringIO(data)))
        output = io.StringIO()
        error = io.StringIO()
        stack.enter_context(redirect_stdout(output))
        stack.enter_context(redirect_stderr(error))
        code = prepare_feed.main()
        return code, output.getvalue(), error.getvalue()


def run(data, *args):
    return subprocess.run([sys.executable, str(CLI), *args], input=data, text=True, capture_output=True)

class FeedTests(unittest.TestCase):
    def test_stdin_byte_limit_has_explicit_nonzero_failure(self):
        code, output, error = run_module('[] ', MAX_INPUT_BYTES=2)
        self.assertEqual(code, 2)
        self.assertEqual(output, '')
        self.assertIn('input exceeds', error)

    def test_post_count_limit_has_explicit_nonzero_failure(self):
        now = '2026-01-01T23:00:00Z'
        rows = [{'id': str(i), 'text': 'post', 'created_at': now} for i in range(3)]
        code, output, error = run_module(json.dumps(rows), MAX_POSTS=2)
        self.assertEqual(code, 2)
        self.assertEqual(output, '')
        self.assertIn('3 posts', error)
        self.assertIn('2-post limit', error)

    def test_supported_field_byte_limits_fail_closed(self):
        cases = {
            'id': 'i' * 257,
            'url': 'u' * 2049,
            'author': 'a' * 513,
            'handle': 'h' * 257,
            'text': 't' * 16385,
            'created_at': 'd' * 65,
        }
        defaults = {'id': 256, 'url': 2048, 'author': 512, 'handle': 256, 'text': 16384, 'created_at': 64}
        for field, value in cases.items():
            with self.subTest(field=field):
                row = {'id': 'post', 'text': 'valid text', 'created_at': '2026-01-01T23:00:00Z'}
                row[field] = value
                code, output, error = run_module(
                    json.dumps([row]), FIELD_BYTE_LIMITS=defaults,
                )
                self.assertEqual(code, 2)
                self.assertEqual(output, '')
                self.assertIn(f'row 1: {field} exceeds', error)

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
