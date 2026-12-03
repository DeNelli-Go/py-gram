import asyncio

import pytest

from pygram import Client
from pygram.raw import functions, types
from pygram.storage import MemoryStorage
from pygram.updates import UpdateTracker

from .fake_server import FakeServer


def msg(mid=1, text="hi"):
    return types.Message(id=mid, peer_id=types.PeerUser(user_id=42),
                         from_id=types.PeerUser(user_id=42), message=text,
                         media=None, entities=[], reply_markup=None, reply_to=None,
                         date=1700000000, edit_date=None, via_bot_id=None)


def state(pts, date=1700000000, seq=0):
    return types.updates.State(pts=pts, qts=0, date=date, seq=seq, unread_count=0)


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


def test_tracker_advances_and_persists():
    st = MemoryStorage()
    tr = UpdateTracker(st)
    gap = tr.feed(types.UpdatesCombined(
        updates=[types.UpdateNewMessage(message=msg(), pts=5, pts_count=1)],
        users=[], chats=[], date=123, seq_start=3, seq=3))
    assert gap is False
    assert (tr.state.pts, tr.state.seq, tr.state.date) == (5, 3, 123)
    again = UpdateTracker(st)
    assert (again.state.pts, again.state.seq, again.state.date) == (5, 3, 123)


def test_tracker_adopts_first_stream_without_gap():
    tr = UpdateTracker(MemoryStorage())
    gap = tr.feed(types.UpdateShortMessage(id=1, user_id=42, message="x", pts=20,
                                           pts_count=1, date=5, fwd_from=None,
                                           via_bot_id=None, reply_to=None, entities=[]))
    assert gap is False and tr.state.pts == 20


def test_tracker_flags_pts_and_seq_gaps():
    tr = UpdateTracker(MemoryStorage())
    tr.feed(types.UpdatesCombined(updates=[types.UpdateNewMessage(message=msg(), pts=5, pts_count=1)],
                                  users=[], chats=[], date=1, seq_start=3, seq=3))
    assert tr.feed(types.UpdateShort(update=types.UpdateNewMessage(message=msg(2), pts=9, pts_count=1),
                                     date=2)) is True  # pts 6,7,8 lost
    assert tr.feed(types.UpdatesCombined(updates=[], users=[], chats=[], date=3,
                                         seq_start=9, seq=9)) is True  # seq jumped
    assert tr.feed(types.UpdatesTooLong()) is True


async def test_recover_replays_difference(server):
    app = await logged_in(server)
    server.handlers[functions.updates.GetDifference] = lambda r: types.updates.Difference(
        new_messages=[msg(7, "missed")], new_encrypted_messages=[],
        other_updates=[types.UpdateUserStatus(user_id=9, status=types.UserStatusOnline(expires=1))],
        chats=[], users=[], state=state(pts=10, date=140, seq=6))
    seen = []
    app.add_handler(seen.append)
    app.update_tracker.state.pts = 5
    n = await app.recover_updates()
    await asyncio.sleep(0.05)
    assert n == 2
    assert isinstance(seen[0], types.UpdateNewMessage) and seen[0].message.id == 7
    assert isinstance(seen[1], types.UpdateUserStatus)
    st = app.update_tracker.state
    assert (st.pts, st.date, st.seq) == (10, 140, 6)
    await app.disconnect()


async def test_recover_follows_slices_until_final(server):
    app = await logged_in(server)
    calls = []

    def diff(r):
        calls.append(r.pts)
        if len(calls) == 1:
            return types.updates.DifferenceSlice(new_messages=[msg(1)], new_encrypted_messages=[],
                                                 other_updates=[], chats=[], users=[],
                                                 intermediate_state=state(pts=8, seq=4))
        return types.updates.Difference(new_messages=[], new_encrypted_messages=[],
                                        other_updates=[], chats=[], users=[],
                                        state=state(pts=12, seq=9))
    server.handlers[functions.updates.GetDifference] = diff
    n = await app.recover_updates()
    assert n == 1 and len(calls) == 2
    assert app.update_tracker.state.pts == 12 and app.update_tracker.state.seq == 9
    await app.disconnect()


async def test_recover_empty_and_too_long(server):
    app = await logged_in(server)
    server.handlers[functions.updates.GetDifference] = lambda r: types.updates.DifferenceEmpty(date=55, seq=9)
    assert await app.recover_updates() == 0
    assert (app.update_tracker.state.date, app.update_tracker.state.seq) == (55, 9)

    answers = [types.updates.DifferenceTooLong(pts=3),
               types.updates.DifferenceEmpty(date=56, seq=10)]
    server.handlers[functions.updates.GetDifference] = lambda r: answers.pop(0)
    assert await app.recover_updates() == 0
    assert app.update_tracker.state.seq == 10
    await app.disconnect()


async def test_pushed_gap_triggers_recovery(server):
    app = await logged_in(server)
    calls = []
    def diff(r):
        calls.append(r)
        return types.updates.DifferenceEmpty(date=99, seq=8)
    server.handlers[functions.updates.GetDifference] = diff
    app.update_tracker.state.seq = 2
    app.update_tracker.state.save(app.storage)
    server.push_with_next.append(types.UpdatesCombined(
        updates=[types.UpdateNewMessage(message=msg(), pts=1, pts_count=1)],
        users=[], chats=[], date=5, seq_start=5, seq=5).write())
    await app.invoke(functions.help.GetNearestDc())
    for _ in range(50):
        if calls:
            break
        await asyncio.sleep(0.02)
    assert len(calls) == 1  # the gap made the client fetch the difference itself
    await app.disconnect()
