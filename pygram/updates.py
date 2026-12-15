"""Updates state tracking and gap recovery with ``updates.getDifference``.

Telegram numbers its updates two ways: a per-account event counter (``pts``)
and a global ordering (``seq``). As long as both advance by exactly what each
update carries, nothing was lost. When either jumps, the missed range is
fetched with ``updates.getDifference`` and folded back in, after which the
stream resumes from the server's fresh state.
"""
from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

from .raw import functions, types

if TYPE_CHECKING:  # pragma: no cover
    from .client import Client
    from .storage import Storage

_TOO_LONG_RETRIES = 3
_DEFAULT_SEEN = 1024


def peer_key(peer: Any) -> Optional[Tuple[str, int]]:
    """Name and id of a peer, whatever constructor carried it."""
    for name in ("user_id", "chat_id", "channel_id"):
        value = getattr(peer, name, None)
        if value is not None:
            return (name, value)
    return None


def update_key(update: Any) -> Optional[Tuple[Any, ...]]:
    """What makes a replayed update the same update as one already handled.

    Messages and button presses carry their own identity, so a copy that comes
    back through ``updates.getDifference`` answers with the same key. Everything
    else falls back to the counter that moved it, and an update with no identity
    at all is never treated as a repeat.
    """
    message = getattr(update, "message", None)
    if message is not None:
        message_id = getattr(message, "id", None)
        if message_id is not None:
            return (type(update).__name__, peer_key(getattr(message, "peer_id", None)), message_id)
    query_id = getattr(update, "query_id", None)
    if query_id is not None:
        return (type(update).__name__, query_id)
    deleted = getattr(update, "id", None)
    if isinstance(deleted, (list, tuple)):
        return (type(update).__name__, peer_key(getattr(update, "peer", None)),
                getattr(update, "channel_id", None), tuple(deleted))
    pts = getattr(update, "pts", None)
    if pts is not None:
        return (type(update).__name__, pts, getattr(update, "pts_count", None))
    return None


class SeenUpdates:
    """The updates already handed to the handlers, newest last.

    A reconnect replays whatever the server believes was missed, and the replay
    can include an update that was dispatched just before the connection went
    away. Keeping the last few hundred updates by their own identity stops a
    handler from answering the same message twice.
    """

    def __init__(self, capacity: int = _DEFAULT_SEEN):
        self.capacity = capacity
        self._seen: "OrderedDict[Tuple[Any, ...], None]" = OrderedDict()

    def __len__(self) -> int:
        return len(self._seen)

    def __contains__(self, update: Any) -> bool:
        key = update_key(update)
        return key is not None and key in self._seen

    def accept(self, update: Any) -> bool:
        """True the first time an update is offered, False for a repeat."""
        key = update_key(update)
        if key is None:
            return True
        if key in self._seen:
            self._seen.move_to_end(key)
            return False
        self._seen[key] = None
        while len(self._seen) > self.capacity:
            self._seen.popitem(last=False)
        return True

    def clear(self) -> None:
        self._seen.clear()


def expand(update: Any) -> List[Any]:
    """The single updates inside a container, in the order the server sent them."""
    if isinstance(update, (types.Updates, types.UpdatesCombined)):
        return list(update.updates)
    if isinstance(update, types.UpdateShort):
        return [update.update]
    return [update]


@dataclass
class UpdateState:
    """The persisted position of the updates stream."""

    pts: int = 0
    qts: int = 0
    seq: int = 0
    date: int = 0

    KEYS = ("upd_pts", "upd_qts", "upd_seq", "upd_date")

    @classmethod
    def load(cls, storage: "Storage") -> "UpdateState":
        return cls(*(int(storage.get(k) or 0) for k in cls.KEYS))

    def save(self, storage: "Storage") -> None:
        for k, v in zip(self.KEYS, (self.pts, self.qts, self.seq, self.date)):
            storage.set(k, v)


class UpdateTracker:
    """Feed every server-pushed updates object through :meth:`feed`.

    The tracker advances the stored state and answers whether the push left a
    hole that ``updates.getDifference`` has to fill. Before the first update
    arrives the stored counters are zero and the stream is simply adopted,
    never treated as gapped.
    """

    def __init__(self, storage: "Storage"):
        self.storage = storage
        self.state = UpdateState.load(storage)

    def feed(self, obj) -> bool:
        """Record a pushed updates object. True when recovery is needed."""
        if isinstance(obj, types.UpdatesTooLong):
            return True
        if isinstance(obj, (types.Updates, types.UpdatesCombined)):
            seq_start = getattr(obj, "seq_start", 0) or obj.seq
            if self.state.seq and seq_start > self.state.seq + 1:
                return True
            if any(self._advance(u) for u in obj.updates):
                return True
            self.state.seq = obj.seq
            self.state.date = obj.date
            self.state.save(self.storage)
            return False
        if isinstance(obj, types.UpdateShort):
            if self._advance(obj.update):
                return True
            self.state.date = obj.date
            self.state.save(self.storage)
            return False
        if isinstance(obj, (types.UpdateShortMessage, types.UpdateShortChatMessage,
                            types.UpdateShortSentMessage)):
            if self._advance(obj):
                return True
            self.state.date = obj.date
            self.state.save(self.storage)
            return False
        return False

    def _advance(self, u) -> bool:
        """Apply one update's pts. True when events were skipped."""
        pts = getattr(u, "pts", None)
        if pts is None:
            return False
        prev = pts - (getattr(u, "pts_count", 0) or 1)
        if self.state.pts and prev > self.state.pts:
            return True
        if pts > self.state.pts:
            self.state.pts = pts
        return False


async def get_difference(client: "Client") -> int:
    """Catch the stream up through ``updates.getDifference``.

    Folds every missed message and update back into the client's dispatch,
    following ``DifferenceSlice`` pages until the server hands over a final
    state. Returns the number of raw update objects replayed.
    """
    tracker = client.update_tracker
    st = tracker.state
    replayed = 0
    too_long = 0
    while True:
        d = await client.invoke(functions.updates.GetDifference(
            pts=st.pts, date=st.date or int(time.time()), qts=st.qts))
        if isinstance(d, types.updates.DifferenceEmpty):
            st.date, st.seq = d.date, d.seq
            break
        if isinstance(d, types.updates.DifferenceTooLong):
            too_long += 1
            if too_long > _TOO_LONG_RETRIES:
                from .errors import PygramError
                raise PygramError("updates.getDifference keeps answering DifferenceTooLong")
            st.pts = d.pts  # restart from the server's oldest kept event
            continue
        final = isinstance(d, types.updates.Difference)
        s = d.state if final else d.intermediate_state
        for m in d.new_messages:
            await client._dispatch(types.UpdateNewMessage(message=m, pts=s.pts, pts_count=0))
            replayed += 1
        for em in d.new_encrypted_messages:
            await client._dispatch(types.UpdateNewEncryptedMessage(message=em, qts=s.qts))
            replayed += 1
        for u in d.other_updates:
            await client._dispatch(u)
            replayed += 1
        st.pts, st.qts, st.date, st.seq = s.pts, s.qts, s.date, s.seq
        if final:
            break
    st.save(tracker.storage)
    return replayed
