#!/usr/bin/env python3
"""Validate and prepare a provider-neutral JSON feed from standard input."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import math
import sys


MAX_INPUT_BYTES = 32 * 1024 * 1024
MAX_POSTS = 1_024
MAX_METADATA_BYTES = 4_096
FIELD_BYTE_LIMITS = {
    'id': 256,
    'url': 2_048,
    'author': 512,
    'handle': 256,
    'text': 16_384,
    'created_at': 64,
}


def _read_stdin_limited():
    if hasattr(sys.stdin, 'buffer'):
        raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        if len(raw) > MAX_INPUT_BYTES:
            raise ValueError(f'feed JSON input exceeds the {MAX_INPUT_BYTES}-byte limit')
        try:
            return raw.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('feed JSON input is not UTF-8') from None
    text = sys.stdin.read(MAX_INPUT_BYTES + 1)
    try:
        if len(text.encode('utf-8')) > MAX_INPUT_BYTES:
            raise ValueError(f'feed JSON input exceeds the {MAX_INPUT_BYTES}-byte limit')
    except UnicodeEncodeError:
        raise ValueError('feed JSON input contains invalid Unicode') from None
    return text


def _check_field_bytes(index, field, value):
    try:
        byte_count = len(value.encode('utf-8'))
    except UnicodeEncodeError:
        raise ValueError(f'row {index}: {field} contains invalid Unicode') from None
    limit = FIELD_BYTE_LIMITS[field]
    if byte_count > limit:
        raise ValueError(f'row {index}: {field} exceeds the {limit}-byte limit')


def timestamp(value):
    if not isinstance(value, str) or 'T' not in value:
        raise ValueError('expected ISO-8601 timestamp with timezone')
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.utcoffset() is None:
            raise ValueError
        return dt.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError('expected ISO-8601 timestamp with timezone') from None


def main():
    parser = argparse.ArgumentParser(description='Validate, filter and deduplicate a JSON feed from stdin; write JSON to stdout.')
    parser.add_argument('--hours', type=float, default=24, help='trailing window in hours (default: 24)')
    parser.add_argument('--now', help='window end as ISO-8601 timestamp with timezone (default: current UTC time)')
    args = parser.parse_args()
    try:
        if not math.isfinite(args.hours) or args.hours <= 0:
            raise ValueError('--hours must be a positive finite number')
        now = timestamp(args.now) if args.now else datetime.now(timezone.utc)
        start = now - timedelta(hours=args.hours)
        data = json.loads(_read_stdin_limited())
        rows = data.get('posts') if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ValueError('input must be an array or an object with a posts array')
        if len(rows) > MAX_POSTS:
            raise ValueError(f'feed has {len(rows)} posts; exceeds the {MAX_POSTS}-post limit')
        selected = []
        for index, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                raise ValueError(f'row {index}: expected an object')
            for key in ('id', 'url', 'author', 'handle'):
                if key in row and (not isinstance(row[key], str) or not row[key].strip()):
                    raise ValueError(f'row {index}: {key} must be a nonempty string')
                if isinstance(row.get(key), str):
                    _check_field_bytes(index, key, row[key])
            if not (row.get('id') or row.get('url')):
                raise ValueError(f'row {index}: id or url is required')
            if not isinstance(row.get('text'), str) or not row['text'].strip():
                raise ValueError(f'row {index}: text must be a nonempty string')
            _check_field_bytes(index, 'text', row['text'])
            created_value = row.get('created_at')
            if isinstance(created_value, str):
                _check_field_bytes(index, 'created_at', created_value)
            metadata_bytes = sum(
                len(row[field].encode('utf-8'))
                for field in ('id', 'url', 'author', 'handle', 'created_at')
                if isinstance(row.get(field), str)
            )
            if metadata_bytes > MAX_METADATA_BYTES:
                raise ValueError(f'row {index}: metadata exceeds the {MAX_METADATA_BYTES}-byte limit')
            try:
                created = timestamp(created_value)
            except ValueError as exc:
                raise ValueError(f'row {index}: created_at: {exc}') from None
            normalized = {k: row[k].strip() for k in ('id', 'url', 'text', 'author', 'handle') if k in row}
            normalized['created_at'] = created.isoformat().replace('+00:00', 'Z')
            if start <= created <= now:
                selected.append((created, index, normalized))
        selected.sort(key=lambda item: (item[0], item[1]))
        ids, urls, texts, output = set(), set(), set(), []
        for _, _, row in selected:
            identity = ' '.join((row.get('author') or row.get('handle') or '').split()).casefold()
            content = (' '.join(row['text'].split()).casefold(), identity)
            if row.get('id') in ids or row.get('url') in urls or content in texts:
                continue
            if row.get('id'): ids.add(row['id'])
            if row.get('url'): urls.add(row['url'])
            texts.add(content)
            output.append(row)
        json.dump({'posts': output}, sys.stdout, ensure_ascii=False, indent=2)
        print()
    except (ValueError, OverflowError, json.JSONDecodeError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        return 2
    return 0

if __name__ == '__main__':
    sys.exit(main())
