"""Callback-based delivery bridge for the host's existing Nanobot WeChat reply."""

from __future__ import annotations

import os
from typing import Callable


class DeliveryError(RuntimeError):
    """Safe-to-display WeChat delivery adapter error."""


class NanobotWeChatAdapter:
    """Forward report text to an injected host callback; never calls the network.

    The Nanobot host should bind ``send_reply(text, recipient)`` to its existing
    WeChat reply path. With recipient=None, the host should reply in the current
    conversation rather than opening a new destination.
    """

    def __init__(self, send_reply: Callable[[str, str | None], object], *, recipient: str | None = None):
        if not callable(send_reply):
            raise DeliveryError('a Nanobot host reply callback is required')
        if recipient is not None and (not isinstance(recipient, str) or not recipient):
            raise DeliveryError('recipient must be a non-empty string when present')
        self.send_reply = send_reply
        self.recipient = recipient

    @classmethod
    def from_env(
        cls,
        send_reply: Callable[[str, str | None], object],
        env: dict[str, str] | None = None,
    ) -> 'NanobotWeChatAdapter':
        env = os.environ if env is None else env
        recipient = env.get('OASIS_WECHAT_RECIPIENT') or None
        return cls(send_reply, recipient=recipient)

    def deliver(self, markdown: str) -> object:
        if not isinstance(markdown, str) or not markdown.strip():
            raise DeliveryError('report must be non-empty text')
        try:
            return self.send_reply(markdown, self.recipient)
        except Exception:
            raise DeliveryError('Nanobot WeChat reply callback failed') from None
