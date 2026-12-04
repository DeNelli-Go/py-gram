<p align="center"><img src="assets/3-logo.png" width="160" alt="N-PY logo"></p>

# Py-Gram

An asynchronous Telegram MTProto client library for Python, in the style of Pyrogram. Written from Telegram's public protocol documentation. It uses `asyncio` and the `cryptography` package.

> Unofficial. Py-Gram is not affiliated with or endorsed by Telegram. It uses the Telegram API, so every app built with it must follow the [Telegram API Terms of Service](https://core.telegram.org/api/terms) and use its own `api_id` from [my.telegram.org](https://my.telegram.org).

**Status: work in progress, built and tested in stages.** Stages 1 and 2 are done: the MTProto core, then the `Client` with login (code, two-step password, bot token), DC migration, flood-wait handling and session storage. Methods and types, media, updates recovery and secret chats come next. See [What is tested](#what-is-tested) before relying on it.

## Layout

- [`pygram`](pygram): the library.
  - [`pygram/raw`](pygram/raw): the TL codec and the whole API surface of layer 225. Constructors are in `pygram.raw.types`, methods in `pygram.raw.functions`, grouped by namespace like Pyrogram (`functions.messages.SendMessage`, `types.InputPeerSelf`). Classes are built from `schema.tl` on first use.
  - [`pygram/crypto`](pygram/crypto): AES-256-IGE, the MTProto 2.0 key derivation, factoring of `pq`, RSA keys with both padding schemes.
  - [`pygram/connection`](pygram/connection): the TCP transport (intermediate framing).
  - [`pygram/client.py`](pygram/client.py): `Client`: connect, log in, `invoke`, peer resolution, raw update handlers.
  - [`pygram/types.py`](pygram/types.py): friendly types (`User`, `Chat`, `Message`, `Photo`, `Document`, `Video`, `Audio`, `Voice`, `Location`, `MessageEntity`, `InlineKeyboardMarkup`, `CallbackQuery`, `Update`) folded from the raw constructors.
  - [`pygram/methods.py`](pygram/methods.py): the pyrogram-style method set on `Client`: `get_me`, `get_chat`, `send_message`, `edit_message_text`, `delete_messages`, `forward_messages`, `get_history`, `send_location`, `send_contact`, `send_photo`, `send_video`, `send_audio`, `send_voice`, `send_document`, `download_media`, `answer_callback_query`, `parse_update`.
  - [`pygram/media.py`](pygram/media.py): chunked media upload (`upload.saveFilePart` / `upload.saveBigFilePart` past 10 MB) and download (`upload.getFile`).
  - [`pygram/updates.py`](pygram/updates.py): updates stream state (pts / qts / seq / date, persisted in the session), gap detection on every pushed update, and recovery through `updates.getDifference`.
  - [`pygram/storage/encrypted.py`](pygram/storage/encrypted.py): passphrase-encrypted session storage (scrypt + AES-256-GCM per value).
  - [`pygram/storage`](pygram/storage): `FileStorage` (SQLite `.session` file) and `MemoryStorage`.
  - [`pygram/session`](pygram/session): the key exchange and the encrypted session (message ids and clock sync, sequence numbers, acknowledgements, containers, gzip, bad salt and bad message handling, pings).
- [`compiler`](compiler): `update_schema.py` refreshes `schema.tl` from Telegram's public schema.
- [`tests`](tests): unit tests plus an in-process fake Telegram server for the key exchange and sessions.
- [`examples`](examples): a ping against Telegram's data center 2.

## Install

```sh
pip install -e .
```

Python 3.10 or newer.

## Use it today

```python
import asyncio
from pygram import Client, InlineKeyboardButton, InlineKeyboardMarkup


async def main():
    async with Client("me", api_id=12345, api_hash="...") as app:   # asks for phone and code on first run
        me = await app.get_me()
        msg = await app.send_message("me", "Hello from Py-Gram",
                                     reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(text="docs", url="https://denelli.in")]]))
        print(me.first_name, "sent message", msg.id)
        async for_update = app.parse_update  # raw updates can be folded into pygram.types.Update

asyncio.run(main())
```

`Client(..., bot_token="123:abc")` logs in as a bot. `app.invoke(functions....)` calls any raw method; short `FLOOD_WAIT`s are slept (`sleep_threshold`), `*_MIGRATE_n` moves to the right data center, and dropped connections are reopened.

The layer below, without `Client`:

```python
import asyncio
from pygram.raw import functions, types
from pygram.session import Session, authorize


async def main():
    transport, ids, auth = await authorize("149.154.167.50", 443, 2)  # key exchange with DC 2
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

Every request is an object from `pygram.raw.functions`; `session.invoke` returns the decoded result, raises `RPCError` (or `FloodWait`) for error answers and `ConnectionLost` when the connection drops.

## What is tested

Checked against real Telegram servers (`PYGRAM_LIVE=1 python -m pytest tests/test_live.py`):

- The full key exchange with data center 2, three encrypted ping and pong round trips, and `help.getConfig` wrapped in `invokeWithLayer` and `initConnection`, decoded through the generated classes.

Checked by unit tests (`python -m pytest`, no network):

- The TL codec: published constructor ids, string and bytes encoding, flags, `true` flags, vectors (including vectors of numbers inside gzip), nesting and round trips.
- AES-IGE against an independent implementation, key derivation, factoring, RSA key loading and padding shape.
- The key exchange and a whole session against the fake server: agreement on key and salt, both padding schemes, fallback between them, refusal of an unknown key, ping, results, RPC errors and flood waits, gzip, containers with updates, acknowledgements, bad server salt, closing, damaged frames.

- The `Client` against the fake server: bot login, phone login with code and a two-step password (the SRP proof is checked from the server side), a wrong password, `initConnection` sent once, flood wait slept and retried, a long flood wait raised, `PHONE_MIGRATE` moving to another DC, the session file keeping the key between runs, updates reaching handlers.
- The high-level layer: type folding for users, chats, text and media messages, entities, inline keyboards (to raw and back) and updates; and the method wrappers (`get_me`, `send_message` with markup and preview flags, `edit_message_text`, `delete_messages`, `forward_messages`, `get_history`, `get_chat`, `answer_callback_query`) against the fake server.
- Media: multi-part upload in order (small and big files), photo, video, audio and voice sends folding back into typed messages, and chunked downloads of photos and documents to bytes or a file.
- Updates recovery: pts/seq gap detection on pushed updates (short, combined and too-long forms), automatic `updates.getDifference` catch-up that replays missed messages and updates through the handlers and follows `DifferenceSlice` pages to the final state.
- Encrypted storage: session values sealed with AES-256-GCM under a scrypt key from a passphrase (wrong-passphrase and tamper rejection, nothing plaintext on disk), via `EncryptedStorage` or `Client(..., passphrase="...")`.

Not yet run against real accounts: `Client` login (needs an `api_id`). Not done yet: secret chats, proxy support, CDN downloads. The RSA_PAD path is checked against the fake server only, because the production DC 2 offered a key that uses the older padding.

## Rules for apps built with it

- Get your own `api_id` and `api_hash`. Never share them or commit session files (`*.session` is in `.gitignore`).
- Do not put "Telegram" in your app's name and do not use the Telegram logo.
- Tell your users that your app uses the Telegram API.

## License

Copyright (c) 2026 Shamil Habeeb Nelli.

Py-Gram is free software: you can redistribute it and/or modify it under the terms of the GNU Lesser General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version. See [COPYING](COPYING) (GNU GPL-3.0) and [COPYING.lesser](COPYING.lesser) (GNU LGPL-3.0).
