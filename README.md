<p align="center"><img src="assets/social.png" alt="py-gram" width="480"></p>

# py-gram

An unofficial asyncio Telegram MTProto client for Python, with an API that will feel familiar if you've used Pyrogram. It talks to Telegram directly. The only dependency is `cryptography`.

I wrote it from Telegram's public protocol docs, one layer at a time: crypto and key exchange first, then sessions, then the client, then the nicer methods and types on top. It's still young. The protocol core, login and the main message and media methods are done and tested. Secret chats, proxies and CDN downloads work too.

Not affiliated with Telegram. Use your own `api_id` from [my.telegram.org](https://my.telegram.org) and follow the [API terms](https://core.telegram.org/api/terms).

## Install

```sh
pip install pygram-org
```

Python 3.10 or newer. The import name is `pygram`.

## Try it

```python
import asyncio
from pygram import Client, InlineKeyboardButton, InlineKeyboardMarkup

async def main():
    # First run asks for your phone number and the login code.
    async with Client("me", api_id=12345, api_hash="...") as app:
        me = await app.get_me()
        msg = await app.send_message(
            "me",
            "Hello from py-gram",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(text="docs", url="https://denelli.in")]]
            ),
        )
        print(me.first_name, "sent message", msg.id)

asyncio.run(main())
```

For a bot, pass `bot_token="123:abc"` to `Client`. To call something the friendly methods don't cover, use `app.invoke(functions....)` with any request from `pygram.raw.functions`.

The client sleeps through short `FLOOD_WAIT` errors, follows `*_MIGRATE_n` to the right data center and reopens dropped connections. If the wait is longer than `sleep_threshold`, it raises instead.

## Callback data

A button gets 64 bytes of callback data, and most bots spend them on a string they have to parse again. `CallbackData` declares the fields once, packs them into a small binary record and hands your handler an object.

```python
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

        @app.on_callback(Vote)
        async def vote(query, data):
            await app.answer_callback_query(query.id, f"{data.action.name.lower()} on {data.post_id}")

        await asyncio.Event().wait()

asyncio.run(main())
```

`Vote(post_id=42, action=Action.LIKE)` packs to `vote:VAIC`, nine bytes. Numbers go in as varints, booleans take one bit each and an absent optional takes none, so a payload carrying a post id, an action and a weight still leaves most of the 64 bytes free. When a payload would not fit, `pack()` raises `CallbackDataError` with the byte count instead of letting Telegram cut it.

Fields are annotations: `int`, `bool`, `str`, `bytes`, `float`, any `IntEnum`, and `Optional[...]` for something that may be missing. `field()` adds a default and the checks `ge`, `le`, `pattern` and `check`. Values are checked when you build the object and again when a payload comes back, so a payload that is stale, truncated or edited by hand raises instead of reaching your handler.

`custom_type()` makes a fixed-width field type of your own from an encoder and a decoder, for a colour, a timestamp or anything else you can pack into a few bytes:

```python
RGB = custom_type("RGB", 3, lambda v: bytes(v), lambda b: tuple(b))


class Swatch(CallbackData):
    prefix = "swatch"
    colour: RGB
    label: str = ""
```

Three ways to route a callback:

```python
@app.on_callback(Vote)
async def any_vote(query, data):
    await app.answer_callback_query(query.id, "a vote")

@app.on_callback(Vote, action=Action.LIKE)
async def like(query, data):
    await app.answer_callback_query(query.id, "liked")

@app.on_callback(prefix="vote")
async def by_prefix(query, data):
    await app.answer_callback_query(query.id, "something with the vote prefix")
```

Outside the decorator, `Vote.filter(action=Action.LIKE)` is a plain predicate for `app.on_update`, `CallbackData.unpack(data)` picks the schema from the prefix, `Vote.try_unpack(data)` returns None instead of raising, and `Vote.from_update(update)` unpacks straight from an update.

## What works

- **Login**: phone and code, two-step password, bot token.
- **Methods**: `get_me`, `get_chat`, `send_message`, `edit_message_text`, `delete_messages`, `forward_messages`, `get_history`, `send_location`, `send_contact`, `send_photo`, `send_video`, `send_audio`, `send_voice`, `send_document`, `download_media`, `answer_callback_query`.
- **Types**: `User`, `Chat`, `Message`, `Photo`, `Document`, `Video`, `Audio`, `Voice`, `Location`, `MessageEntity`, `InlineKeyboardMarkup`, `CallbackQuery`, `Update`.
- **Callback data**: `CallbackData` schemas with typed fields, varint and bit packing that fits Telegram's 64 bytes, checks on the way in and on the way out, and routing to handlers by schema, field value or prefix.
- **Media**: chunked upload and download, switching to big-file parts above 10 MB.
- **Updates**: keeps pts, qts, seq and date, spots gaps in pushed updates, and catches up with `updates.getDifference`.
- **Sessions**: a SQLite `.session` file, an in-memory store, or an encrypted store (`Client(..., passphrase="...")`, scrypt plus AES-256-GCM).
- **Raw API**: all of layer 225. Types live in `pygram.raw.types`, requests in `pygram.raw.functions`, grouped by namespace the way Pyrogram does it. The classes are built from `schema.tl` the first time you use them.

- **Secret chats**: `start_secret_chat`, `accept_secret_chat`, `discard_secret_chat`, `send_secret_message`, `send_secret_typing`, `mark_secret_read`. MTProto 2.0 end to end encryption, safe-prime and public value checks, sequence numbers with gap and replay handling, and chat state kept in the session. Incoming messages and state changes reach your handlers as `SecretMessage` and `SecretChatEvent`. Text, service messages and encrypted files. Every secret file gets its own one time AES-256 key and IV (unrelated to the chat key), the key pair travels inside the message body and the ciphertext goes up in 512 KB parts: `pygram.secret.files` has `new_file_key`, `FileEncryptor`, `FileDecryptor` and the fingerprint check, and `send_secret_file(chat_id, path)` does the whole job in one call: encrypt, upload the ciphertext in parts, then send the message that carries the key. The send path is tested against the in-process test server, which drives the real client and the real crypto; a live send to a real account has not been verified yet.

- **Proxies**: SOCKS5 (with optional username and password), HTTP CONNECT, and HTTPS proxies where the proxy itself is reached over TLS. Pass a URL to the client: `Client("me", api_id, api_hash, proxy="socks5://user:pass@127.0.0.1:1080")`, `proxy="http://127.0.0.1:8080"` or `proxy="https://user:pass@proxy.example:8443"`. The tunnel wraps the plain TCP connection, so the key exchange, the session and secret chats run through it unchanged. A bare `host:port` is read as SOCKS5.

- **CDN downloads**: when the server answers with a CDN redirect, the file is read from that CDN data center with `upload.getCdnFile`, decrypted chunk by chunk (AES-256-CTR positioned by the offset in the file) and a `cdnFileReuploadNeeded` answer is answered with `upload.reuploadCdnFile`. A redirect only names a data center, so pass its address: `Client(..., cdn_dcs={2030: ("149.154.167.155", 443)})`.

## Below the client

You can skip `Client` and drive a session yourself:

```python
import asyncio
from pygram.raw import functions
from pygram.session import Session, authorize

async def main():
    transport, ids, auth = await authorize("149.154.167.50", 443, 2)  # DC 2
    session = Session(transport, auth.key, auth.salt, ids)
    session.start()
    print(await session.ping())
    cfg = await session.invoke(functions.InvokeWithLayer(layer=225, query=functions.InitConnection(
        api_id=1, device_model="demo", system_version="1", app_version="0.1",
        system_lang_code="en", lang_pack="", lang_code="en", query=functions.help.GetConfig())))
    print(cfg.this_dc, len(cfg.dc_options))
    await session.close()

asyncio.run(main())
```

`session.invoke` returns the decoded result. It raises `RPCError` (or `FloodWait`) when Telegram answers with an error, and `ConnectionLost` if the connection drops.

## Application framework

`pygram.ext` is a python-telegram-bot style layer over the client: handlers, filters, contexts and an application that owns the run loop.

```python
from pygram.ext import Application, CommandHandler, MessageHandler, filters

async def start(update, context):
    await context.reply("hi")

async def echo(update, context):
    await update.message.reply_text(update.message.text)

app = Application.builder().token(TOKEN).api_id(API_ID).api_hash(API_HASH).build()
app.add_handler(CommandHandler("start", start))
app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, echo))
app.run()
```

- `CommandHandler("start", cb)` matches `/start`, `/start@bot` and fills `context.args`.
- `MessageHandler(filter, cb)` runs for messages the filter accepts; `CallbackQueryHandler(cb, pattern=...)` for button presses.
- `filters` has `TEXT`, `COMMAND`, `PHOTO`, `DOCUMENT`, `VIDEO`, `VOICE`, `AUDIO`, `LOCATION`, `CONTACT`, `REPLY`, `SERVICE`, `DEEP_LINK`, `PRIVATE`, `GROUP`, `CHANNEL`, `ALL`, plus `Regex`, `User` and `Chat`, and they combine with `&`, `|` and `~`.
- Handlers live in numbered groups: within a group the first match wins, and every group runs.
- `context` carries `args`, `chat_data`, `user_data`, `bot_data`, `bot` (the client) and `reply()`.
- Give a command a `description` and `app.add_help_handler()` answers `/help` with the list, built from every handler including the ones a conversation owns.
- A `t.me/<bot>?start=<payload>` link arrives as `/start <payload>`: read it with `context.start_payload`, or match it with `filters.DEEP_LINK`.
- `examples/application_bot.py` is a working bot on top of it.

### Conversation state

`ConversationHandler` keeps a chat inside a sequence of steps. A step answers with the name of the state to move to, `END` to finish, or nothing to stay where it is.

```python
from pygram.ext import END, ConversationHandler

async def ask_name(update, context):
    await context.reply("What is your name?")
    return "name"

async def save_name(update, context):
    context.conversation.data["name"] = update.message.text
    await context.reply(f"Saved {update.message.text}.")
    return END

app.add_handler(ConversationHandler(
    entry_points=[CommandHandler("signup", ask_name)],
    states={"name": [MessageHandler(filters.TEXT & ~filters.COMMAND, save_name)]},
    fallbacks=[CommandHandler("cancel", cancel)],
))
```

- `context.conversation.data` is a plain dict that lives as long as the conversation does, so a later step can read what an earlier one stored.
- While a conversation is open, its own steps and its fallbacks see the updates it collects; every other update reaches the handlers as usual.
- `per_chat` (the default) keeps one conversation per chat and `per_user` one per user; both together keep one per user inside a chat.
- `examples/conversation_bot.py` is a signup flow built on it.

## Layout

| Path | What it is |
| --- | --- |
| `pygram/client.py`, `methods.py`, `types.py` | The client, its methods, and the friendly types. |
| `pygram/raw` | TL codec and the generated API surface. |
| `pygram/session` | Key exchange and the encrypted session. |
| `pygram/crypto` | AES-IGE, MTProto 2.0 key derivation, `pq` factoring, RSA. |
| `pygram/connection` | TCP transport. |
| `pygram/secret` | Secret chats: DH checks, message crypto, wire format, chat state. |
| `pygram/connection` | The framed TCP transport, plus the SOCKS5 and HTTP CONNECT proxies under it. |
| `pygram/cdn.py` | CDN reads: file tokens, chunked `getCdnFile`, CTR decryption, reupload. |
| `pygram/media.py`, `updates.py` | Uploads and downloads, update state and recovery. |
| `pygram/callbacks.py` | Typed callback_data: schemas, packing, validation and routing. |
| `pygram/storage` | File, memory and encrypted session storage. |
| `compiler` | `update_schema.py` refreshes `schema.tl` from Telegram's schema. |
| `tests` | Unit tests and a fake Telegram server. |
| `examples` | A ping against data center 2, a secret chat echo, a secret chat file sender (`secret_file.py`), a keyboard of typed callbacks, a bot on the application layer (`application_bot.py`) and a conversation flow (`conversation_bot.py`). |

## Tests

`python -m pytest` runs offline. Most of the suite talks to an in-process fake Telegram server: key exchange, sessions, bot and phone login, secret chat handshakes and sequencing, the SRP password proof (checked from the server side), flood waits, DC migration, uploads, downloads and update recovery. The TL codec, AES-IGE, key derivation and session encryption have their own tests.

`PYGRAM_LIVE=1 python -m pytest tests/test_live.py` goes to the real data center 2: key exchange, encrypted ping and pong, and `help.getConfig` decoded through the generated classes.

What I haven't run against a real account yet is `Client` login itself, since that needs someone's `api_id`. The newer RSA padding scheme is only checked against the fake server, because production DC 2 still offered a key that uses the older one. If you hit a problem, open an issue.

## Using it in your own app

- Get your own `api_id` and `api_hash`, and keep them out of git. Session files (`*.session`) are already ignored.
- Don't put "Telegram" in your app's name and don't use their logo.
- Tell your users the app uses the Telegram API.

## Support

<p>
  <a href="https://t.me/PyGramUpdates"><img src="assets/telegram.svg" alt="Telegram" width="18" height="18" align="absmiddle"> Updates channel</a>
  &nbsp;&middot;&nbsp;
  <a href="https://t.me/PyGramSupportChat"><img src="assets/telegram.svg" alt="Telegram" width="18" height="18" align="absmiddle"> Support group</a>
</p>

Release notes and announcements in the channel, questions and discussion in the group.

## License

Copyright (c) 2026 Shamil Habeeb Nelli. Free software under the GNU LGPL 3.0 or later, with the GPL 3.0 text alongside. See [COPYING](COPYING) and [COPYING.lesser](COPYING.lesser).

Made by [denelli](https://www.denelli.in).
