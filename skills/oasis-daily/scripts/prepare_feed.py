#!/usr/bin/env python3
"""Validate and prepare a provider-neutral JSON feed from standard input."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import math
import sys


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
        data = json.load(sys.stdin)
        rows = data.get('posts') if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ValueError('input must be an array or an object with a posts array')
        selected = []
        for index, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                raise ValueError(f'row {index}: expected an object')
            for key in ('id', 'url', 'author', 'handle'):
                if key in row and (not isinstance(row[key], str) or not row[key].strip()):
                    raise ValueError(f'row {index}: {key} must be a nonempty string')
            if not (row.get('id') or row.get('url')):
                raise ValueError(f'row {index}: id or url is required')
            if not isinstance(row.get('text'), str) or not row['text'].strip():
                raise ValueError(f'row {index}: text must be a nonempty string')
            try:
                created = timestamp(row.get('created_at'))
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
