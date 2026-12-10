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

## What works

- **Login**: phone and code, two-step password, bot token.
- **Methods**: `get_me`, `get_chat`, `send_message`, `edit_message_text`, `delete_messages`, `forward_messages`, `get_history`, `send_location`, `send_contact`, `send_photo`, `send_video`, `send_audio`, `send_voice`, `send_document`, `download_media`, `answer_callback_query`.
- **Types**: `User`, `Chat`, `Message`, `Photo`, `Document`, `Video`, `Audio`, `Voice`, `Location`, `MessageEntity`, `InlineKeyboardMarkup`, `CallbackQuery`, `Update`.
- **Media**: chunked upload and download, switching to big-file parts above 10 MB.
- **Updates**: keeps pts, qts, seq and date, spots gaps in pushed updates, and catches up with `updates.getDifference`.
- **Sessions**: a SQLite `.session` file, an in-memory store, or an encrypted store (`Client(..., passphrase="...")`, scrypt plus AES-256-GCM).
- **Raw API**: all of layer 225. Types live in `pygram.raw.types`, requests in `pygram.raw.functions`, grouped by namespace the way Pyrogram does it. The classes are built from `schema.tl` the first time you use them.

- **Secret chats**: `start_secret_chat`, `accept_secret_chat`, `discard_secret_chat`, `send_secret_message`, `send_secret_typing`, `mark_secret_read`. MTProto 2.0 end to end encryption, safe-prime and public value checks, sequence numbers with gap and replay handling, and chat state kept in the session. Incoming messages and state changes reach your handlers as `SecretMessage` and `SecretChatEvent`. Text and service messages only for now, no secret media.

- **Proxies**: SOCKS5 (with optional username and password) and HTTP CONNECT. Pass a URL to the client: `Client("me", api_id, api_hash, proxy="socks5://user:pass@127.0.0.1:1080")` or `proxy="http://127.0.0.1:8080"`. The tunnel wraps the plain TCP connection, so the key exchange, the session and secret chats run through it unchanged. A bare `host:port` is read as SOCKS5.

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
| `pygram/storage` | File, memory and encrypted session storage. |
| `compiler` | `update_schema.py` refreshes `schema.tl` from Telegram's schema. |
| `tests` | Unit tests and a fake Telegram server. |
| `examples` | A ping against data center 2, and a secret chat echo. |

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
