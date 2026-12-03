"""Connect to Telegram's data center 2, create an auth key and measure a ping."""
import asyncio

from pygram.session import Session, authorize


async def main():
    transport, ids, auth = await authorize("149.154.167.50", 443, 2)
    session = Session(transport, auth.key, auth.salt, ids)
    session.start()
    print(f"ping: {await session.ping() * 1000:.0f} ms")
    await session.close()


asyncio.run(main())
