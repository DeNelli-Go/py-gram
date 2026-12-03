"""Checks against real Telegram servers. Run with PYGRAM_LIVE=1 python -m pytest tests/test_live.py."""
import os

import pytest

from pygram.raw import functions, types
from pygram.session import Session, authorize

pytestmark = pytest.mark.skipif(os.environ.get("PYGRAM_LIVE") != "1", reason="set PYGRAM_LIVE=1 to talk to Telegram")


async def test_key_exchange_ping_and_getconfig_on_dc2():
    t, ids, res = await authorize("149.154.167.50", 443, 2)
    s = Session(t, res.key, res.salt, ids)
    s.start()
    try:
        assert await s.ping() > 0
        q = functions.InvokeWithLayer(layer=225, query=functions.InitConnection(
            api_id=1, device_model="pygram-test", system_version="1", app_version="0.1", system_lang_code="en",
            lang_pack="", lang_code="en", query=functions.help.GetConfig()))
        cfg = await s.invoke(q)
        assert isinstance(cfg, types.Config) and cfg.this_dc == 2 and cfg.dc_options
    finally:
        await s.close()
