"""Handlers, in the shape python-telegram-bot uses."""
from __future__ import annotations

import re
from typing import Any, Awaitable, Callable, Iterable, Optional, Sequence, Union

from .filters import BaseFilter

Callback = Callable[[Any, Any], Awaitable[Any]]


class Handler:
    """Base handler: decide whether an update is yours, then handle it."""

    def __init__(self, callback: Callback):
        self.callback = callback

    def check_update(self, update: Any, context: Any) -> bool:  # pragma: no cover - overridden
        raise NotImplementedError

    async def handle_update(self, update: Any, context: Any) -> Any:
        return await self.callback(update, context)


def split_command(text: str) -> tuple[str, list[str]]:
    """The command name and its arguments, with the ``@bot`` suffix dropped."""
    head, *rest = text[1:].split(" ", 1)
    name = head.split("@", 1)[0].lower()
    args = rest[0].split() if rest and rest[0].strip() else []
    return name, args


class CommandHandler(Handler):
    """Handle ``/name`` messages; ``command`` may be one name or several."""

    def __init__(self, command: Union[str, Sequence[str]], callback: Callback,
                 filters: Optional[BaseFilter] = None, description: str = ""):
        super().__init__(callback)
        if isinstance(command, str):
            command = [command]
        self.commands = [c.lower().lstrip("/") for c in command]
        self.filters = filters
        self.description = description

    def check_update(self, update: Any, context: Any) -> bool:
        message = getattr(update, "message", None)
        text = getattr(message, "text", None)
        if not text or not text.startswith("/"):
            return False
        if self.filters is not None and not self.filters(message):
            return False
        name, args = split_command(text)
        if name not in self.commands:
            return False
        context.args = args
        return True


class MessageHandler(Handler):
    """Handle messages that pass ``filters``."""

    def __init__(self, filters: Optional[BaseFilter], callback: Callback):
        super().__init__(callback)
        self.filters = filters

    def check_update(self, update: Any, context: Any) -> bool:
        message = getattr(update, "message", None)
        if message is None:
            return False
        return True if self.filters is None else self.filters(message)


class CallbackQueryHandler(Handler):
    """Handle button presses, optionally only those whose data matches a pattern."""

    def __init__(self, callback: Callback, pattern: Optional[str] = None):
        super().__init__(callback)
        self.pattern = re.compile(pattern) if pattern else None

    def check_update(self, update: Any, context: Any) -> bool:
        query = getattr(update, "callback_query", None)
        if query is None:
            return False
        if self.pattern is None:
            return True
        return self.pattern.search(query.data or "") is not None


class TypeHandler(Handler):
    """Handle any update whose attribute ``name`` is set (``message``, ``callback_query``...)."""

    def __init__(self, name: str, callback: Callback):
        super().__init__(callback)
        self.name = name

    def check_update(self, update: Any, context: Any) -> bool:
        return getattr(update, self.name, None) is not None
