"""Typed callback payloads: packing, the 64-byte limit, validation and routing."""
import asyncio
from typing import Optional
import base64
import enum

import pytest

from pygram import CallbackData, Client, InlineKeyboardButton, InlineKeyboardMarkup
from pygram.callbacks import callback_filter, custom_type, field, parse_callback
from pygram.errors import CallbackDataError
from pygram.raw import functions, types
from pygram.types import Update

from .fake_server import FakeServer


class Menu(CallbackData):
    prefix = "menu"
    page: int
    item: str = ""
    shown: bool = False


class Order(CallbackData):
    prefix = "order"
    number: int
    note: str | None = None
    paid: bool = False
    total: float = 0.0
    blob: bytes = b""


def callback_update(data, query_id=9, user_id=7):
    return types.Updates(
        updates=[types.UpdateBotCallbackQuery(query_id=query_id, user_id=user_id, peer=types.PeerUser(user_id=user_id),
                                              msg_id=1, chat_instance=0, data=data.encode(), game_short_name=None)],
        users=[], chats=[], date=1, seq=0)


@pytest.fixture
async def server():
    s = FakeServer()
    await s.start()
    yield s
    await s.stop()


async def logged_in(server):
    server.handlers[functions.auth.ImportBotAuthorization] = lambda r: types.auth.Authorization(
        user=types.User(id=7, bot=True, bot_info_version=1, first_name="B"))
    server.handlers[functions.help.GetNearestDc] = lambda r: types.NearestDc(country="IN", this_dc=2, nearest_dc=2)
    app = Client("t", 1, "hash", bot_token="1:abc", in_memory=True,
                 server=("127.0.0.1", server.port), keys=[server.key])
    await app.start()
    return app


def test_every_kind_round_trips():
    order = Order(number=-12, note="hello there", paid=True, total=19.5, blob=b"\x00\xff")
    data = order.pack()
    assert data.startswith("order:")
    assert Order.unpack(data) == order
    assert Order.unpack(data.encode()) == order
    assert Order.unpack(data).to_dict() == order.to_dict()


def test_payload_stays_ascii_and_inside_the_limit():
    data = Menu(page=999999, item="some fairly long button label", shown=True).pack()
    assert len(data.encode()) <= 64
    assert data.isascii()
    assert set(data) <= set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_:")


def test_numbers_and_flags_take_a_few_bytes():
    assert len(Menu(page=3).pack()) <= 12
    assert len(Menu(page=3, shown=True).pack()) <= 12
    assert len(Order(number=70000, note="x").pack()) <= 28


def test_the_prefix_picks_the_schema():
    parsed = CallbackData.unpack(Menu(page=4, item="x").pack())
    assert isinstance(parsed, Menu) and parsed.page == 4 and parsed.item == "x"


def test_optional_fields_come_back_as_none():
    order = Order(number=1)
    assert Order.unpack(order.pack()).note is None
    assert Order.unpack(Order(number=1, note="").pack()).note == ""


def test_construction_checks_fields_and_types():
    with pytest.raises(CallbackDataError):
        Menu(page="1")
    with pytest.raises(CallbackDataError):
        Menu()
    with pytest.raises(CallbackDataError):
        Menu(page=1, other=2)
    with pytest.raises(CallbackDataError):
        Menu(page=True)


def test_a_schema_needs_its_own_prefix():
    with pytest.raises(TypeError):
        class NoPrefix(CallbackData):
            page: int
    with pytest.raises(TypeError):
        class Taken(CallbackData):
            prefix = "menu"
    with pytest.raises(TypeError):
        class Odd(CallbackData):
            prefix = "two words"
            page: int


def test_unpack_rejects_a_foreign_payload():
    with pytest.raises(CallbackDataError):
        Menu.unpack(Order(number=1).pack())
    with pytest.raises(CallbackDataError):
        CallbackData.unpack("nobody:AAAA")
    with pytest.raises(CallbackDataError):
        CallbackData.unpack("menu")


