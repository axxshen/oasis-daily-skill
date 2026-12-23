#!/usr/bin/env python3
"""Small SQLite post index with remote embeddings and opt-in retention cleanup."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import heapq
import itertools
import json
import math
import os
from pathlib import Path
import sqlite3
import struct
import sys
from typing import Iterable

from embedding_api import EmbeddingAPI, EmbeddingAPIError


DEFAULT_MAX_ENTRIES = 30_000
DEFAULT_MAX_TEXT_BYTES = 16_384
DEFAULT_MAX_EMBEDDING_DIMENSION = 3_072
DEFAULT_MAX_QUERY_BYTES = 8_192
DEFAULT_MAX_TOP_K = 100
DEFAULT_MAX_BATCH_ENTRIES = 1_024
DEFAULT_MAX_METADATA_BYTES = 4_096
MAX_DATABASE_BYTES = 1_280 * 1024 * 1024  # 1.25 GiB hard SQLite page limit
EMBED_BATCH_SIZE = 32
SQLITE_CACHE_KIB = 2_048
MAX_JSON_INPUT_BYTES = 32 * 1024 * 1024


class FeedIndexError(RuntimeError):
    """Safe-to-display feed-index error."""


def _utc_datetime(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise FeedIndexError('time must be a timezone-aware datetime')
    return value.astimezone(timezone.utc)


def _parse_timestamp(value: object) -> datetime:
    if not isinstance(value, str) or 'T' not in value:
        raise FeedIndexError('post created_at must be an ISO-8601 timestamp with timezone')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (ValueError, OverflowError):
        raise FeedIndexError('post created_at must be an ISO-8601 timestamp with timezone') from None
    if result.utcoffset() is None:
        raise FeedIndexError('post created_at must include a timezone')
    return result.astimezone(timezone.utc)


def _vector(values: object, max_dimension: int | None = None) -> list[float]:
    if not isinstance(values, (list, tuple)) or not values:
        raise FeedIndexError('embedding must be a non-empty numeric vector')
    if max_dimension is not None and len(values) > max_dimension:
        raise FeedIndexError(f'embedding dimension exceeds the {max_dimension}-dimension limit')
    if any(not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) for value in values):
        raise FeedIndexError('embedding must contain only finite numbers')
    return [float(value) for value in values]


def _pack(values: list[float]) -> bytes:
    try:
        return struct.pack(f'<{len(values)}f', *values)
    except (struct.error, OverflowError):
        raise FeedIndexError('embedding cannot be stored as float32') from None


class FeedIndex:
    """One SQLite database for posts and their vectors; cleanup is opt-in."""

    def __init__(
        self,
        db_path: str | Path,
        embedder,
        *,
        retention_days: int = 30,
        cleanup_enabled: bool = False,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        max_text_bytes: int = DEFAULT_MAX_TEXT_BYTES,
        max_embedding_dimension: int = DEFAULT_MAX_EMBEDDING_DIMENSION,
        max_query_bytes: int = DEFAULT_MAX_QUERY_BYTES,
        max_top_k: int = DEFAULT_MAX_TOP_K,
        max_batch_entries: int = DEFAULT_MAX_BATCH_ENTRIES,
        max_metadata_bytes: int = DEFAULT_MAX_METADATA_BYTES,
    ) -> None:
        limits = {
            'retention_days': retention_days,
            'max_entries': max_entries,
            'max_text_bytes': max_text_bytes,
            'max_embedding_dimension': max_embedding_dimension,
            'max_query_bytes': max_query_bytes,
            'max_top_k': max_top_k,
            'max_batch_entries': max_batch_entries,
            'max_metadata_bytes': max_metadata_bytes,
        }
        if any(not isinstance(value, int) or isinstance(value, bool) or value < 1 for value in limits.values()):
            raise FeedIndexError('retention and resource limits must be positive integers')
        maximums = {
            'max_entries': DEFAULT_MAX_ENTRIES,
            'max_text_bytes': DEFAULT_MAX_TEXT_BYTES,
            'max_embedding_dimension': DEFAULT_MAX_EMBEDDING_DIMENSION,
            'max_query_bytes': DEFAULT_MAX_QUERY_BYTES,
            'max_top_k': DEFAULT_MAX_TOP_K,
            'max_batch_entries': DEFAULT_MAX_BATCH_ENTRIES,
            'max_metadata_bytes': DEFAULT_MAX_METADATA_BYTES,
        }
        if any(limits[name] > maximum for name, maximum in maximums.items()):
            raise FeedIndexError('resource limits cannot exceed supported maxima')
        self.db_path = Path(db_path).expanduser()
        self.embedder = embedder
        self.retention_days = retention_days
        self.cleanup_enabled = cleanup_enabled
        self.max_entries = max_entries
        self.max_text_bytes = max_text_bytes
        self.max_embedding_dimension = max_embedding_dimension
        self.max_query_bytes = max_query_bytes
        self.max_top_k = max_top_k
        self.max_batch_entries = max_batch_entries
        self.max_metadata_bytes = max_metadata_bytes
        self.embedding_batch_size = EMBED_BATCH_SIZE
        self.endpoint = getattr(embedder, 'endpoint', None)
        self.model = getattr(embedder, 'model', None)
        if embedder is not None and (not isinstance(self.endpoint, str) or not isinstance(self.model, str)):
            raise FeedIndexError('embedder must expose string endpoint and model attributes')
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.execute(
                'CREATE TABLE IF NOT EXISTS posts ('
                'post_id TEXT NOT NULL, endpoint TEXT NOT NULL, model TEXT NOT NULL, '
                'created_at TEXT NOT NULL, created_ts REAL NOT NULL, handle TEXT, author TEXT, '
                'text TEXT NOT NULL, url TEXT, dimension INTEGER NOT NULL, embedding BLOB NOT NULL, '
                'PRIMARY KEY (post_id, endpoint, model))'
            )
            con.execute('CREATE INDEX IF NOT EXISTS idx_posts_recent ON posts(endpoint, model, created_ts)')
        if os.name == 'posix':
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                raise FeedIndexError('SQLite index permissions could not be restricted') from None

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path)
        try:
            con.execute(f'PRAGMA cache_size=-{SQLITE_CACHE_KIB}')
            con.execute('PRAGMA mmap_size=0')
            page_size = con.execute('PRAGMA page_size').fetchone()[0]
            current_pages = con.execute('PRAGMA page_count').fetchone()[0]
            max_pages = max(1, MAX_DATABASE_BYTES // page_size)
            applied_max = con.execute(f'PRAGMA max_page_count={max_pages}').fetchone()[0]
            if current_pages > max_pages or applied_max > max_pages:
                raise FeedIndexError('SQLite index already exceeds its configured disk-size limit; use a separate index')
        except Exception:
            con.close()
            raise
        return con

    @staticmethod
    def _normalize_post(raw: object) -> dict:
        if not isinstance(raw, dict):
            raise FeedIndexError('each post must be an object')
        post_id = raw.get('id') or raw.get('url')
        if not isinstance(post_id, str) or not post_id.strip():
            raise FeedIndexError('each post needs a non-empty id or url')
        text = raw.get('text')
        if not isinstance(text, str) or not text.strip():
            raise FeedIndexError('each post needs non-empty text')
        created = _parse_timestamp(raw.get('created_at'))
        optional = {}
        for field in ('handle', 'author', 'url'):
            value = raw.get(field)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise FeedIndexError(f'post {field} must be a non-empty string when present')
            optional[field] = value.strip() if isinstance(value, str) else None
        return {
            'post_id': post_id.strip(),
            'created_at': created.isoformat(timespec='microseconds').replace('+00:00', 'Z'),
            'created_ts': created.timestamp(),
            'handle': optional['handle'],
            'author': optional['author'],
            'text': text.strip(),
            'url': optional['url'],
        }

    def index_posts(self, posts: Iterable[dict], *, now: datetime | None = None) -> int:
        if self.embedder is None:
            raise FeedIndexError('embedding client is required for indexing')
        now_utc = _utc_datetime(now)
        try:
            raw_posts = list(itertools.islice(iter(posts), self.max_batch_entries + 1))
        except TypeError:
            raise FeedIndexError('posts must be an iterable of post objects') from None
        if len(raw_posts) > self.max_batch_entries:
            raise FeedIndexError(f'index batch exceeds the {self.max_batch_entries}-entry limit')
        rows = [self._normalize_post(post) for post in raw_posts]
        if len({row['post_id'] for row in rows}) != len(rows):
            raise FeedIndexError('duplicate post IDs must be removed before indexing')
        for row in rows:
            try:
                text_bytes = len(row['text'].encode('utf-8'))
                metadata_bytes = sum(
                    len(value.encode('utf-8'))
                    for value in (row['post_id'], row['handle'] or '', row['author'] or '', row['url'] or '', self.endpoint, self.model)
                )
            except UnicodeEncodeError:
                raise FeedIndexError('post text or metadata contains invalid Unicode') from None
            if text_bytes > self.max_text_bytes:
                raise FeedIndexError(f'post text exceeds the {self.max_text_bytes}-byte limit')
            if metadata_bytes > self.max_metadata_bytes:
                raise FeedIndexError(f'post metadata exceeds the {self.max_metadata_bytes}-byte limit')

        with self._connect() as con:
            existing_count = con.execute('SELECT COUNT(*) FROM posts').fetchone()[0]
            pending = [
                row for row in rows
                if con.execute(
                    'SELECT 1 FROM posts WHERE post_id=? AND endpoint=? AND model=?',
                    (row['post_id'], self.endpoint, self.model),
                ).fetchone() is None
            ]
        if existing_count + len(pending) > self.max_entries:
            raise FeedIndexError(f'SQLite index would exceed the {self.max_entries}-entry limit; explicitly prune or use a separate index')

        added = 0
        for offset in range(0, len(pending), self.embedding_batch_size):
            chunk = pending[offset:offset + self.embedding_batch_size]
            embed_texts = [f"@{row['handle']}: {row['text']}" if row['handle'] else row['text'] for row in chunk]
            try:
                vectors = self.embedder.embed(embed_texts)
            except Exception:
                detail = f'; {added} rows were stored and can be skipped on a safe rerun' if added else '; no posts were indexed'
                raise FeedIndexError('embedding request failed' + detail) from None
            if not isinstance(vectors, (list, tuple)) or len(vectors) != len(chunk):
                raise FeedIndexError('embedder returned the wrong number of vectors')
            normalized_vectors = [_vector(value, self.max_embedding_dimension) for value in vectors]
            dimensions = {len(value) for value in normalized_vectors}
            if len(dimensions) != 1:
                raise FeedIndexError('embedder returned inconsistent vector dimensions')
            dimension = dimensions.pop()
            if dimension > self.max_embedding_dimension:
                raise FeedIndexError(f'embedding dimension exceeds the {self.max_embedding_dimension}-dimension limit')
            payload = [
                (
                    row['post_id'], self.endpoint, self.model, row['created_at'], row['created_ts'],
                    row['handle'], row['author'], row['text'], row['url'], dimension, _pack(vector),
                )
                for row, vector in zip(chunk, normalized_vectors)
            ]
            try:
                with self._connect() as con:
                    con.execute('BEGIN IMMEDIATE')
                    to_insert = [
                        item for item in payload
                        if con.execute(
                            'SELECT 1 FROM posts WHERE post_id=? AND endpoint=? AND model=?',
                            (item[0], item[1], item[2]),
                        ).fetchone() is None
                    ]
                    current_count = con.execute('SELECT COUNT(*) FROM posts').fetchone()[0]
                    if current_count + len(to_insert) > self.max_entries:
                        raise FeedIndexError(f'SQLite index reached the {self.max_entries}-entry limit during indexing')
                    con.executemany(
                        'INSERT OR IGNORE INTO posts '
                        '(post_id, endpoint, model, created_at, created_ts, handle, author, text, url, dimension, embedding) '
                        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        to_insert,
                    )
                    added += con.total_changes
            except sqlite3.Error:
                detail = f'; {added} rows were stored and can be skipped on a safe rerun' if added else ''
                raise FeedIndexError('SQLite index write failed' + detail) from None

        if self.cleanup_enabled:
            self.cleanup_expired(now=now_utc)
        return added

    def search(
        self,
        query: str,
        *,
        top_k: int = 10,
        window_days: int | None = None,
        now: datetime | None = None,
    ) -> list[dict]:
        if self.embedder is None:
            raise FeedIndexError('embedding client is required for search')
        if not isinstance(query, str) or not query.strip():
            raise FeedIndexError('query must be non-empty text')
        try:
            query_bytes = len(query.strip().encode('utf-8'))
        except UnicodeEncodeError:
            raise FeedIndexError('query contains invalid Unicode') from None
        if query_bytes > self.max_query_bytes:
            raise FeedIndexError(f'query exceeds the {self.max_query_bytes}-byte limit')
        if not isinstance(top_k, int) or isinstance(top_k, bool) or top_k < 1 or top_k > self.max_top_k:
            raise FeedIndexError(f'top_k must be between 1 and {self.max_top_k}')
        days = self.retention_days if window_days is None else window_days
        if not isinstance(days, int) or isinstance(days, bool) or days < 1:
            raise FeedIndexError('window_days must be a positive integer')
        now_utc = _utc_datetime(now)
        cutoff = (now_utc - timedelta(days=days)).timestamp()
        with self._connect() as con:
            exists = con.execute(
                'SELECT 1 FROM posts WHERE endpoint=? AND model=? AND created_ts>=? AND created_ts<=? LIMIT 1',
                (self.endpoint, self.model, cutoff, now_utc.timestamp()),
            ).fetchone()
        if exists is None:
            return []
        try:
            queries = self.embedder.embed([query.strip()])
        except Exception:
            raise FeedIndexError('query embedding request failed') from None
        if not isinstance(queries, (list, tuple)) or len(queries) != 1:
            raise FeedIndexError('embedder returned the wrong number of query vectors')
        query_vector = _vector(queries[0], self.max_embedding_dimension)
        query_norm = math.sqrt(math.fsum(value * value for value in query_vector))
        heap = []
        sequence = 0
        with self._connect() as con:
            con.row_factory = sqlite3.Row
            cursor = con.execute(
                'SELECT post_id, created_at, created_ts, handle, author, text, url, dimension, embedding '
                'FROM posts WHERE endpoint=? AND model=? AND created_ts>=? AND created_ts<=?',
                (self.endpoint, self.model, cutoff, now_utc.timestamp()),
            )
            for row in cursor:
                dimension = row['dimension']
                if dimension != len(query_vector) or len(row['embedding']) != dimension * 4:
                    raise FeedIndexError('query and stored vector dimensions differ; rebuild the index with one model')
                stored = struct.unpack(f'<{dimension}f', row['embedding'])
                stored_norm = math.sqrt(math.fsum(value * value for value in stored))
                denominator = query_norm * stored_norm
                score = math.fsum(left * right for left, right in zip(query_vector, stored)) / denominator if denominator else 0.0
                result = {
                    'id': row['post_id'],
                    'created_at': row['created_at'],
                    'handle': row['handle'],
                    'author': row['author'],
                    'text': row['text'],
                    'url': row['url'],
                    'score': score,
                }
                sequence += 1
                item = (score, -row['created_ts'], sequence, result)
                if len(heap) < top_k:
                    heapq.heappush(heap, item)
                elif item[:3] > heap[0][:3]:
                    heapq.heapreplace(heap, item)
        return [item[3] for item in sorted(heap, key=lambda item: (-item[0], -item[1]))]

    def cleanup_expired(self, *, now: datetime | None = None) -> int:
        if not self.cleanup_enabled:
            return 0
        now_utc = _utc_datetime(now)
        cutoff = (now_utc - timedelta(days=self.retention_days)).timestamp()
        with self._connect() as con:
            cursor = con.execute('DELETE FROM posts WHERE created_ts < ?', (cutoff,))
            deleted = cursor.rowcount
        if deleted:
            try:
                with self._connect() as con:
                    con.execute('VACUUM')
                if os.name == 'posix':
                    os.chmod(self.db_path, 0o600)
            except OSError:
                raise FeedIndexError('SQLite index permissions could not be restricted after cleanup') from None
            except sqlite3.Error:
                raise FeedIndexError('expired posts were deleted, but SQLite compaction failed') from None
        return deleted

    def count_posts(self) -> int:
        with self._connect() as con:
            if self.endpoint is None or self.model is None:
                return con.execute('SELECT COUNT(DISTINCT post_id) FROM posts').fetchone()[0]
            return con.execute(
                'SELECT COUNT(DISTINCT post_id) FROM posts WHERE endpoint=? AND model=?',
                (self.endpoint, self.model),
            ).fetchone()[0]


def _read_stdin_limited() -> str:
    if hasattr(sys.stdin, 'buffer'):
        raw = sys.stdin.buffer.read(MAX_JSON_INPUT_BYTES + 1)
        if len(raw) > MAX_JSON_INPUT_BYTES:
            raise FeedIndexError(f'feed JSON input exceeds the {MAX_JSON_INPUT_BYTES}-byte limit')
        try:
            return raw.decode('utf-8')
        except UnicodeDecodeError:
            raise FeedIndexError('feed JSON input is not UTF-8') from None
    text = sys.stdin.read(MAX_JSON_INPUT_BYTES + 1)
    try:
        if len(text.encode('utf-8')) > MAX_JSON_INPUT_BYTES:
            raise FeedIndexError(f'feed JSON input exceeds the {MAX_JSON_INPUT_BYTES}-byte limit')
    except UnicodeEncodeError:
        raise FeedIndexError('feed JSON input contains invalid Unicode') from None
    return text


def _default_db_path() -> Path:
    return Path(os.environ.get('OASIS_FEED_DB', Path.home() / '.local/share/oasis-daily/feed.sqlite3')).expanduser()


def _make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='Index, search, or prune a prepared Oasis Daily feed in one SQLite database.')
    parser.add_argument('--db', type=Path, default=_default_db_path(), help='SQLite file (default: OASIS_FEED_DB or user data directory)')
    sub = parser.add_subparsers(dest='command', required=True)
    index_parser = sub.add_parser('index', help='read prepared feed JSON from stdin and index new posts')
    index_parser.add_argument('--cleanup', action='store_true', help='delete posts older than --retention-days and compact the database')
    index_parser.add_argument('--retention-days', type=int, default=30)
    search_parser = sub.add_parser('search', help='embed a query and return the most similar recent posts')
    search_parser.add_argument('--query', required=True)
    search_parser.add_argument('--top-k', type=int, default=10)
    search_parser.add_argument('--window-days', type=int, default=30)
    prune_parser = sub.add_parser('prune', help='explicitly delete expired rows and compact the database; no embedding API needed')
    prune_parser.add_argument('--retention-days', type=int, default=30)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _make_parser()
    args = parser.parse_args(argv)
    try:
        retention_days = getattr(args, 'retention_days', 30)
        if args.command == 'prune':
            index = FeedIndex(args.db, None, retention_days=retention_days, cleanup_enabled=True)
            deleted = index.cleanup_expired()
            print(json.dumps({'deleted': deleted, 'retention_days': retention_days, 'database': str(args.db)}))
            return 0
        if args.command == 'index':
            data = json.loads(_read_stdin_limited())
            posts = data.get('posts') if isinstance(data, dict) else data
            if not isinstance(posts, list):
                raise FeedIndexError('stdin JSON must be an array or an object with a posts array')
            if len(posts) > DEFAULT_MAX_BATCH_ENTRIES:
                raise FeedIndexError(f'feed contains {len(posts)} posts; exceeds the {DEFAULT_MAX_BATCH_ENTRIES}-entry limit')
            client = EmbeddingAPI.from_env(use_cache=False)
            index = FeedIndex(args.db, client, retention_days=retention_days, cleanup_enabled=args.cleanup)
            count = index.index_posts(posts)
            print(json.dumps({'indexed': count, 'cleanup_enabled': index.cleanup_enabled, 'database': str(args.db)}))
        else:
            client = EmbeddingAPI.from_env(use_cache=False)
            index = FeedIndex(args.db, client, retention_days=retention_days)
            result = index.search(args.query, top_k=args.top_k, window_days=args.window_days)
            print(json.dumps({'results': result}, ensure_ascii=False))
    except (FeedIndexError, EmbeddingAPIError, sqlite3.Error, json.JSONDecodeError) as error:
        print(str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
