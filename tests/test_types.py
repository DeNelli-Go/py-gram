"""High-level type folding from raw TL objects, and keyboard round trips."""
from pygram.raw import types as raw
from pygram.types import (Audio, CallbackQuery, Chat, Document, InlineKeyboardButton, InlineKeyboardMarkup,
                          Location, Message, Photo, Update, User, Video, Voice)


def user(**kw):
    d = dict(id=5, first_name="Ada", last_name="Lovelace", username="ada", phone="999", bot=False,
             photo=None, status=None)
    d.update(kw)
    return raw.User(**d)


def test_user_from_raw():
    u = User.from_raw(user())
    assert (u.id, u.first_name, u.username, u.is_bot) == (5, "Ada", "ada", False)
    assert u.to_dict()["last_name"] == "Lovelace"


def test_chat_kinds():
    assert Chat.from_raw(user()).type == "private"
    assert Chat.from_raw(raw.Chat(id=9, title="grp", participants_count=3)).id == -9
    ch = Chat.from_raw(raw.Channel(id=7, title="chan", username="c", broadcast=True, megagroup=False,
                                   participants_count=10, photo=None, date=0))
    assert (ch.id, ch.type, ch.title) == (-1000000000007, "channel", "chan")
    mega = Chat.from_raw(raw.Channel(id=8, title="sg", username=None, broadcast=False, megagroup=True,
                                     participants_count=None, photo=None, date=0))
    assert mega.type == "supergroup"


def msg(media=None, entities=None, markup=None, message="hi"):
    return raw.Message(id=42, peer_id=raw.PeerUser(user_id=5), from_id=raw.PeerUser(user_id=5),
                       message=message, media=media, entities=entities or [], reply_markup=markup,
                       reply_to=None, date=1700000000, edit_date=None, via_bot_id=None)


def test_text_message_with_entities():
    m = Message.from_raw(msg(entities=[raw.MessageEntityBold(offset=0, length=2),
                                       raw.MessageEntityTextUrl(offset=0, length=2, url="https://x")]), [user()])
    assert m.text == "hi" and m.chat.type == "private" and m.from_user.username == "ada"
    assert [e.type for e in m.entities] == ["bold", "text_link"]
    assert m.entities[1].url == "https://x"


def test_media_kinds_fold():
    doc = raw.Document(id=1, access_hash=0, file_reference=b"", date=1, mime_type="video/mp4", size=100,
                       thumbs=[], attributes=[raw.DocumentAttributeVideo(duration=5, w=640, h=480),
                                              raw.DocumentAttributeFilename(file_name="v.mp4")], dc_id=2)
    m = Message.from_raw(msg(media=raw.MessageMediaDocument(document=doc, ttl_seconds=None), message="cap"))
    assert isinstance(m.video, Video) and m.video.duration == 5 and m.caption == "cap"
    voice_doc = raw.Document(id=2, access_hash=0, file_reference=b"", date=1, mime_type="audio/ogg", size=9,
                             thumbs=[], attributes=[raw.DocumentAttributeAudio(duration=3, voice=True)], dc_id=2)
    assert isinstance(Message.from_raw(msg(media=raw.MessageMediaDocument(document=voice_doc, ttl_seconds=None),
                                           message="")).voice, Voice)
    m2 = Message.from_raw(msg(media=raw.MessageMediaGeo(geo=raw.GeoPoint(long=76.2, lat=10.1,
                                                                         access_hash=0, accuracy_radius=None)), message=""))
    assert isinstance(m2.location, Location) and m2.location.latitude == 10.1


def test_keyboard_round_trip():
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(text="open", url="https://x"),
                                InlineKeyboardButton(text="tap", callback_data="d1")]])
    rm = kb.to_raw()
    assert isinstance(rm, raw.ReplyInlineMarkup) and len(rm.rows[0].buttons) == 2
    back = InlineKeyboardMarkup.from_raw(rm)
    assert back.inline_keyboard[0][1].callback_data == "d1"


def test_update_folding():
    upd = raw.Updates(updates=[raw.UpdateNewMessage(message=msg(), pts=1, pts_count=1)],
                      users=[user()], chats=[], date=1, seq=1)
    u = Update.from_raw(upd)
    assert u.message.text == "hi" and u.message.chat.username == "ada"
    cb = raw.UpdateBotCallbackQuery(query_id=7, user_id=5, peer=raw.PeerUser(user_id=5), msg_id=42,
                                    chat_instance=1, data=b"go")
    u2 = Update.from_raw(cb, [user()])
    assert u2.callback_query.data == "go" and u2.callback_query.from_user.username == "ada"


def test_message_without_entities_parses():
    from pygram.raw import types as raw

    m = raw.Message(id=1, peer_id=raw.PeerUser(user_id=9), date=0, message="hi", from_id=raw.PeerUser(user_id=9),
                    entities=None, reply_markup=None, reply_to=None, via_bot_id=None, media=None)
    out = Update.from_raw(raw.UpdateNewMessage(message=m, pts=1, pts_count=1), [raw.User(id=9, access_hash=1)])
    assert out.message.text == "hi" and out.message.entities is None


def test_inline_keyboard_button_takes_text_positionally():
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("a", callback_data="x:1")]])
    button = markup.inline_keyboard[0][0]
    assert button.text == "a" and button.callback_data == "x:1"
    assert markup.to_raw().rows[0].buttons[0].data == b"x:1"


def test_bot_callback_query_gets_a_message_stub():
    q = raw.UpdateBotCallbackQuery(query_id=11, user_id=9, peer=raw.PeerUser(user_id=9), msg_id=42,
                                   chat_instance=7, data=b"count:up")
    out = CallbackQuery.from_raw(q, [raw.User(id=9, access_hash=1)])
    assert out.message is not None and out.message.id == 42 and out.message.chat.id == 9
    assert out.data == "count:up" and out.id == 11


def test_a_private_chat_message_comes_from_the_chat_itself():
    bare = raw.Message(id=43, peer_id=raw.PeerUser(user_id=5), from_id=None, message="/id", media=None,
                       entities=[], reply_markup=None, reply_to=None, date=1700000000, edit_date=None,
                       via_bot_id=None)
    m = Message.from_raw(bare)
    assert m.chat.id == 5 and m.from_user is not None and m.from_user.id == 5


def test_a_group_message_without_a_sender_has_no_from_user():
    bare = raw.Message(id=44, peer_id=raw.PeerChat(chat_id=9), from_id=None, message="hi", media=None,
                       entities=[], reply_markup=None, reply_to=None, date=1700000000, edit_date=None,
                       via_bot_id=None)
    assert Message.from_raw(bare).from_user is None
