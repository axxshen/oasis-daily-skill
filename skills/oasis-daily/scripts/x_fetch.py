"""Fetch recent posts from explicitly configured X handles via X web GraphQL.

This uses the account's X web-session auth_token cookie, not the official X API.
Supply AUTH_TOKEN through a secret manager or restricted environment file.
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BEARER = "AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
QUERY_IDS = {
    "UserByScreenName": "681MIj51w00Aj6dY0GXnHw",
    "UserTweets": "RyDU3I9VJtPF-Pnl6vrRlw",
}
MAX_HANDLES = 200
MAX_HOURS = 168
MAX_POSTS_PER_HANDLE = 40
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_POSTS = 1_024
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
FEATURES_USER = json.dumps({
    "hidden_profile_subscriptions_enabled": True,
    "rweb_tipjar_consumption_enabled": True,
    "responsive_web_graphql_exclude_directive_enabled": True,
    "verified_phone_label_enabled": False,
    "subscriptions_verification_info_is_identity_verified_enabled": True,
    "subscriptions_verification_info_verified_since_enabled": True,
    "highlights_tweets_tab_ui_enabled": True,
    "responsive_web_twitter_article_notes_tab_enabled": True,
    "subscriptions_feature_can_gift_premium": True,
    "creator_subscriptions_tweet_preview_api_enabled": True,
    "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
    "responsive_web_graphql_timeline_navigation_enabled": True,
})
FEATURES_TWEETS = json.dumps({
    "rweb_tipjar_consumption_enabled": True,
    "responsive_web_graphql_exclude_directive_enabled": True,
    "verified_phone_label_enabled": False,
    "creator_subscriptions_tweet_preview_api_enabled": True,
    "responsive_web_graphql_timeline_navigation_enabled": True,
    "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
    "communities_web_enable_tweet_community_results_fetch": False,
    "articles_preview_enabled": True,
    "responsive_web_edit_tweet_api_enabled": True,
    "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
    "view_counts_everywhere_api_enabled": True,
    "longform_notetweets_consumption_enabled": True,
    "responsive_web_twitter_article_tweet_consumption_enabled": True,
    "tweet_awards_web_tipping_enabled": False,
    "creator_subscriptions_quote_tweet_preview_enabled": False,
    "freedom_of_speech_not_reach_fetch_enabled": True,
    "standardized_nudges_misinfo": True,
    "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
    "rweb_video_timestamps_enabled": True,
    "longform_notetweets_rich_text_read_enabled": True,
    "longform_notetweets_inline_media_enabled": True,
    "responsive_web_enhance_cards_enabled": False,
})


class XFetchError(RuntimeError):
    """Sanitized fetch failure that never includes cookies or response bodies."""


def _urllib_transport(method: str, url: str, *, headers: dict, cookies: dict,
                      params: dict | None = None, timeout: float = 20):
    if params:
        url += ("&" if "?" in url else "?") + urlencode(params)
    request_headers = dict(headers)
    if cookies:
        request_headers["Cookie"] = "; ".join(f"{key}={value}" for key, value in cookies.items())
    req = Request(url, headers=request_headers, method=method)
    try:
        with urlopen(req, timeout=timeout) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise XFetchError("X response exceeds the 8 MiB limit")
            return response.status, dict(response.headers.items()), body
    except HTTPError as error:
        return error.code, dict(error.headers.items()), b""
    except (TimeoutError, URLError, OSError):
        raise XFetchError("X request failed; check connectivity and retry later") from None


class XFetchClient:
    def __init__(self, auth_token: str, *, transport: Callable = _urllib_transport,
                 max_handles: int = MAX_HANDLES, sleep: Callable[[float], None] = time.sleep):
        self.auth_token = auth_token
        self.transport = transport
        self.max_handles = max_handles
        self.sleep = sleep
        self.ct0: str | None = None

    def _request(self, url: str, *, params: dict | None = None):
        headers = {
            "Authorization": f"Bearer {BEARER}",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "x-twitter-active-user": "yes",
            "x-twitter-auth-type": "OAuth2Session",
            "x-twitter-client-language": "en",
        }
        cookies = {"auth_token": self.auth_token}
        if self.ct0:
            headers["x-csrf-token"] = self.ct0
            cookies["ct0"] = self.ct0
        for attempt in range(3):
            try:
                status, response_headers, body = self.transport(
                    "GET", url, headers=headers, cookies=cookies, params=params, timeout=20)
            except XFetchError:
                raise
            except Exception:
                raise XFetchError("X request failed; response details were withheld") from None
            if status == 429:
                if attempt == 2:
                    raise XFetchError("X rate limit persisted after bounded retries; stop this run")
                lowered = {key.lower(): value for key, value in response_headers.items()}
                delay = None
                try:
                    delay = float(lowered.get("retry-after", ""))
                except (TypeError, ValueError):
                    try:
                        delay = float(lowered.get("x-rate-limit-reset", "")) - time.time()
                    except (TypeError, ValueError):
                        pass
                self.sleep(min(max(delay if delay is not None else (5 * (attempt + 1)), 0), 30))
                continue
            if status == 401 or status == 403:
                raise XFetchError("X session was rejected or lacks access; refresh the private AUTH_TOKEN")
            if status < 200 or status >= 300:
                raise XFetchError(f"X returned HTTP {status}")
            if len(body) > MAX_RESPONSE_BYTES:
                raise XFetchError("X response exceeds the 8 MiB limit")
            return response_headers, body
        raise XFetchError("X request failed after bounded retries")

    def authenticate(self):
        if not self.auth_token:
            raise XFetchError("AUTH_TOKEN is required; provide it through a private environment setting")
        headers, _ = self._request("https://x.com")
        for key, value in headers.items():
            if key.lower() == "set-cookie":
                match = re.search(r"(?:^|[,;\\s])ct0=([^; ,]+)", value)
                if match:
                    self.ct0 = match.group(1)
                    break
        if not self.ct0:
            raise XFetchError("Could not obtain X CSRF cookie; check the private AUTH_TOKEN")

    def _json(self, url: str, params: dict):
        _, body = self._request(url, params=params)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise XFetchError("X returned invalid JSON") from None
        if not isinstance(payload, dict):
            raise XFetchError("X returned an unexpected response shape")
        return payload

    def resolve_handle(self, handle: str) -> str:
        payload = self._json(
            f"https://x.com/i/api/graphql/{QUERY_IDS['UserByScreenName']}/UserByScreenName",
            {"variables": json.dumps({"screen_name": handle, "withSafetyModeUserFields": True}),
             "features": FEATURES_USER},
        )
        try:
            user_id = payload["data"]["user"]["result"]["rest_id"]
        except (KeyError, TypeError):
            raise XFetchError(f"Could not resolve configured handle @{handle}") from None
        if not isinstance(user_id, str) or not user_id.isdigit():
            raise XFetchError(f"X returned invalid account ID for @{handle}")
        return user_id

    @staticmethod
    def _parse_tweet(entry: dict, handle: str):
        try:
            result = entry["content"]["itemContent"]["tweet_results"]["result"]
            if result.get("__typename") == "TweetWithVisibilityResults":
                result = result["tweet"]
            legacy = result["legacy"]
            tweet_id = legacy["id_str"]
            created = parsedate_to_datetime(legacy["created_at"]).astimezone(timezone.utc)
            text = legacy.get("full_text", "")
            for item in legacy.get("entities", {}).get("urls", []):
                short, expanded = item.get("url", ""), item.get("expanded_url", "")
                if short and expanded:
                    text = text.replace(short, expanded)
            for media in legacy.get("extended_entities", {}).get("media", []):
                short = media.get("url", "")
                if short:
                    text = text.replace(short, "[video]" if media.get("type") in ("video", "animated_gif") else "[photo]")
            if not tweet_id or not text.strip():
                return None
            return {
                "id": tweet_id,
                "handle": handle,
                "text": text.strip(),
                "created_at": created.isoformat().replace("+00:00", "Z"),
                "url": f"https://x.com/{handle}/status/{tweet_id}",
            }
        except (KeyError, TypeError, ValueError, OverflowError):
            return None

    def fetch_handle(self, handle: str, *, cutoff: datetime) -> list[dict]:
        user_id = self.resolve_handle(handle)
        payload = self._json(
            f"https://x.com/i/api/graphql/{QUERY_IDS['UserTweets']}/UserTweets",
            {"variables": json.dumps({
                "userId": user_id, "count": MAX_POSTS_PER_HANDLE,
                "includePromotedContent": False,
                "withQuickPromoteEligibilityTweetFields": False,
                "withVoice": True, "withV2Timeline": True,
            }), "features": FEATURES_TWEETS},
        )
        try:
            user = payload["data"]["user"]["result"]
            timeline_root = user.get("timeline_v2") or user.get("timeline")
            instructions = timeline_root["timeline"]["instructions"]
        except (KeyError, TypeError):
            raise XFetchError(f"X returned an unexpected timeline for @{handle}") from None
        result = []
        for instruction in instructions:
            if instruction.get("type") != "TimelineAddEntries":
                continue
            for entry in instruction.get("entries", []):
                if not entry.get("entryId", "").startswith("tweet-"):
                    continue
                tweet = self._parse_tweet(entry, handle)
                if tweet and datetime.fromisoformat(tweet["created_at"].replace("Z", "+00:00")) >= cutoff:
                    result.append(tweet)
                    if len(result) > MAX_POSTS_PER_HANDLE:
                        raise XFetchError("X returned more posts than the per-account limit")
        return result

    def fetch_handles(self, handles, *, now: datetime | None = None, window_hours: int = 24) -> list[dict]:
        if isinstance(handles, str):
            if len(handles) > self.max_handles * 16:
                raise XFetchError(f"configure between 1 and {self.max_handles} X handles")
            handles = [value.strip().lstrip("@") for value in handles.split(",") if value.strip()]
        else:
            try:
                handles = list(itertools.islice(iter(handles), self.max_handles + 1))
            except TypeError:
                raise XFetchError("configured X handles must be an iterable of handles") from None
            handles = [str(value).strip().lstrip("@") for value in handles]
        if not handles or len(handles) > self.max_handles:
            raise XFetchError(f"configure between 1 and {self.max_handles} X handles")
        if any(not re.fullmatch(r"[A-Za-z0-9_]{1,15}", value) for value in handles):
            raise XFetchError("configured X handles must be plain handles without URLs")
        if len(set(map(str.lower, handles))) != len(handles):
            raise XFetchError("configured X handles contain duplicates")
        if not isinstance(window_hours, int) or isinstance(window_hours, bool) or not 1 <= window_hours <= MAX_HOURS:
            raise XFetchError(f"window must be between 1 and {MAX_HOURS} hours")
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            raise XFetchError("fetch time must include a timezone")
        cutoff = now.astimezone(timezone.utc) - timedelta(hours=window_hours)
        self.authenticate()
        posts = []
        for handle in handles:
            posts.extend(self.fetch_handle(handle, cutoff=cutoff))
            if len(posts) > MAX_TOTAL_POSTS:
                raise XFetchError("total fetched posts exceed the 8,000-post limit")
        posts.sort(key=lambda post: post["created_at"])
        return posts


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fetch recent X posts for configured handles via X web GraphQL.")
    parser.add_argument("--handles", required=True, help="comma-separated configured handles")
    parser.add_argument("--hours", type=int, default=24)
    args = parser.parse_args(argv)
    client = XFetchClient(os.environ.get("AUTH_TOKEN", ""))
    try:
        posts = client.fetch_handles(args.handles, window_hours=args.hours)
    except XFetchError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps({"posts": posts}, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
