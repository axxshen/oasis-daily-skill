import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/oasis-daily/scripts'))
from feed_index import FeedIndex, FeedIndexError, main


class FakeEmbedder:
    endpoint = 'https://synthetic.invalid/v1/embeddings'
    model = 'synthetic-2d'

    def __init__(self):
        self.calls = []

    def embed(self, texts):
        texts = list(texts)
        self.calls.append(texts)
        result = []
        for text in texts:
            if text == 'topic':
                result.append([1.0, 0.0])
            elif 'partial' in text:
                result.append([0.8, 0.2])
            elif 'match' in text:
                result.append([1.0, 0.0])
            else:
                result.append([0.0, 1.0])
        return result


def post(post_id, text, created_at, handle='alice'):
    return {
        'id': post_id,
        'text': text,
        'handle': handle,
        'url': f'https://x.example/{post_id}',
        'created_at': created_at.isoformat().replace('+00:00', 'Z'),
    }


class FeedIndexTests(unittest.TestCase):
    def test_indexes_once_and_searches_by_cosine_similarity(self):
        now = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            embedder = FakeEmbedder()
            index = FeedIndex(Path(temp) / 'feed.sqlite3', embedder)
            rows = [
                post('p1', 'match post', now - timedelta(hours=1)),
                post('p2', 'unrelated post', now - timedelta(hours=2), 'bob'),
                post('p3', 'partial match', now - timedelta(hours=3), 'cara'),
            ]

            self.assertEqual(index.index_posts(rows, now=now), 3)
            calls_after_first_index = len(embedder.calls)
            self.assertEqual(index.index_posts(rows, now=now), 0)
            self.assertEqual(len(embedder.calls), calls_after_first_index)

            result = index.search('topic', top_k=2, now=now)
            self.assertEqual([item['id'] for item in result], ['p1', 'p3'])
            self.assertGreater(result[0]['score'], result[1]['score'])
            self.assertEqual(result[0]['url'], 'https://x.example/p1')

    def test_cli_indexes_and_searches_synthetic_json_without_network(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / 'feed.sqlite3'
            embedder = FakeEmbedder()
            payload = json.dumps([post('cli-post', 'match from cli', now - timedelta(minutes=5))])
            with patch('feed_index.EmbeddingAPI.from_env', return_value=embedder):
                with patch('sys.stdin', io.StringIO(payload)), redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main(['--db', str(db_path), 'index']), 0)
                indexed = json.loads(output.getvalue())
                self.assertEqual(indexed['indexed'], 1)
                self.assertFalse(indexed['cleanup_enabled'])

                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main(['--db', str(db_path), 'search', '--query', 'topic']), 0)
                results = json.loads(output.getvalue())['results']
                self.assertEqual([item['id'] for item in results], ['cli-post'])

    def test_cli_prunes_expired_rows_without_embedding_configuration(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / 'feed.sqlite3'
            index = FeedIndex(db_path, FakeEmbedder())
            index.index_posts([
                post('new', 'match new', now - timedelta(days=1)),
                post('old', 'match old', now - timedelta(days=31)),
            ], now=now)
            with patch('feed_index.EmbeddingAPI.from_env', side_effect=AssertionError('prune must not create an API client')):
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main(['--db', str(db_path), 'prune', '--retention-days', '30']), 0)
            self.assertEqual(json.loads(output.getvalue())['deleted'], 1)
            self.assertEqual(index.count_posts(), 1)

    def test_indexing_chunks_embedding_requests_at_32(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            embedder = FakeEmbedder()
            index = FeedIndex(Path(temp) / 'feed.sqlite3', embedder)
            rows = [post(f'p{i}', 'match post', now) for i in range(33)]
            self.assertEqual(index.index_posts(rows, now=now), 33)
            self.assertEqual([len(batch) for batch in embedder.calls], [32, 1])

    def test_metadata_limit_rejects_before_embedding(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            embedder = FakeEmbedder()
            index = FeedIndex(Path(temp) / 'feed.sqlite3', embedder, max_metadata_bytes=10)
            with self.assertRaises(FeedIndexError):
                index.index_posts([post('long-post-id', 'match', now)], now=now)
            self.assertEqual(embedder.calls, [])

    def test_index_posts_bounds_iterable_consumption(self):
        now = datetime.now(timezone.utc)
        seen = []

        def endless_posts():
            value = 0
            while True:
                seen.append(value)
                yield post(f'p{value}', 'match post', now)
                value += 1

        with tempfile.TemporaryDirectory() as temp:
            embedder = FakeEmbedder()
            index = FeedIndex(Path(temp) / 'feed.sqlite3', embedder, max_batch_entries=2)
            with self.assertRaises(FeedIndexError):
                index.index_posts(endless_posts(), now=now)
            self.assertEqual(len(seen), 3)
            self.assertEqual(embedder.calls, [])

    def test_index_cli_rejects_oversized_stdin_before_api_settings(self):
        with tempfile.TemporaryDirectory() as temp, patch('feed_index.MAX_JSON_INPUT_BYTES', 2):
            db_path = Path(temp) / 'synthetic.sqlite3'
            with patch('sys.stdin', io.StringIO('[] ')), \
                 patch('feed_index.EmbeddingAPI.from_env', side_effect=AssertionError('API must not be loaded')), \
                 redirect_stderr(io.StringIO()) as error_output:
                self.assertEqual(main(['--db', str(db_path), 'index']), 2)
            self.assertIn('input exceeds', error_output.getvalue())
            self.assertFalse(db_path.exists())

    def test_sqlite_page_limit_rejects_growth_without_partial_chunk_commit(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as temp, patch('feed_index.MAX_DATABASE_BYTES', 32 * 1024):
            db_path = Path(temp) / 'feed.sqlite3'
            index = FeedIndex(db_path, FakeEmbedder(), max_text_bytes=2048)
            rows = [post(f'p{i}', 'x' * 1024, now) for i in range(20)]
            with self.assertRaises(FeedIndexError):
                index.index_posts(rows, now=now)
            self.assertLessEqual(db_path.stat().st_size, 32 * 1024)
            self.assertEqual(index.count_posts(), 0)

    def test_sqlite_connection_uses_bounded_page_cache_and_no_mmap(self):
        with tempfile.TemporaryDirectory() as temp:
            index = FeedIndex(Path(temp) / 'feed.sqlite3', FakeEmbedder())
            with index._connect() as con:
                self.assertEqual(con.execute('PRAGMA cache_size').fetchone()[0], -2048)
                self.assertEqual(con.execute('PRAGMA mmap_size').fetchone()[0], 0)

    def test_entry_limit_rejects_batch_before_embedding(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            embedder = FakeEmbedder()
            index = FeedIndex(Path(temp) / 'feed.sqlite3', embedder, max_entries=1)
            with self.assertRaises(FeedIndexError):
                index.index_posts([
                    post('one', 'match one', now),
                    post('two', 'match two', now),
                ], now=now)
            self.assertEqual(embedder.calls, [])
            self.assertEqual(index.count_posts(), 0)

    def test_utf8_post_content_limit_rejects_before_embedding(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            embedder = FakeEmbedder()
            index = FeedIndex(Path(temp) / 'feed.sqlite3', embedder, max_text_bytes=4)
            with self.assertRaises(FeedIndexError):
                index.index_posts([post('long', 'ééa', now)], now=now)
            self.assertEqual(embedder.calls, [])

    def test_embedding_dimension_limit_is_enforced(self):
        now = datetime.now(timezone.utc)

        class ThreeDimensionEmbedder(FakeEmbedder):
            def embed(self, texts):
                self.calls.append(list(texts))
                return [[1.0, 0.0, 0.0] for _ in texts]

        with tempfile.TemporaryDirectory() as temp:
            index = FeedIndex(Path(temp) / 'feed.sqlite3', ThreeDimensionEmbedder(), max_embedding_dimension=2)
            with self.assertRaises(FeedIndexError):
                index.index_posts([post('wide', 'match', now)], now=now)
            self.assertEqual(index.count_posts(), 0)

    def test_query_and_top_k_limits_are_enforced(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            embedder = FakeEmbedder()
            index = FeedIndex(Path(temp) / 'feed.sqlite3', embedder, max_query_bytes=4, max_top_k=2)
            index.index_posts([post('p1', 'match', now)], now=now)
            with self.assertRaises(FeedIndexError):
                index.search('ééa', now=now)
            with self.assertRaises(FeedIndexError):
                index.search('q', top_k=3, now=now)
            self.assertEqual(len(embedder.calls), 1)

    def test_database_file_is_private_on_posix(self):
        if os.name != 'posix':
            self.skipTest('POSIX file modes are not available')
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / 'feed.sqlite3'
            FeedIndex(db_path, FakeEmbedder())
            self.assertEqual(db_path.stat().st_mode & 0o777, 0o600)

    def test_search_uses_30_day_window_without_deleting_old_rows(self):
        now = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            index = FeedIndex(Path(temp) / 'feed.sqlite3', FakeEmbedder())
            rows = [
                post('new', 'match new', now - timedelta(days=2)),
                post('old', 'match old', now - timedelta(days=31)),
            ]
            index.index_posts(rows, now=now)

            self.assertEqual([item['id'] for item in index.search('topic', now=now)], ['new'])
            self.assertEqual(index.count_posts(), 2)

    def test_cleanup_is_disabled_by_default_and_opt_in_cleanup_prunes(self):
        now = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / 'feed.sqlite3'
            rows = [
                post('new', 'match new', now - timedelta(days=2)),
                post('old', 'match old', now - timedelta(days=31)),
            ]
            disabled = FeedIndex(db_path, FakeEmbedder())
            disabled.index_posts(rows, now=now)
            self.assertEqual(disabled.cleanup_expired(now=now), 0)
            self.assertEqual(disabled.count_posts(), 2)

            enabled = FeedIndex(db_path, FakeEmbedder(), cleanup_enabled=True)
            if os.name == 'posix':
                os.chmod(db_path, 0o644)
            self.assertEqual(enabled.cleanup_expired(now=now), 1)
            if os.name == 'posix':
                self.assertEqual(db_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(enabled.count_posts(), 1)
            self.assertEqual([item['id'] for item in enabled.search('topic', now=now)], ['new'])

    def test_rejects_bad_rows_before_embedding(self):
        now = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            embedder = FakeEmbedder()
            index = FeedIndex(Path(temp) / 'feed.sqlite3', embedder)
            with self.assertRaises(FeedIndexError):
                index.index_posts([{'id': 'bad', 'text': '', 'created_at': now.isoformat()}], now=now)
            self.assertEqual(embedder.calls, [])
            self.assertEqual(index.count_posts(), 0)

    def test_rejects_query_vector_dimension_mismatch(self):
        now = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / 'feed.sqlite3'
            index = FeedIndex(db_path, FakeEmbedder())
            index.index_posts([post('p1', 'match post', now)], now=now)

            class WrongDimensionEmbedder(FakeEmbedder):
                def embed(self, texts):
                    self.calls.append(list(texts))
                    return [[1.0, 0.0, 0.0] for _ in texts]

            wrong = FeedIndex(db_path, WrongDimensionEmbedder())
            with self.assertRaises(FeedIndexError):
                wrong.search('topic', now=now)


if __name__ == '__main__':
    unittest.main()
