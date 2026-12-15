"""A signup flow held together by conversation state.

    export PYGRAM_API_ID=12345 PYGRAM_API_HASH=abcdef PYGRAM_BOT_TOKEN=123:ABC
    python examples/conversation_bot.py
"""
import os

from pygram.ext import (END, Application, CommandHandler, ConversationHandler,
                        MessageHandler, filters)


async def signup(update, context):
    await context.reply("What is your name? Send /cancel to stop.")
    return "name"


async def got_name(update, context):
    context.conversation.data["name"] = update.message.text
    await context.reply("Which city are you in?")
    return "city"


async def got_city(update, context):
    name = context.conversation.data["name"]
    await context.reply(f"Saved: {name}, {update.message.text}.")
    return END


async def cancel(update, context):
    await context.reply("Cancelled.")
    return END


async def start(update, context):
    await context.reply("Send /signup to try the conversation flow.")


def main():
    app = Application.builder() \
        .token(os.environ["PYGRAM_BOT_TOKEN"]) \
        .api_id(int(os.environ.get("PYGRAM_API_ID", "0"))) \
        .api_hash(os.environ.get("PYGRAM_API_HASH", "")) \
        .session("conversation-bot") \
        .build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(ConversationHandler(
        entry_points=[CommandHandler("signup", signup)],
        states={"name": [MessageHandler(filters.TEXT & ~filters.COMMAND, got_name)],
                "city": [MessageHandler(filters.TEXT & ~filters.COMMAND, got_city)]},
        fallbacks=[CommandHandler("cancel", cancel)],
    ))
    print("listening")
    app.run()


if __name__ == "__main__":
    main()
