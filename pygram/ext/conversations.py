"""Conversation state: one handler that walks a chat through a sequence of steps.

    from pygram.ext import ConversationHandler, CommandHandler, MessageHandler, filters

    async def ask_name(update, context):
        await context.reply("What is your name?")
        return "name"

    async def save_name(update, context):
        context.conversation.data["name"] = update.message.text
        await context.reply(f"Saved {update.message.text}.")
        return END

    app.add_handler(ConversationHandler(
        entry_points=[CommandHandler("signup", ask_name)],
        states={"name": [MessageHandler(filters.TEXT, save_name)]},
        fallbacks=[CommandHandler("cancel", cancel)],
    ))

A step answers with the name of the state to move to, ``END`` to finish, or
nothing to stay where it is. While a conversation is open, only its own
handlers and its fallbacks see the updates it collects; everything else goes
to the other handlers as usual.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .handlers import Handler


class _End:
    """The value a step returns to end the conversation."""

    def __repr__(self) -> str:
        return "END"


END = _End()

_START = "start"
_STEP = "step"
_FALLBACK = "fallback"


def _as_list(items: Union[Handler, Sequence[Handler]]) -> List[Handler]:
    if isinstance(items, Handler):
        return [items]
    return list(items)


class Conversation:
    """Where one chat or user is in a conversation, and what the steps stored.

    ``state`` is the key of the current step in the handler's ``states``, and
    ``data`` is a plain dict that lives as long as the conversation does.
    """

    def __init__(self, state: str = "", data: Optional[Dict[str, Any]] = None):
        self.state = state
        self.data: Dict[str, Any] = dict(data or {})

    def __repr__(self) -> str:
        return f"Conversation(state={self.state!r}, data={self.data!r})"


class ConversationHandler(Handler):
    """Run entry points, then the handlers of whatever state a step moves to.

    ``entry_points`` start a conversation, ``states`` maps a state name to the
    handlers that run while the conversation sits in it, and ``fallbacks`` run
    instead when an open conversation gets something none of its steps take.
    ``per_chat`` keeps one conversation per chat, ``per_user`` one per user, and
    both together keep one per user inside a chat.
    """

    def __init__(self, entry_points: Union[Handler, Sequence[Handler]],
                 states: Dict[str, Union[Handler, Sequence[Handler]]],
                 fallbacks: Optional[Union[Handler, Sequence[Handler]]] = None, *,
                 name: str = "conversation", per_chat: bool = True, per_user: bool = False):
        super().__init__(self._run)
        self.entry_points: List[Handler] = _as_list(entry_points)
        self.states: Dict[str, List[Handler]] = {str(key): _as_list(items) for key, items in states.items()}
        self.fallbacks: List[Handler] = _as_list(fallbacks) if fallbacks is not None else []
        self.name = name
        self.per_chat = per_chat
        self.per_user = per_user
        self.conversations: Dict[str, Conversation] = {}

    def _key(self, update: Any) -> str:
        message = getattr(update, "message", None)
        query = getattr(update, "callback_query", None)
        chat = getattr(message, "chat", None)
        if chat is None:
            chat = getattr(getattr(query, "message", None), "chat", None)
        user = getattr(message, "from_user", None)
        if user is None:
            user = getattr(query, "from_user", None)
        parts: List[str] = [self.name]
        if self.per_chat:
            parts.append(str(getattr(chat, "id", "")))
        if self.per_user:
            parts.append(str(getattr(user, "id", "")))
        return ":".join(parts)

    def check_update(self, update: Any, context: Any) -> bool:
        key = self._key(update)
        conversation = self.conversations.get(key)
        if conversation is not None:
            for handler in self.states.get(conversation.state, []):
                if handler.check_update(update, context):
                    context._conversation_step = (key, handler, _STEP)
                    return True
            for handler in self.fallbacks:
                if handler.check_update(update, context):
                    context._conversation_step = (key, handler, _FALLBACK)
                    return True
        for handler in self.entry_points:
            if handler.check_update(update, context):
                context._conversation_step = (key, handler, _START)
                return True
        return False

    async def _run(self, update: Any, context: Any) -> Any:
        step: Optional[Tuple[str, Handler, str]] = context._conversation_step
        context._conversation_step = None
        if step is None:
            return None
        key, handler, kind = step
        conversation = Conversation() if kind == _START else self.conversations.get(key)
        if conversation is None:
            return None
        context.conversation = conversation
        try:
            result = await handler.handle_update(update, context)
        finally:
            context.conversation = None
        self._move(key, conversation, result, kind)
        return result

    def _move(self, key: str, conversation: Conversation, result: Any, kind: str) -> None:
        if result is END:
            self.conversations.pop(key, None)
            return
        if result is None:
            if kind == _START:
                self.conversations.pop(key, None)
            return
        state = str(result)
        if state not in self.states:
            raise ValueError(f"{result!r} is not a state of the {self.name} conversation")
        conversation.state = state
        self.conversations[key] = conversation

    def reset(self) -> None:
        """Forget every open conversation."""
        self.conversations.clear()
