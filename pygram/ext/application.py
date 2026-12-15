"""The Application: handlers, dispatch and the run loop."""
from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from .. import types
from ..client import Client
from .context import Context
from .conversations import ConversationHandler
from .handlers import CommandHandler, Handler

ErrorCallback = Callable[[Any, Any, BaseException], Any]


class Application:
    """Owns the client, the handlers and the dispatch loop."""

    def __init__(self, client: Client, *, error_handler: Optional[ErrorCallback] = None,
                 handle_own_messages: bool = False):
        self.client = client
        self.handle_own_messages = handle_own_messages
        self.chat_data: Dict[str, Any] = {}
        self.user_data: Dict[str, Any] = {}
        self.bot_data: Dict[str, Any] = {}
        self._handlers: Dict[int, List[Handler]] = defaultdict(list)
        self._error_handler = error_handler
        self.client.add_handler(self._on_raw_update)

    @classmethod
    def builder(cls) -> "ApplicationBuilder":
        return ApplicationBuilder()

    def add_handler(self, handler: Handler, group: int = 0) -> Handler:
        self._handlers[group].append(handler)
        return handler

    def add_error_handler(self, callback: ErrorCallback) -> None:
        self._error_handler = callback

    def handlers(self) -> Dict[int, List[Handler]]:
        return {group: list(items) for group, items in self._handlers.items()}

    def all_handlers(self) -> List[Handler]:
        """Every handler, including the ones a conversation owns."""
        found: List[Handler] = []

        def walk(handlers: Iterable[Handler]) -> None:
            for handler in handlers:
                found.append(handler)
                if isinstance(handler, ConversationHandler):
                    walk(handler.entry_points)
                    for step in handler.states.values():
                        walk(step)
                    walk(handler.fallbacks)

        for group in sorted(self._handlers):
            walk(self._handlers[group])
        return found

    async def _on_raw_update(self, raw_update: Any) -> None:
        update = types.Update.from_raw(raw_update)
        if update is None:
            return
        await self.process_update(update)

    async def process_update(self, update: Any) -> None:
        """Run one update through the handlers, group by group.

        A message this account sent comes back as an update too, and answering
        it would make the bot talk to itself, so it is dropped unless
        ``handle_own_messages`` asks for it.
        """
        if update.message is not None and update.message.out and not self.handle_own_messages:
            return
        if update.edited_message is not None and update.edited_message.out and not self.handle_own_messages:
            return
        if update.message is not None:
            update.message._client = self.client
        if update.callback_query is not None and update.callback_query.message is not None:
            update.callback_query.message._client = self.client
        context = Context(self, update)
        for group in sorted(self._handlers):
            for handler in self._handlers[group]:
                if not handler.check_update(update, context):
                    continue
                try:
                    await handler.handle_update(update, context)
                except Exception as exc:  # noqa: BLE001 - reported to the error handler
                    context.error = exc
                    if self._error_handler is None:
                        raise
                    await self._error_handler(update, context, exc)
                break

    def command_list(self) -> List[Tuple[str, str]]:
        """Every command the application listens for, with its description."""
        found: Dict[str, str] = {}
        for handler in self.all_handlers():
            if isinstance(handler, CommandHandler):
                for name in handler.commands:
                    found.setdefault(name, handler.description)
        return list(found.items())

    def help_text(self, header: str = "") -> str:
        """The commands as one message, one ``/name - description`` per line."""
        lines = [f"/{name} - {text}" if text else f"/{name}" for name, text in self.command_list()]
        return "\n".join(([header] if header else []) + lines)

    def add_help_handler(self, command: Union[str, Sequence[str]] = "help", header: str = "",
                         description: str = "Show this help") -> Handler:
        """Answer a command with :meth:`help_text`, built when the command arrives."""

        async def send_help(update: Any, context: Any) -> Any:
            await context.reply(self.help_text(header))

        return self.add_handler(CommandHandler(command, send_help, description=description))

    async def initialize(self) -> None:
        await self.client.start()

    async def run_polling(self) -> None:
        """Log in and keep dispatching until cancelled."""
        await self.initialize()
        await asyncio.Event().wait()

    def run(self) -> None:
        asyncio.run(self.run_polling())

    async def shutdown(self) -> None:
        for handler in self.all_handlers():
            if isinstance(handler, ConversationHandler):
                handler.reset()
        await self.client.stop()


class ApplicationBuilder:
    """Builds an Application: token, api id and hash, session name."""

    def __init__(self) -> None:
        self._token: Optional[str] = None
        self._api_id = 0
        self._api_hash = ""
        self._session = "pygram-bot"
        self._error_handler: Optional[ErrorCallback] = None

    def token(self, token: str) -> "ApplicationBuilder":
        self._token = token
        return self

    def api_id(self, api_id: int) -> "ApplicationBuilder":
        self._api_id = api_id
        return self

    def api_hash(self, api_hash: str) -> "ApplicationBuilder":
        self._api_hash = api_hash
        return self

    def session(self, name: str) -> "ApplicationBuilder":
        self._session = name
        return self

    def error_handler(self, callback: ErrorCallback) -> "ApplicationBuilder":
        self._error_handler = callback
        return self

    def build(self) -> Application:
        if not self._token:
            raise ValueError("an application needs a bot token")
        client = Client(self._session, api_id=self._api_id, api_hash=self._api_hash, bot_token=self._token)
        return Application(client, error_handler=self._error_handler)