def test_unpack_rejects_a_damaged_payload():
    data = Menu(page=1, item="abc").pack()
    with pytest.raises(CallbackDataError):
        Menu.unpack(data[:-3])
    with pytest.raises(CallbackDataError):
        Menu.unpack(data + "AA")
    with pytest.raises(CallbackDataError):
        Menu.unpack("menu:!!!!")


def test_a_payload_that_does_not_fit_is_refused():
    class Big(CallbackData):
        prefix = "big"
        text: str

    assert Big(text="x" * 40).pack()
    with pytest.raises(CallbackDataError):
        Big(text="x" * 80).pack()


class Action(enum.IntEnum):
    LIKE = 1
    DISLIKE = 2


class Vote(CallbackData):
    prefix = "vote"
    post_id: int = field(ge=1)
    action: Action
    weight: int = field(default=1, ge=1, le=5)


class Code(CallbackData):
    prefix = "code"
    text: str = field(pattern=r"[A-Z]{2}")


class Even(CallbackData):
    prefix = "even"
    number: int = field(check=lambda v: v % 2 == 0)


class BaseAction(CallbackData):
    prefix = "base"
    user_id: int


class Poke(BaseAction):
    prefix = "poke"
    target: int


def test_enum_fields_round_trip():
    vote = Vote(post_id=42, action=Action.DISLIKE)
    parsed = Vote.unpack(vote.pack())
    assert parsed.action is Action.DISLIKE and parsed.weight == 1
    assert Vote.unpack(Vote(post_id=3, action=2, weight=5).pack()).action is Action.DISLIKE


def test_constraints_are_checked_both_ways():
    with pytest.raises(CallbackDataError):
        Vote(post_id=0, action=Action.LIKE)
    with pytest.raises(CallbackDataError):
        Vote(post_id=1, action=Action.LIKE, weight=9)
    with pytest.raises(CallbackDataError):
        Vote(post_id=1, action=7)
    assert Code(text="AB").pack()
    with pytest.raises(CallbackDataError):
        Code(text="abc")
    assert Even(number=4).number == 4
    with pytest.raises(CallbackDataError):
        Even(number=3)


def test_a_payload_with_an_unknown_enum_member_is_refused():
    body = bytes([84, 18])
    data = "vote:" + base64.urlsafe_b64encode(body).decode().rstrip("=")
    with pytest.raises(CallbackDataError):
        Vote.unpack(data)


def test_try_unpack_and_inspection():
    menu = Menu(page=2, item="x")
    assert Menu.try_unpack(menu.pack()) == menu
    assert Menu.try_unpack("nope") is None
    assert CallbackData.try_unpack("nobody:AA") is None
    assert menu.byte_size() == len(menu.pack())
    text = menu.pack().split(":", 1)[1]
    assert base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)) == menu.pack_bytes()
    assert Menu.unpack_bytes(menu.pack_bytes()) == menu
    assert Order.unpack_bytes(Order(number=5).pack_bytes()) == Order(number=5)


def test_copy_and_from_dict():
    menu = Menu(page=2, item="x", shown=True)
    other = menu.copy(page=3)
    assert other.page == 3 and menu.page == 2 and other.item == "x" and other.shown
    assert Menu.from_dict({"page": 5}) == Menu(page=5)


def test_a_schema_inherits_fields():
    poke = Poke(user_id=1, target=2)
    assert set(poke.to_dict()) == {"user_id", "target"}
    assert Poke.unpack(poke.pack()) == poke


RGB = custom_type("RGB", 3, lambda v: bytes(v), lambda b: tuple(b),
                  check=lambda v: len(v) == 3 and all(0 <= c <= 255 for c in v))


class Swatch(CallbackData):
    prefix = "swatch"
    colour: RGB
    label: str = ""


