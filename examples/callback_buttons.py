"""Send a keyboard of typed callbacks and answer the presses."""
import asyncio
from enum import IntEnum

from pygram import CallbackData, Client, InlineKeyboardButton, InlineKeyboardMarkup, field


class Action(IntEnum):
    LIKE = 1
    DISLIKE = 2


class Vote(CallbackData):
    prefix = "vote"
    post_id: int = field(ge=1)
    action: Action
    weight: int = field(default=1, ge=1, le=5)


async def main():
    async with Client("me", api_id=12345, api_hash="...") as app:
        await app.send_message(
            "me",
            "Vote for this post",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(text="Like", callback_data=Vote(post_id=42, action=Action.LIKE)),
                InlineKeyboardButton(text="Dislike", callback_data=Vote(post_id=42, action=Action.DISLIKE)),
            ]]),
        )

        @app.on_callback(Vote, action=Action.LIKE)
        async def like(query, data):
            await app.answer_callback_query(query.id, f"liked {data.post_id}")

        @app.on_callback(prefix="vote")
        async def anything_else(query, data):
            print("other vote payload", data)

        await asyncio.Event().wait()

asyncio.run(main())
