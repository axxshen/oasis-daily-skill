import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/oasis-daily/scripts'))
from x_fetch import XFetchClient, XFetchError


def response_for_user(user_id, handle):
    return {'data': {'user': {'result': {
        'rest_id': user_id,
        'legacy': {'name': handle, 'screen_name': handle},
    }}}}


def response_for_tweets(items):
    entries = []
    for tweet_id, handle, text, created_at in items:
        entries.append({
            'entryId': 'tweet-' + tweet_id,
            'content': {'itemContent': {'tweet_results': {'result': {
                'legacy': {
                    'id_str': tweet_id,
                    'full_text': text,
                    'created_at': created_at,
                    'entities': {'urls': []},
                },
                'core': {'user_results': {'result': {'legacy': {'screen_name': handle}}}},
            }}}},
        })
    return {'data': {'user': {'result': {'timeline_v2': {'timeline': {
        'instructions': [{'type': 'TimelineAddEntries', 'entries': entries}]
    }}}}}}


class XFetchTests(unittest.TestCase):
    def test_fetches_authorized_handle_and_normalizes_recent_tweets(self):
        calls = []
        now = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
        def transport(method, url, *, headers, cookies, params=None, timeout):
            calls.append((method, url, headers, cookies, params))
            if url == 'https://x.com':
                return 200, {'set-cookie': 'ct0=synthetic-csrf'}, b''
            if url.endswith('/UserByScreenName'):
                return 200, {}, json.dumps(response_for_user('42', 'synthetic')).encode()
            if url.endswith('/UserTweets'):
                return 200, {}, json.dumps(response_for_tweets([
                    ('100', 'synthetic', 'recent synthetic post', 'Tue Dec 23 11:00:00 +0000 2026'),
                    ('99', 'synthetic', 'old post', 'Mon Dec 22 10:00:00 +0000 2026'),
                ])).encode()
            raise AssertionError('unexpected URL ' + url)

        client = XFetchClient('synthetic-auth-cookie', transport=transport)
        result = client.fetch_handles(['synthetic'], now=now, window_hours=24)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['handle'], 'synthetic')
        self.assertEqual(result[0]['text'], 'recent synthetic post')
        self.assertEqual(result[0]['url'], 'https://x.com/synthetic/status/100')
        self.assertEqual(len(calls), 3)
        self.assertNotIn('synthetic-auth-cookie', repr(result))

    def test_requires_auth_token_before_any_transport(self):
        called = []
        client = XFetchClient('', transport=lambda *args, **kwargs: called.append(args))
        with self.assertRaises(XFetchError):
            client.fetch_handles(['synthetic'])
        self.assertEqual(called, [])

    def test_rejects_unbounded_handle_batches_before_transport(self):
        called = []
        client = XFetchClient('synthetic-auth-cookie', max_handles=2,
                              transport=lambda *args, **kwargs: called.append(args))
        with self.assertRaises(XFetchError):
            client.fetch_handles(['a', 'b', 'c'])
        self.assertEqual(called, [])

    def test_infinite_handle_iterable_is_consumed_only_to_limit_plus_one(self):
        consumed = []
        def forever():
            index = 0
            while True:
                value = 'acct' + str(index)
                consumed.append(value)
                yield value
                index += 1
        client = XFetchClient('synthetic-auth-cookie', max_handles=2,
                              transport=lambda *args, **kwargs: self.fail('must reject before request'))
        with self.assertRaises(XFetchError):
            client.fetch_handles(forever())
        self.assertEqual(len(consumed), 3)

    def test_retries_one_rate_limited_request_without_leaking_session(self):
        calls, sleeps = [], []
        def transport(method, url, *, headers, cookies, params=None, timeout):
            calls.append(url)
            if url == 'https://x.com':
                return 200, {'set-cookie': 'ct0=synthetic-csrf'}, b''
            if len(calls) == 2:
                return 429, {'retry-after': '0'}, b''
            return 200, {}, json.dumps(response_for_user('42', 'synthetic')).encode()
        client = XFetchClient('synthetic-auth-cookie', transport=transport, sleep=sleeps.append)
        client.authenticate()
        self.assertEqual(client.resolve_handle('synthetic'), '42')
        self.assertEqual(sleeps, [0.0])

    def test_auth_failure_does_not_echo_cookie(self):
        def transport(method, url, **kwargs):
            return (200, {'set-cookie': 'ct0=csrf'}, b'') if url == 'https://x.com' else (401, {}, b'')
        client = XFetchClient('synthetic-auth-cookie', transport=transport)
        with self.assertRaises(XFetchError) as caught:
            client.fetch_handles(['synthetic'])
        self.assertNotIn('synthetic-auth-cookie', str(caught.exception))


if __name__ == '__main__':
    unittest.main()