class BrokenCodec(CallbackData):
    prefix = "broken"
    thing: custom_type("Bad", 4, lambda v: b"\x00", lambda b: 0)


def test_custom_types_round_trip():
    swatch = Swatch(colour=(255, 128, 0), label="orange")
    parsed = Swatch.unpack(swatch.pack())
    assert parsed.colour == (255, 128, 0) and parsed.label == "orange"
    assert len(Swatch(colour=(1, 2, 3)).pack_bytes()) == 4


def test_custom_types_check_their_values():
    with pytest.raises(CallbackDataError):
        Swatch(colour=(1, 2))
    with pytest.raises(CallbackDataError):
        Swatch(colour=(1, 2, 300))
    with pytest.raises(CallbackDataError):
        BrokenCodec(thing=1).pack()


def test_a_custom_type_can_be_optional():
    class Swatch2(CallbackData):
        prefix = "swatch2"
        colour: Optional[RGB] = None

    assert Swatch2.unpack(Swatch2().pack()).colour is None
    assert Swatch2.unpack(Swatch2(colour=(1, 2, 3)).pack()).colour == (1, 2, 3)


def test_filter_matches_schema_and_field_values():
    data = Menu(page=2).pack()
    assert Menu.filter()(callback_update(data))
    assert Menu.filter(page=2)(callback_update(data))
    assert not Menu.filter(page=3)(callback_update(data))
    assert not Menu.filter()(callback_update(Order(number=1).pack()))
    assert not Menu.filter()(types.Updates(updates=[], users=[], chats=[], date=1, seq=0))


def test_filter_matches_by_prefix():
    assert callback_filter(prefix="menu")(callback_update(Menu(page=1).pack()))
    assert callback_filter(prefix="menu")(callback_update("menu:whatever"))
    assert not callback_filter(prefix="menu")(callback_update(Order(number=1).pack()))
    assert callback_filter()(callback_update("anything"))
    with pytest.raises(CallbackDataError):
        callback_filter(Menu, prefix="menu")


def test_from_update_and_parse_callback():
    update = callback_update(Menu(page=7).pack())
    assert Menu.from_update(update).page == 7
    query, data = parse_callback(update)
    assert query.id == 9 and query.from_user.id == 7
    assert Menu.unpack(data).page == 7
    with pytest.raises(CallbackDataError):
        Menu.from_update(types.Updates(updates=[], users=[], chats=[], date=1, seq=0))


def test_high_level_update_also_carries_the_payload():
    query, _ = parse_callback(callback_update(Menu(page=5).pack()))
    assert Menu.from_update(Update(callback_query=query)).page == 5


def test_a_button_packs_the_schema():
    markup = InlineKeyboardMarkup([[InlineKeyboardButton(text="next", callback_data=Menu(page=5))]])
    button = markup.to_raw().rows[0].buttons[0]
    assert Menu.unpack(button.data.decode()).page == 5


async def test_on_callback_hands_over_the_schema(server):
    app = await logged_in(server)
    seen = []

    @app.on_callback(Menu)
    async def menu(query, data):
        seen.append((query.id, data))

    server.push_with_next.append(callback_update(Menu(page=8, item="x").pack()).write())
    await app.invoke(functions.help.GetNearestDc())
    for _ in range(50):
        if seen:
            break
        await asyncio.sleep(0.02)
    assert seen == [(9, Menu(page=8, item="x"))]
    await app.disconnect()


async def test_on_callback_routes_by_prefix(server):
    app = await logged_in(server)
    seen = []

    @app.on_callback(prefix="menu")
    def menu(query, data):
        seen.append(data)

    server.push_with_next.append(callback_update(Menu(page=1).pack()).write())
    server.push_with_next.append(callback_update(Order(number=2).pack()).write())
    await app.invoke(functions.help.GetNearestDc())
    for _ in range(50):
        if len(seen) == 1:
            break
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.05)
    assert seen == [Menu(page=1).pack()]
    await app.disconnect()
