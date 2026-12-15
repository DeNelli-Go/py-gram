"""A bot written with pygram.ext, the python-telegram-bot style layer.

    export PYGRAM_API_ID=12345 PYGRAM_API_HASH=abcdef PYGRAM_BOT_TOKEN=123:ABC
    python examples/application_bot.py
"""
import os

from pygram import InlineKeyboardButton, InlineKeyboardMarkup
from pygram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

clicks = {}


def counter_markup(n):
    return InlineKeyboardMarkup([[InlineKeyboardButton(f"clicked {n}", callback_data="count:up"),
                                  InlineKeyboardButton("reset", callback_data="count:reset")]])


async def start(update, context):
    payload = context.start_payload
    if payload:
        await context.reply(f"Opened from a link that asked for {payload}. Try /count or /id.")
        return
    await context.reply("Hi. Try /count, /echo hello, /id or /help.")


async def echo(update, context):
    if not context.args:
        await context.reply("Usage: /echo <text>")
        return
    await context.reply(" ".join(context.args))


async def whoami(update, context):
    await context.reply(f"chat {update.message.chat.id}, you {update.message.from_user.id}")


async def count(update, context):
    await context.reply("Press the button.", reply_markup=counter_markup(0))


async def press(update, context):
    query = update.callback_query
    user = query.from_user.id
    if query.data == "count:reset":
        clicks[user] = 0
    else:
        clicks[user] = clicks.get(user, 0) + 1
    n = clicks[user]
    await context.bot.edit_message_text(query.message.chat.id, query.message.id,
                                        "Press the button.", reply_markup=counter_markup(n))
    await query.answer(str(n))


async def on_error(update, context, exc):
    print("handler failed:", exc)


def main():
    app = Application.builder() \
        .token(os.environ["PYGRAM_BOT_TOKEN"]) \
        .api_id(int(os.environ.get("PYGRAM_API_ID", "0"))) \
        .api_hash(os.environ.get("PYGRAM_API_HASH", "")) \
        .session("application-bot") \
        .error_handler(on_error) \
        .build()
    app.add_handler(CommandHandler("start", start, description="Say hello"))
    app.add_handler(CommandHandler("echo", echo, description="Repeat what follows the command"))
    app.add_handler(CommandHandler("id", whoami, description="Show this chat and your user id"))
    app.add_handler(CommandHandler("count", count, description="A counter with buttons"))
    app.add_handler(CallbackQueryHandler(press, pattern=r"^count:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, echo))
    app.add_help_handler(header="Py-Gram demo bot")
    print("listening")
    app.run()


if __name__ == "__main__":
    main()
