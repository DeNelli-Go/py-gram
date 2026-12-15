"""Message filters, in the shape python-telegram-bot uses.

A filter is a callable that takes a message and answers yes or no. Filters
combine with ``&``, ``|`` and ``~``, so ``filters.TEXT & filters.PRIVATE`` reads
the same way it does in python-telegram-bot.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Optional


class BaseFilter:
    """Base for every filter; subclasses only implement :meth:`filter`."""

    name = "base"

    def filter(self, message: Any) -> bool:  # pragma: no cover - overridden
        raise NotImplementedError

    def __call__(self, message: Any) -> bool:
        return self.filter(message)

    def __and__(self, other: "BaseFilter") -> "BaseFilter":
        return _Combined(self, other, all, "and")

    def __or__(self, other: "BaseFilter") -> "BaseFilter":
        return _Combined(self, other, any, "or")

    def __invert__(self) -> "BaseFilter":
        return _Inverted(self)

    def __repr__(self) -> str:
        return f"<filters.{self.name}>"


class _Combined(BaseFilter):
    def __init__(self, left: BaseFilter, right: BaseFilter, op: Callable[[list], bool], name: str):
        self.left = left
        self.right = right
        self.op = op
        self.name = f"{left.name}_{name}_{right.name}"

    def filter(self, message: Any) -> bool:
        return self.op([self.left(message), self.right(message)])


class _Inverted(BaseFilter):
    def __init__(self, inner: BaseFilter):
        self.inner = inner
        self.name = f"not_{inner.name}"

    def filter(self, message: Any) -> bool:
        return not self.inner(message)


class _Func(BaseFilter):
    def __init__(self, func: Callable[[Any], bool], name: str):
        self.func = func
        self.name = name

    def filter(self, message: Any) -> bool:
        return bool(self.func(message))


def _text(message: Any) -> Optional[str]:
    return getattr(message, "text", None)


def start_payload(message: Any) -> Optional[str]:
    """What followed a ``t.me/<bot>?start=<payload>`` link, if this is one."""
    text = _text(message) or ""
    head, _, rest = text.partition(" ")
    if head.split("@", 1)[0] != "/start":
        return None
    return rest.strip() or None


ALL = _Func(lambda m: True, "ALL")
TEXT = _Func(lambda m: bool(_text(m)), "TEXT")
CAPTION = _Func(lambda m: bool(getattr(m, "caption", None)), "CAPTION")
COMMAND = _Func(lambda m: bool(_text(m)) and _text(m).startswith("/"), "COMMAND")
PHOTO = _Func(lambda m: getattr(m, "photo", None) is not None, "PHOTO")
DOCUMENT = _Func(lambda m: getattr(m, "document", None) is not None, "DOCUMENT")
VIDEO = _Func(lambda m: getattr(m, "video", None) is not None, "VIDEO")
VOICE = _Func(lambda m: getattr(m, "voice", None) is not None, "VOICE")
AUDIO = _Func(lambda m: getattr(m, "audio", None) is not None, "AUDIO")
LOCATION = _Func(lambda m: getattr(m, "location", None) is not None, "LOCATION")
CONTACT = _Func(lambda m: getattr(m, "contact", None) is not None, "CONTACT")
REPLY = _Func(lambda m: getattr(m, "reply_to_message_id", None) is not None, "REPLY")
DEEP_LINK = _Func(lambda m: start_payload(m) is not None, "deep_link")
SERVICE = _Func(lambda m: bool(getattr(m, "service", None)), "SERVICE")
PRIVATE = _Func(lambda m: getattr(getattr(m, "chat", None), "type", None) == "private", "PRIVATE")
GROUP = _Func(lambda m: getattr(getattr(m, "chat", None), "type", None) in ("group", "supergroup"), "GROUP")
CHANNEL = _Func(lambda m: getattr(getattr(m, "chat", None), "type", None) == "channel", "CHANNEL")


def Regex(pattern: str, flags: int = 0) -> BaseFilter:
    """Match when the message text matches ``pattern``."""
    compiled = re.compile(pattern, flags)
    return _Func(lambda m: bool(_text(m)) and compiled.search(_text(m)) is not None, f"regex({pattern})")


def User(user_id: int) -> BaseFilter:
    """Match messages sent by one user."""
    return _Func(lambda m: getattr(getattr(m, "from_user", None), "id", None) == user_id, f"user({user_id})")


def Chat(chat_id: int) -> BaseFilter:
    """Match messages in one chat."""
    return _Func(lambda m: getattr(getattr(m, "chat", None), "id", None) == chat_id, f"chat({chat_id})")
