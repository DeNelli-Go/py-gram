import asyncio
from pygram import Client
from pygram.secret import SecretChatEvent, SecretMessage


async def main():
    async with Client("me", api_id=12345, api_hash="...") as app:
        app.auto_accept_secret_chats = True

        @app.on_update(lambda o: isinstance(o, SecretMessage) and o.text)
        async def echo(m):
            await app.send_secret_message(m.chat_id, m.text)

        @app.on_update(lambda o: isinstance(o, SecretChatEvent))
        def log(e):
            print("secret chat", e.chat_id, e.kind)

        await asyncio.Event().wait()

asyncio.run(main())
