import hashlib
import io
import json
import os
import sqlite3
import struct
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from pathlib import Path
import sys
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/oasis-daily/scripts'))
from embedding_api import EmbeddingAPI, EmbeddingAPIError, main, prune_cache


class FakeResponse:
    def __init__(self, payload):
        self.body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size=-1):
        return self.body if size < 0 else self.body[:size]


class EmbeddingAPITests(unittest.TestCase):
    def test_batches_requests_and_orders_vectors_by_response_index(self):
        calls = []

        def open_url(request, timeout):
            calls.append((request, timeout))
            body = json.loads(request.data)
            if body['input'] == ['a', 'b']:
                return FakeResponse({'data': [
                    {'index': 1, 'embedding': [2.0, 0.0]},
                    {'index': 0, 'embedding': [1.0, 0.0]},
                ]})
            return FakeResponse({'data': [{'index': 0, 'embedding': [3.0, 0.0]}]})

        client = EmbeddingAPI(
            endpoint='https://embed.example/v1/embeddings', api_key='test-secret',
            model='test-embed', batch_size=2, open_url=open_url,
        )
        result = client.embed(['a', 'b', 'c'])

        self.assertEqual(result, [[1.0, 0.0], [2.0, 0.0], [3.0, 0.0]])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][1], 30)
        self.assertEqual(calls[0][0].get_header('Authorization'), 'Bearer test-secret')

    def test_cached_texts_do_not_call_api_again(self):
        with tempfile.TemporaryDirectory() as temp:
            cache_path = Path(temp) / 'embeddings.sqlite3'
            calls = []

            def open_url(request, timeout):
                calls.append(request)
                body = json.loads(request.data)
                return FakeResponse({'data': [
                    {'index': i, 'embedding': [float(i + 1), 0.5]}
                    for i, _text in enumerate(body['input'])
                ]})

            client = EmbeddingAPI(
                endpoint='https://embed.example/v1/embeddings', api_key='key',
                model='model-a', cache_path=cache_path, open_url=open_url,
            )
            expected = client.embed(['repeat me'])
            reopened = EmbeddingAPI(
                endpoint='https://embed.example/v1/embeddings', api_key='key',
                model='model-a', cache_path=cache_path,
                open_url=lambda *_args, **_kwargs: self.fail('cache should avoid network'),
            )
            self.assertEqual(reopened.embed(['repeat me']), expected)
            self.assertEqual(len(calls), 1)
            if os.name == 'posix':
                self.assertEqual(cache_path.stat().st_mode & 0o777, 0o600)
                cache_path.chmod(0o644)
                self.assertEqual(reopened.embed(['repeat me']), expected)
                self.assertEqual(cache_path.stat().st_mode & 0o777, 0o600)

    def test_retries_http_429_and_respects_retry_after(self):
        attempts = []
        sleeps = []

        def open_url(request, timeout):
            attempts.append(request)
            if len(attempts) == 1:
                raise HTTPError(request.full_url, 429, 'Too Many Requests', {'Retry-After': '0'}, io.BytesIO(b'test-secret'))
            return FakeResponse({'data': [{'index': 0, 'embedding': [1.0]}]})

        client = EmbeddingAPI(
            endpoint='https://embed.example/v1/embeddings', api_key='test-secret',
            model='model-a', open_url=open_url, sleep=sleeps.append,
        )
        self.assertEqual(client.embed(['x']), [[1.0]])
        self.assertEqual(len(attempts), 2)
        self.assertEqual(sleeps, [0.0])

    def test_nonretryable_http_error_is_sanitized(self):
        def open_url(request, timeout):
            raise HTTPError(request.full_url, 401, 'Unauthorized', {}, io.BytesIO(b'server-secret-body'))

        client = EmbeddingAPI(
            endpoint='https://embed.example/v1/embeddings', api_key='client-secret',
            model='model', open_url=open_url,
        )
        with self.assertRaises(EmbeddingAPIError) as caught:
            client.embed(['text'])
        self.assertEqual(str(caught.exception), 'embedding API returned HTTP 401')
        self.assertNotIn('secret', str(caught.exception))

    def test_rejects_malformed_or_inconsistent_vectors(self):
        client = EmbeddingAPI(
            endpoint='https://embed.example/v1/embeddings', api_key='key', model='model',
            open_url=lambda *_args, **_kwargs: FakeResponse({'data': [
                {'index': 0, 'embedding': [1.0, 2.0]},
                {'index': 1, 'embedding': [3.0]},
            ]}),
        )
        with self.assertRaises(EmbeddingAPIError):
            client.embed(['a', 'b'])

    def test_rejects_input_count_and_utf8_text_over_limits_before_network(self):
        client = EmbeddingAPI(
            endpoint='https://embed.example/v1/embeddings', api_key='key', model='model',
            max_texts=2, max_text_bytes=4,
            open_url=lambda *_args, **_kwargs: self.fail('invalid input must not call API'),
        )
        with self.assertRaises(EmbeddingAPIError):
            client.embed(['a', 'b', 'c'])
        with self.assertRaises(EmbeddingAPIError):
            client.embed(['ééa'])

    def test_rejects_dimension_and_response_bytes_over_limits(self):
        dimension_client = EmbeddingAPI(
            endpoint='https://embed.example/v1/embeddings', api_key='key', model='model',
            max_embedding_dimension=2,
            open_url=lambda *_args, **_kwargs: FakeResponse({'data': [{'index': 0, 'embedding': [1.0, 2.0, 3.0]}]}),
        )
        with self.assertRaises(EmbeddingAPIError):
            dimension_client.embed(['x'])

        response_client = EmbeddingAPI(
            endpoint='https://embed.example/v1/embeddings', api_key='key', model='model',
            max_response_bytes=32,
            open_url=lambda *_args, **_kwargs: FakeResponse({'data': [{'index': 0, 'embedding': [1.0] * 100}]}),
        )
        with self.assertRaises(EmbeddingAPIError):
            response_client.embed(['x'])

    def test_cache_reads_only_entries_within_30_day_retention(self):
        with tempfile.TemporaryDirectory() as temp:
            cache_path = Path(temp) / 'retention.sqlite3'
            now = time.time()
            hashes = {name: hashlib.sha256(name.encode()).hexdigest() for name in ('old', 'fresh')}
            with sqlite3.connect(cache_path) as con:
                con.execute(
                    'CREATE TABLE embeddings (endpoint TEXT, model TEXT, text_hash TEXT, dimension INTEGER, vector BLOB, created_ts REAL, '
                    'PRIMARY KEY(endpoint, model, text_hash))'
                )
                con.executemany(
                    'INSERT INTO embeddings VALUES (?, ?, ?, ?, ?, ?)',
                    [
                        ('https://embed.example/v1/embeddings', 'model', hashes['old'], 2, struct.pack('<2f', 1.0, 0.0), now - 31 * 86400),
                        ('https://embed.example/v1/embeddings', 'model', hashes['fresh'], 2, struct.pack('<2f', 0.0, 1.0), now - 86400),
                    ],
                )
            client = EmbeddingAPI(
                endpoint='https://embed.example/v1/embeddings', api_key='key', model='model',
                cache_path=cache_path, open_url=lambda *_args, **_kwargs: self.fail('cache hit must not call API'),
            )
            self.assertEqual(client._cache_read(hashes), {'fresh': [0.0, 1.0]})
            with sqlite3.connect(cache_path) as con:
                self.assertEqual(con.execute('SELECT COUNT(*) FROM embeddings').fetchone()[0], 2)

    def test_explicit_cache_prune_deletes_expired_rows_and_compaction_is_opt_in(self):
        with tempfile.TemporaryDirectory() as temp:
            cache_path = Path(temp) / 'prune.sqlite3'
            now = time.time()
            with sqlite3.connect(cache_path) as con:
                con.execute(
                    'CREATE TABLE embeddings (endpoint TEXT, model TEXT, text_hash TEXT, dimension INTEGER, vector BLOB, created_ts REAL, '
                    'PRIMARY KEY(endpoint, model, text_hash))'
                )
                con.executemany(
                    'INSERT INTO embeddings VALUES (?, ?, ?, ?, ?, ?)',
                    [
                        ('e', 'm', 'old', 1, struct.pack('<f', 1.0), now - 31 * 86400),
                        ('e', 'm', 'fresh', 1, struct.pack('<f', 1.0), now - 86400),
                    ],
                )
            self.assertEqual(prune_cache(cache_path, now=now, vacuum=True), 1)
            with sqlite3.connect(cache_path) as con:
                self.assertEqual(con.execute('SELECT text_hash FROM embeddings').fetchall(), [('fresh',)])

    def test_prune_cache_cli_requires_no_provider_or_api_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            cache_path = Path(temp) / 'cli-prune.sqlite3'
            now = time.time()
            with sqlite3.connect(cache_path) as con:
                con.execute(
                    'CREATE TABLE embeddings (endpoint TEXT, model TEXT, text_hash TEXT, dimension INTEGER, vector BLOB, created_ts REAL, '
                    'PRIMARY KEY(endpoint, model, text_hash))'
                )
                con.execute(
                    'INSERT INTO embeddings VALUES (?, ?, ?, ?, ?, ?)',
                    ('e', 'm', 'old', 1, struct.pack('<f', 1.0), now - 31 * 86400),
                )
            with patch('embedding_api.EmbeddingAPI.from_env', side_effect=AssertionError('cache prune must not load provider settings')):
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main(['--prune-cache', '--cache-path', str(cache_path)]), 0)
            result = json.loads(output.getvalue())
            self.assertEqual(result['deleted'], 1)
            self.assertFalse(result['vacuum_requested'])

    def test_cache_file_size_limit_is_enforced(self):
        with tempfile.TemporaryDirectory() as temp, patch('embedding_api.MAX_CACHE_DATABASE_BYTES', 16 * 1024):
            cache_path = Path(temp) / 'small.sqlite3'
            client = EmbeddingAPI(
                endpoint='https://embed.example/v1/embeddings', api_key='key', model='model',
                cache_path=cache_path,
                open_url=lambda *_args, **_kwargs: FakeResponse({'data': [{'index': 0, 'embedding': [1.0] * 3072}]}),
            )
            with self.assertRaises(EmbeddingAPIError):
                client.embed(['synthetic'])
            self.assertLessEqual(cache_path.stat().st_size, 16 * 1024)

    def test_cache_entry_limit_bounds_new_cache_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            cache_path = Path(temp) / 'bounded.sqlite3'
            client = EmbeddingAPI(
                endpoint='https://embed.example/v1/embeddings', api_key='key', model='model',
                cache_path=cache_path, max_cache_entries=2,
                open_url=lambda request, timeout: FakeResponse({'data': [
                    {'index': i, 'embedding': [float(i), 1.0]} for i, _text in enumerate(json.loads(request.data)['input'])
                ]}),
            )
            self.assertEqual(len(client.embed(['a', 'b', 'c'])), 3)
            with sqlite3.connect(cache_path) as con:
                self.assertEqual(con.execute('SELECT COUNT(*) FROM embeddings').fetchone()[0], 2)

    def test_empty_input_makes_no_request(self):
        client = EmbeddingAPI(
            endpoint='https://embed.example/v1/embeddings', api_key='key', model='model',
            open_url=lambda *_args, **_kwargs: self.fail('empty input must not call API'),
        )
        self.assertEqual(client.embed([]), [])

    def test_from_env_requires_explicit_endpoint_key_and_model(self):
        with self.assertRaises(EmbeddingAPIError):
            EmbeddingAPI.from_env({})

    def test_from_env_can_disable_separate_cache_for_shared_index_db(self):
        env = {
            'OASIS_EMBEDDINGS_URL': 'https://embed.example/v1/embeddings',
            'OASIS_EMBEDDINGS_API_KEY': 'key',
            'OASIS_EMBEDDINGS_MODEL': 'model',
        }
        client = EmbeddingAPI.from_env(env, use_cache=False)
        self.assertIsNone(client.cache_path)

    def test_rejects_plain_http_remote_endpoint(self):
        with self.assertRaises(EmbeddingAPIError):
            EmbeddingAPI(endpoint='http://api.example/v1/embeddings', api_key='key', model='model')

    def test_rejects_newlines_in_api_key(self):
        with self.assertRaises(EmbeddingAPIError):
            EmbeddingAPI(endpoint='https://embed.example/v1/embeddings', api_key='key\nInjected: yes', model='model')
    def test_cli_rejects_oversized_json_before_loading_api_settings(self):
        import contextlib
        with patch('embedding_api.MAX_JSON_INPUT_BYTES', 4), \
             patch('sys.stdin', io.StringIO('{"texts":[]}')), \
             patch('embedding_api.EmbeddingAPI.from_env', side_effect=AssertionError('API configuration must not be loaded')):
            with redirect_stderr(io.StringIO()) as error_output:
                self.assertEqual(main([]), 2)
        self.assertIn('input exceeds', error_output.getvalue())


if __name__ == '__main__':
    unittest.main()
