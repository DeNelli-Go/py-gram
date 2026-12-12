"""Send a file into a secret chat, and receive one.

Run it with your own api_id and api_hash, then pick the peer on the command
line. Anything the other side sends arrives as a SecretMessage with a Media
object: its key, its fingerprint and its file name, so the file can be fetched
and decrypted.

    python examples/secret_file.py --peer someone --file ./notes.pdf
"""
import argparse
import asyncio
import os

from pygram import Client
from pygram.secret import SecretChatEvent, SecretMessage, State


def parse_args():
    p = argparse.ArgumentParser(description="send a file over a secret chat")
    p.add_argument("--session", default="secret-file", help="session name on disk")
    p.add_argument("--api-id", type=int, default=int(os.environ.get("PYGRAM_API_ID", 0)))
    p.add_argument("--api-hash", default=os.environ.get("PYGRAM_API_HASH", ""))
    p.add_argument("--peer", help="username or user id to open a secret chat with")
    p.add_argument("--chat-id", type=int, help="use an existing secret chat instead")
    p.add_argument("--file", help="path to send")
    p.add_argument("--caption", default="")
    p.add_argument("--ttl", type=int, default=0, help="seconds before the message self destructs")
    p.add_argument("--wait", type=int, default=60, help="seconds to keep listening after sending")
    return p.parse_args()


def describe(m: SecretMessage) -> str:
    if m.service is not None:
        return f"service {m.service.kind}"
    if m.media is not None:
        name = m.media.file_name or m.media.kind
        return f"{name} ({m.media.size} bytes, fingerprint {m.media.fingerprint:#010x})"
    return m.text


async def main():
    args = parse_args()
    if not args.api_id or not args.api_hash:
        raise SystemExit("set PYGRAM_API_ID and PYGRAM_API_HASH, or pass --api-id and --api-hash")
    if not args.file and not args.peer and not args.chat_id:
        raise SystemExit("pass --file to send something, or --peer/--chat-id to just listen")

    async with Client(args.session, api_id=args.api_id, api_hash=args.api_hash) as app:
        app.auto_accept_secret_chats = True

        @app.on_update(lambda o: isinstance(o, SecretMessage))
        async def incoming(m):
            print("in:", describe(m))
            if m.media is not None:
                print("   key", m.media.key.hex()[:16] + "...", "iv", m.media.iv.hex()[:16] + "...")

        @app.on_update(lambda o: isinstance(o, SecretChatEvent))
        def chat_event(e):
            print("chat", e.chat_id, e.kind)

        chat_id = args.chat_id
        if chat_id is None and args.peer:
            chat = await app.start_secret_chat(args.peer)
            chat_id = chat.id
            print("secret chat", chat_id, "is", chat.state)
            while app.get_secret_chat(chat_id).state != State.READY:
                await asyncio.sleep(0.5)
            print("secret chat", chat_id, "is ready")

        if args.file:
            size = os.path.getsize(args.file)
            print(f"sending {args.file} ({size} bytes) to chat {chat_id}")
            rid = await app.send_secret_file(chat_id, args.file, caption=args.caption, ttl=args.ttl)
            print("sent, random id", rid)

        if args.wait:
            print(f"listening for {args.wait}s")
            await asyncio.sleep(args.wait)


if __name__ == "__main__":
    asyncio.run(main())
