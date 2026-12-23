"""Low-footprint client for OpenAI-compatible text-embedding APIs.

Configuration is explicit: OASIS_EMBEDDINGS_URL, OASIS_EMBEDDINGS_API_KEY,
and OASIS_EMBEDDINGS_MODEL. No provider or model is assumed.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import sqlite3
import struct
import sys
import time
from pathlib import Path
from typing import Callable, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


MAX_TEXTS = 256
MAX_TEXT_BYTES = 16_384
MAX_EMBEDDING_DIMENSION = 3_072
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_CACHE_ENTRIES = 12_000
MAX_CACHE_DATABASE_BYTES = 256 * 1024 * 1024
CACHE_RETENTION_DAYS = 30
SQLITE_CACHE_KIB = 2_048
MAX_API_BATCH_SIZE = 32
CACHE_READ_CHUNK = 500
MAX_JSON_INPUT_BYTES = 16 * 1024 * 1024


class EmbeddingAPIError(RuntimeError):
    """A safe-to-display API/configuration error; never contains request secrets."""


class EmbeddingAPI:
    def __init__(
        self,
        endpoint: str,
        api_key: str,
        model: str,
        *,
        cache_path: str | Path | None = None,
        batch_size: int = 32,
        timeout: float = 30,
        max_attempts: int = 3,
        max_texts: int = MAX_TEXTS,
        max_text_bytes: int = MAX_TEXT_BYTES,
        max_embedding_dimension: int = MAX_EMBEDDING_DIMENSION,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        max_cache_entries: int = MAX_CACHE_ENTRIES,
        open_url: Callable = urlopen,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        parts = urlsplit(endpoint)
        local_http = parts.scheme == 'http' and parts.hostname in {'localhost', '127.0.0.1', '::1'}
        if parts.scheme != 'https' and not local_http:
            raise EmbeddingAPIError('remote embedding endpoints must use HTTPS')
        if not parts.hostname or not parts.path.rstrip('/').endswith('/embeddings'):
            raise EmbeddingAPIError('embedding endpoint must be a full embeddings URL')
        if parts.username or parts.password or parts.query or parts.fragment:
            raise EmbeddingAPIError('embedding endpoint must not contain credentials or query data')
        if len(endpoint.encode('utf-8')) > 1024 or len(model.encode('utf-8')) > 256:
            raise EmbeddingAPIError('embedding endpoint or model identifier exceeds its size limit')
        if not api_key or not model:
            raise EmbeddingAPIError('embedding API key and model are required')
        if '\r' in api_key or '\n' in api_key:
            raise EmbeddingAPIError('embedding API key contains invalid header characters')
        limits = {
            'max_texts': (max_texts, MAX_TEXTS),
            'max_text_bytes': (max_text_bytes, MAX_TEXT_BYTES),
            'max_embedding_dimension': (max_embedding_dimension, MAX_EMBEDDING_DIMENSION),
            'max_response_bytes': (max_response_bytes, MAX_RESPONSE_BYTES),
            'max_cache_entries': (max_cache_entries, MAX_CACHE_ENTRIES),
        }
        if any(not isinstance(value, int) or isinstance(value, bool) or value < 1 or value > maximum for value, maximum in limits.values()):
            raise EmbeddingAPIError('embedding resource limits must be positive and within supported maxima')
        if batch_size < 1 or batch_size > MAX_API_BATCH_SIZE or timeout <= 0 or max_attempts < 1:
            raise EmbeddingAPIError('batch size, timeout, and retry count must be positive and within safe limits')
        self.endpoint = endpoint
        self.api_key = api_key
        self.model = model
        self.cache_path = Path(cache_path).expanduser() if cache_path else None
        self.batch_size = batch_size
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.max_texts = max_texts
        self.max_text_bytes = max_text_bytes
        self.max_embedding_dimension = max_embedding_dimension
        self.max_response_bytes = max_response_bytes
        self.max_cache_entries = max_cache_entries
        self.open_url = open_url
        self.sleep = sleep

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, *, use_cache: bool = True) -> "EmbeddingAPI":
        env = os.environ if env is None else env
        missing = [
            name for name in (
                "OASIS_EMBEDDINGS_URL",
                "OASIS_EMBEDDINGS_API_KEY",
                "OASIS_EMBEDDINGS_MODEL",
            ) if not env.get(name)
        ]
        if missing:
            raise EmbeddingAPIError("missing required embedding settings: " + ", ".join(missing))
        try:
            batch_size = int(env.get("OASIS_EMBEDDINGS_BATCH_SIZE", "32"))
            timeout = float(env.get("OASIS_EMBEDDINGS_TIMEOUT", "30"))
            max_attempts = int(env.get("OASIS_EMBEDDINGS_MAX_ATTEMPTS", "3"))
        except ValueError:
            raise EmbeddingAPIError("embedding numeric settings are invalid") from None
        cache = env.get("OASIS_EMBEDDINGS_CACHE") or str(
            Path.home() / ".cache" / "oasis-daily" / "embeddings.sqlite3"
        )
        return cls(
            env["OASIS_EMBEDDINGS_URL"],
            env["OASIS_EMBEDDINGS_API_KEY"],
            env["OASIS_EMBEDDINGS_MODEL"],
            cache_path=cache if use_cache else None,
            batch_size=batch_size,
            timeout=timeout,
            max_attempts=max_attempts,
        )

    def embed(self, texts: Iterable[str]) -> list[list[float]]:
        try:
            values = list(itertools.islice(iter(texts), self.max_texts + 1))
        except TypeError:
            raise EmbeddingAPIError('embedding inputs must be an iterable of strings') from None
        if len(values) > self.max_texts:
            raise EmbeddingAPIError(f'embedding input exceeds the {self.max_texts}-text limit')
        if any(not isinstance(text, str) for text in values):
            raise EmbeddingAPIError('all embedding inputs must be strings')
        try:
            if any(len(text.encode('utf-8')) > self.max_text_bytes for text in values):
                raise EmbeddingAPIError(f'embedding text exceeds the {self.max_text_bytes}-byte limit')
        except UnicodeEncodeError:
            raise EmbeddingAPIError('embedding text contains invalid Unicode') from None
        if not values:
            return []

        unique = list(dict.fromkeys(values))
        hashes = {text: hashlib.sha256(text.encode("utf-8")).hexdigest() for text in unique}
        vectors = self._cache_read(hashes)
        missing = [text for text in unique if text not in vectors]
        for start in range(0, len(missing), self.batch_size):
            batch = missing[start:start + self.batch_size]
            response_vectors = self._request_batch(batch)
            if response_vectors:
                dims = {len(vector) for vector in response_vectors}
                if len(dims) != 1:
                    raise EmbeddingAPIError("embedding API returned inconsistent vector dimensions")
            vectors.update(zip(batch, response_vectors))
            self._cache_write(batch, hashes, response_vectors)

        dimensions = {len(vectors[text]) for text in unique}
        if len(dimensions) != 1:
            raise EmbeddingAPIError("cached and returned embeddings have inconsistent dimensions")
        return [vectors[text] for text in values]

    def _request_batch(self, texts: list[str]) -> list[list[float]]:
        body = json.dumps({"model": self.model, "input": texts}, ensure_ascii=False).encode("utf-8")
        request = Request(
            self.endpoint,
            data=body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        for attempt in range(self.max_attempts):
            try:
                with self.open_url(request, timeout=self.timeout) as response:
                    response_bytes = response.read(self.max_response_bytes + 1)
                if len(response_bytes) > self.max_response_bytes:
                    raise EmbeddingAPIError(f'embedding API response exceeds the {self.max_response_bytes}-byte limit')
                payload = json.loads(response_bytes.decode('utf-8'))
                return self._parse_response(payload, len(texts))
            except HTTPError as error:
                retryable = error.code == 429 or 500 <= error.code < 600
                if retryable and attempt + 1 < self.max_attempts:
                    self.sleep(self._retry_delay(error, attempt))
                    continue
                raise EmbeddingAPIError(f"embedding API returned HTTP {error.code}") from None
            except (TimeoutError, URLError):
                if attempt + 1 < self.max_attempts:
                    self.sleep(min(2 ** attempt, 30))
                    continue
                raise EmbeddingAPIError("embedding API request failed after retries") from None
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise EmbeddingAPIError("embedding API returned invalid JSON") from None
        raise EmbeddingAPIError("embedding API request failed after retries")

    @staticmethod
    def _retry_delay(error: HTTPError, attempt: int) -> float:
        try:
            delay = float(error.headers.get("Retry-After", ""))
            if math.isfinite(delay) and delay >= 0:
                return min(delay, 60)
        except (AttributeError, TypeError, ValueError):
            pass
        return min(2 ** attempt, 30)

    def _parse_response(self, payload: object, expected: int) -> list[list[float]]:
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise EmbeddingAPIError("embedding API response is missing data")
        data = payload["data"]
        if len(data) != expected:
            raise EmbeddingAPIError("embedding API returned the wrong number of vectors")
        result: list[list[float] | None] = [None] * expected
        dimensions: set[int] = set()
        for item in data:
            if not isinstance(item, dict):
                raise EmbeddingAPIError("embedding API returned a malformed vector")
            index = item.get("index")
            vector = item.get("embedding")
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < expected or result[index] is not None:
                raise EmbeddingAPIError("embedding API returned invalid vector indices")
            if not isinstance(vector, list) or not vector:
                raise EmbeddingAPIError('embedding API returned an empty or malformed vector')
            if len(vector) > self.max_embedding_dimension:
                raise EmbeddingAPIError(f'embedding dimension exceeds the {self.max_embedding_dimension}-dimension limit')
            if any(not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) for value in vector):
                raise EmbeddingAPIError("embedding API returned a non-numeric vector")
            dimensions.add(len(vector))
            result[index] = [float(value) for value in vector]
        if len(dimensions) != 1 or any(vector is None for vector in result):
            raise EmbeddingAPIError("embedding API returned incomplete or inconsistent vectors")
        return [vector for vector in result if vector is not None]

    def _cache_read(self, hashes: dict[str, str]) -> dict[str, list[float]]:
        if self.cache_path is None or not self.cache_path.exists():
            return {}
        try:
            if os.name == 'posix':
                os.chmod(self.cache_path, 0o600)
            con = sqlite3.connect(f"file:{self.cache_path.resolve()}?mode=ro", uri=True)
            try:
                con.execute(f'PRAGMA cache_size=-{SQLITE_CACHE_KIB}')
                con.execute('PRAGMA mmap_size=0')
                columns = {row[1] for row in con.execute('PRAGMA table_info(embeddings)')}
                if 'created_ts' not in columns:
                    return {}
                cutoff = time.time() - CACHE_RETENTION_DAYS * 86400
                by_hash = {}
                requested_hashes = list(dict.fromkeys(hashes.values()))
                for start in range(0, len(requested_hashes), CACHE_READ_CHUNK):
                    group = requested_hashes[start:start + CACHE_READ_CHUNK]
                    placeholders = ','.join('?' for _ in group)
                    rows = con.execute(
                        f'SELECT text_hash, dimension, vector FROM embeddings '
                        f'WHERE endpoint=? AND model=? AND created_ts>=? AND text_hash IN ({placeholders})',
                        (self.endpoint, self.model, cutoff, *group),
                    ).fetchall()
                    by_hash.update({row[0]: (row[1], row[2]) for row in rows})
            finally:
                con.close()
        except (OSError, sqlite3.Error) as error:
            raise EmbeddingAPIError(f'embedding cache is unreadable ({type(error).__name__})') from None
        result = {}
        for text, text_hash in hashes.items():
            if text_hash not in by_hash:
                continue
            dimension, blob = by_hash[text_hash]
            if not isinstance(dimension, int) or dimension < 1 or dimension > self.max_embedding_dimension or len(blob) != dimension * 4:
                raise EmbeddingAPIError('embedding cache contains a malformed or oversized vector')
            result[text] = list(struct.unpack(f'<{dimension}f', blob))
        return result

    def _cache_write(self, texts: list[str], hashes: dict[str, str], vectors: list[list[float]]) -> None:
        if self.cache_path is None or not texts:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            con = sqlite3.connect(self.cache_path)
            try:
                con.execute(f'PRAGMA cache_size=-{SQLITE_CACHE_KIB}')
                con.execute('PRAGMA mmap_size=0')
                con.execute(
                    'CREATE TABLE IF NOT EXISTS embeddings ('
                    'endpoint TEXT NOT NULL, model TEXT NOT NULL, text_hash TEXT NOT NULL, '
                    'dimension INTEGER NOT NULL, vector BLOB NOT NULL, created_ts REAL NOT NULL, '
                    'PRIMARY KEY(endpoint, model, text_hash))'
                )
                columns = {row[1] for row in con.execute('PRAGMA table_info(embeddings)')}
                if 'created_ts' not in columns:
                    return
                page_size = con.execute('PRAGMA page_size').fetchone()[0]
                current_pages = con.execute('PRAGMA page_count').fetchone()[0]
                max_pages = max(1, MAX_CACHE_DATABASE_BYTES // page_size)
                applied_max = con.execute(f'PRAGMA max_page_count={max_pages}').fetchone()[0]
                if current_pages > max_pages or applied_max > max_pages:
                    return
                con.execute('BEGIN IMMEDIATE')
                current_count = con.execute('SELECT COUNT(*) FROM embeddings').fetchone()[0]
                placeholders = ','.join('?' for _ in texts)
                existing = {
                    row[0] for row in con.execute(
                        f'SELECT text_hash FROM embeddings WHERE endpoint=? AND model=? AND text_hash IN ({placeholders})',
                        (self.endpoint, self.model, *(hashes[text] for text in texts)),
                    ).fetchall()
                }
                slots = max(0, self.max_cache_entries - current_count)
                rows_to_write = []
                for text, vector in zip(texts, vectors):
                    text_hash = hashes[text]
                    if text_hash not in existing:
                        if slots < 1:
                            continue
                        slots -= 1
                        existing.add(text_hash)
                    rows_to_write.append(
                        (self.endpoint, self.model, text_hash, len(vector), struct.pack(f'<{len(vector)}f', *vector), time.time())
                    )
                con.executemany(
                    'INSERT OR REPLACE INTO embeddings(endpoint, model, text_hash, dimension, vector, created_ts) '
                    'VALUES (?, ?, ?, ?, ?, ?)',
                    rows_to_write,
                )
                con.commit()
            finally:
                con.close()
            if os.name == 'posix':
                os.chmod(self.cache_path, 0o600)
        except (OSError, sqlite3.Error, struct.error):
            raise EmbeddingAPIError("embedding cache could not be written") from None

def prune_cache(
    cache_path: str | Path,
    *,
    retention_days: int = CACHE_RETENTION_DAYS,
    vacuum: bool = False,
    now: float | None = None,
) -> int:
    if not isinstance(retention_days, int) or isinstance(retention_days, bool) or retention_days < 1 or retention_days > 365:
        raise EmbeddingAPIError('cache retention must be between 1 and 365 days')
    if now is None:
        now = time.time()
    if not isinstance(now, (int, float)) or isinstance(now, bool) or not math.isfinite(now):
        raise EmbeddingAPIError('cache maintenance time must be finite')
    path = Path(cache_path).expanduser()
    if not path.exists():
        return 0
    deleted = 0
    con = None
    try:
        con = sqlite3.connect(path)
        con.execute(f'PRAGMA cache_size=-{SQLITE_CACHE_KIB}')
        con.execute('PRAGMA mmap_size=0')
        columns = {row[1] for row in con.execute('PRAGMA table_info(embeddings)')}
        if 'created_ts' not in columns:
            raise EmbeddingAPIError('cache schema has no timestamps; choose a fresh cache path or remove it manually')
        cutoff = float(now) - retention_days * 86400
        deleted = con.execute('DELETE FROM embeddings WHERE created_ts < ?', (cutoff,)).rowcount
        con.commit()
        if vacuum:
            con.execute('VACUUM')
    except EmbeddingAPIError:
        raise
    except (OSError, sqlite3.Error):
        if vacuum and deleted:
            raise EmbeddingAPIError('expired cache rows were deleted, but SQLite VACUUM failed') from None
        raise EmbeddingAPIError('embedding cache maintenance failed') from None
    finally:
        if con is not None:
            con.close()
    if os.name == 'posix':
        try:
            os.chmod(path, 0o600)
        except OSError:
            raise EmbeddingAPIError('embedding cache permissions could not be restricted') from None
    return deleted


def _read_stdin_limited() -> str:
    if hasattr(sys.stdin, 'buffer'):
        raw = sys.stdin.buffer.read(MAX_JSON_INPUT_BYTES + 1)
        if len(raw) > MAX_JSON_INPUT_BYTES:
            raise EmbeddingAPIError(f'embedding JSON input exceeds the {MAX_JSON_INPUT_BYTES}-byte limit')
        try:
            return raw.decode('utf-8')
        except UnicodeDecodeError:
            raise EmbeddingAPIError('embedding JSON input is not UTF-8') from None
    text = sys.stdin.read(MAX_JSON_INPUT_BYTES + 1)
    try:
        if len(text.encode('utf-8')) > MAX_JSON_INPUT_BYTES:
            raise EmbeddingAPIError(f'embedding JSON input exceeds the {MAX_JSON_INPUT_BYTES}-byte limit')
    except UnicodeEncodeError:
        raise EmbeddingAPIError('embedding JSON input contains invalid Unicode') from None
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Request embeddings or explicitly prune the local embedding cache.')
    parser.add_argument('--prune-cache', action='store_true', help='delete cache rows older than --retention-days; no API credentials are used')
    parser.add_argument('--cache-path', type=Path, help='cache SQLite file (for --prune-cache)')
    parser.add_argument('--retention-days', type=int, default=CACHE_RETENTION_DAYS)
    parser.add_argument('--vacuum', action='store_true', help='explicitly compact the cache after pruning')
    args = parser.parse_args(argv)
    try:
        if args.prune_cache:
            cache_path = args.cache_path or Path(
                os.environ.get('OASIS_EMBEDDINGS_CACHE') or Path.home() / '.cache/oasis-daily/embeddings.sqlite3'
            ).expanduser()
            deleted = prune_cache(cache_path, retention_days=args.retention_days, vacuum=args.vacuum)
            print(json.dumps({
                'deleted': deleted,
                'retention_days': args.retention_days,
                'vacuum_requested': args.vacuum,
                'cache': str(cache_path),
            }))
            return 0
        if args.cache_path is not None or args.vacuum or args.retention_days != CACHE_RETENTION_DAYS:
            raise EmbeddingAPIError('cache maintenance options require --prune-cache')
        request = json.loads(_read_stdin_limited())
        if not isinstance(request, dict) or not isinstance(request.get('texts'), list):
            raise EmbeddingAPIError('stdin JSON must be an object with a texts array')
        if len(request['texts']) > MAX_TEXTS:
            raise EmbeddingAPIError(f'embedding input exceeds the {MAX_TEXTS}-text limit')
        client = EmbeddingAPI.from_env()
        vectors = client.embed(request['texts'])
    except (json.JSONDecodeError, EmbeddingAPIError) as error:
        print(str(error), file=sys.stderr)
        return 2
    dimensions = len(vectors[0]) if vectors else 0
    print(json.dumps({'model': client.model, 'dimension': dimensions, 'embeddings': vectors}, separators=(',', ':')))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
