"""The per-update context handed to handlers."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional

from .filters import start_payload

if TYPE_CHECKING:  # pragma: no cover
    from ..client import Client
    from .application import Application
    from .conversations import Conversation


class Context:
    """One update plus the state that goes with it.

    ``args`` holds what followed a command, ``chat_data`` and ``user_data`` are
    dicts that live as long as the chat or the user does, and ``bot_data`` is
    shared by everything.
    """

    def __init__(self, application: "Application", update: Any):
        self.application = application
        self.update = update
        self.args: List[str] = []
        self.error: Optional[BaseException] = None
        self.conversation: Optional["Conversation"] = None
        self._conversation_step: Optional[Any] = None

    @property
    def start_payload(self) -> Optional[str]:
        """The payload of a ``t.me/<bot>?start=<payload>`` deep link, if this update is one."""
        return start_payload(getattr(self.update, "message", None))

    @property
    def bot(self) -> "Client":
        return self.application.client

    @property
    def chat_data(self) -> Dict[str, Any]:
        chat = getattr(self.update, "message", None) or getattr(self.update, "callback_query", None)
        chat_id = getattr(getattr(chat, "chat", None), "id", None) or getattr(getattr(chat, "message", None), "chat", None)
        key = str(getattr(chat_id, "id", chat_id))
        return self.application.chat_data.setdefault(key, {})

    @property
    def user_data(self) -> Dict[str, Any]:
        user = getattr(getattr(self.update, "message", None), "from_user", None)
        if user is None:
            user = getattr(getattr(self.update, "callback_query", None), "from_user", None)
        key = str(getattr(user, "id", 0))
        return self.application.user_data.setdefault(key, {})

    @property
    def bot_data(self) -> Dict[str, Any]:
        return self.application.bot_data

    async def reply(self, text: str, **kwargs: Any):
        """Answer the message or the button press this update came from."""
        message = getattr(self.update, "message", None)
        if message is not None:
            return await self.application.client.send_message(
                message.chat.id, text, reply_to_message_id=message.id, **kwargs)
        query = getattr(self.update, "callback_query", None)
        if query is not None:
            return await self.application.client.answer_callback_query(query.id, text)
        raise RuntimeError("this update has nothing to reply to")
